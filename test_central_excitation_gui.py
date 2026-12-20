"""Exercise central GUI controls and .ecmcscan round trips without an IOC."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from qt_compat import QtWidgets
from ecmc_excitation_analysis import ExcitationAnalysis, frequency_rows
from tuning.ecmc_excitation_preview import ExcitationPreview
import test_autotune_broadband as broadband_tests
from autotune.broadband import broadband_response

class CentralGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    def test_modes_and_settings(self):
        panel=ExcitationPreview(prefix='IOC',axis=2,base='IOC:M2')
        self.assertEqual({panel.mode.itemData(i) for i in range(panel.mode.count())},{'sine','stepped','step','smooth','chirp'})
        for key,value in dict(MinPos=-1,MaxPos=1,MaxVel=1,MaxAcc=20,MaxLag=.1,RampTime=.5).items():
            panel.limits[key].setText(str(value))
        for mode,code in [('step',3),('smooth',1),('chirp',2),('sine',0)]:
            panel.mode.setCurrentIndex(panel.mode.findData(mode))
            self.assertEqual(panel.settings()['Mode'],code)
        panel.close()
    def test_mode_change_refreshes_auto_ramp_preview(self):
        panel=ExcitationPreview()
        for key,value in dict(MinPos=-1,MaxPos=1,MaxVel=20,MaxAcc=200,MaxLag=.1,RampTime=0).items():
            panel.limits[key].setText(str(value))
        for key,value in dict(fs=1000,amplitude=.05,duration=10,frequency=2,end=20).items():
            panel.fields[key].setText(str(value))
        for mode in ('smooth','chirp'):
            panel.mode.setCurrentIndex(panel.mode.findData(mode))
            self.assertIn('Offline preview',panel.info.text())
            self.assertNotIn('sweep point',panel.validation.text())
            self.assertEqual(panel.settings()['RampTime'],2.5)
            values=[row[1] for row in panel.plot.samples['command']]
            self.assertGreater(max(values),.049)
            if mode=='smooth': self.assertGreaterEqual(min(values),0)
            else: self.assertLess(min(values),-.049)
        panel.limits['RampTime'].setText('6')
        panel.preview()
        self.assertIn('Preview failed',panel.info.text())
        self.assertFalse(panel.plot.samples['command'])
        panel.close()

    def test_step_preview_and_legacy_presets(self):
        panel=ExcitationPreview()
        panel.mode.setCurrentIndex(panel.mode.findData('step'))
        panel.preview()
        values=[row[1] for row in panel.plot.samples['command']]
        self.assertEqual(set(values),{0.,float(panel.fields['amplitude'].text())})
        self.assertFalse(panel.limits['RampTime'].isEnabled())
        for field in panel.limits.values(): field.setText('0.1')
        doc=panel.parameter_document()
        self.assertEqual(doc['version'],2)
        # Populate missing limits before exercising document loading.
        for key in doc['limits']: doc['limits'][key]=0.1
        doc['version']=1
        panel.apply_parameter_document(doc)
        self.assertEqual(panel.mode.currentData(),'smooth')
        self.assertEqual(panel.settings()['Mode'],1)
        panel.close()

    def test_failure_message_survives_finished_refresh(self):
        from unittest.mock import Mock
        panel=ExcitationPreview()
        panel.worker=Mock()
        panel.info.setText('Excitation failed: Sampler already running')
        with patch('tuning.ecmc_excitation_preview.EpicsClient') as client:
            client.return_value.get.return_value=0
            panel.live_finished()
        self.assertEqual(panel.info.text(),'Excitation failed: Sampler already running')
        panel.close()

    def test_repeated_step_results_render_after_session_reset(self):
        panel=ExcitationAnalysis()
        panel.resize(1000,800)
        data,meta,settings=broadband_tests.BroadbandTests().capture('step')
        result=broadband_response(data,meta,2,settings)
        for _ in range(30):
            panel.begin_session({'axis':2})
            panel.add_result(result)
            panel.end_session({'status':'complete'})
            self.assertFalse(panel.grab().isNull())
            panel.clear()
            self.assertFalse(panel.grab().isNull())
        panel.close()

    def test_reanalyse_saved_reference_step(self):
        from test_step_metrics import StepMetricsTests
        result,_=StepMetricsTests().response(gain=.8)
        result['metrics']={}
        result['summary']='Old saved result'
        panel=ExcitationAnalysis()
        panel.add_result(result)
        panel.reanalyse_step()
        self.assertAlmostEqual(panel.rows[0]['metrics']['steady_state_error_percent'],20,delta=.02)
        self.assertIn('response onset',panel.waveform_summary.text())
        self.assertIn('estimated damping',panel.waveform_summary.text())
        panel.close()

    def test_basic_layout_keeps_limits_and_recovery_available(self):
        panel=ExcitationPreview()
        panel.mode.setCurrentIndex(panel.mode.findData('step'))
        self.assertTrue(panel.fields['fs'].isHidden())
        self.assertTrue(panel.limits['RampTime'].isHidden())
        self.assertTrue(panel.suggest.isHidden())
        for key in ('MinPos','MaxPos','MaxVel','MaxAcc','MaxLag'):
            self.assertFalse(panel.limits[key].isHidden())
        self.assertEqual(panel.plot_tabs.count(),2)
        self.assertIn(panel.recover_action,panel.tools_menu.actions())
        panel.advanced.setChecked(True)
        self.assertFalse(panel.fields['fs'].isHidden())
        panel.close()

    def test_step_metric_cards_and_optional_details(self):
        from test_step_metrics import StepMetricsTests
        panel=ExcitationAnalysis()
        panel.add_result(StepMetricsTests().response()[0])
        self.assertFalse(panel.metric_cards.isHidden())
        self.assertTrue(panel.waveform_summary.isHidden())
        self.assertTrue(panel.magnitude_mode.isHidden())
        self.assertIn('0.3',panel.metric_values['damping_ratio_estimate'].text())
        panel.details.setChecked(True)
        self.assertFalse(panel.waveform_summary.isHidden())
        self.assertFalse(panel.reanalyse_button.isHidden())
        panel.close()

    def test_broadband_session_round_trip(self):
        panel=ExcitationAnalysis()
        for mode in ('step','chirp'):
            data,meta,settings=broadband_tests.BroadbandTests().capture(mode)
            result=broadband_response(data,meta,2,settings)
            panel.add_result(result)
            self.assertIn(result['summary'],panel.waveform_summary.text())
            self.assertEqual(panel.step_trace.isHidden(),mode!='step')
            self.assertEqual(panel.plot.isHidden(),mode=='step')
            if mode=='chirp':
                self.assertIn('Coherence',panel.waveform_summary.text())
                self.assertTrue(panel.plot.rows)
        panel.session={'axis':2,'controller_before':{'values':{'Kp':2}}}
        self.assertTrue(frequency_rows(panel.rows))
        self.assertEqual(frequency_rows(panel.rows[:1]),[])
        with tempfile.TemporaryDirectory() as directory:
            path=str(Path(directory)/'capture.ecmcscan')
            with patch.object(QtWidgets.QFileDialog,'getSaveFileName',return_value=(path,'')):
                panel.save_sweep()
            with patch.object(QtWidgets.QFileDialog,'getOpenFileName',return_value=(path,'')):
                rows,session=panel._read_sweep()
            self.assertEqual(rows,panel.rows)
            self.assertEqual(session,panel.session)
        panel.close()
