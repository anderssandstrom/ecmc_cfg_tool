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
        self.assertEqual({panel.mode.itemData(i) for i in range(panel.mode.count())},{'sine','stepped','step','chirp'})
        for key,value in dict(MinPos=-1,MaxPos=1,MaxVel=1,MaxAcc=20,MaxLag=.1,RampTime=.5).items():
            panel.limits[key].setText(str(value))
        for mode,code in [('step',1),('chirp',2),('sine',0)]:
            panel.mode.setCurrentIndex(panel.mode.findData(mode))
            self.assertEqual(panel.settings()['Mode'],code)
        panel.close()
    def test_broadband_session_round_trip(self):
        panel=ExcitationAnalysis()
        for mode in ('step','chirp'):
            data,meta,settings=broadband_tests.BroadbandTests().capture(mode)
            panel.add_result(broadband_response(data,meta,2,settings))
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
