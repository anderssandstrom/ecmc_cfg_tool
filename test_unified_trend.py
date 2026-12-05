import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import unittest
from unittest.mock import Mock, patch
from qt_compat import QtWidgets
from ecmc_hardware_trend import HardwareTrendWindow
from ecmc_tuning_qt import TuningWindow
from ecmc_axis_tuning_context import AxisTuningContext

class UnifiedTrendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    def test_signal_tables_cap_visible_rows(self):
        window=HardwareTrendWindow([])
        try:
            panel=window._fast_capture
            series={f"plcs.plc0.static.counter{i}":[(0.,float(i))]
                    for i in range(8)}
            panel._refresh_curves(series)
            window._pvs=list(series)
            for key in series:
                window._visible[key]=True
                window._colors[key]="#287bc0"
                window._axes[key]="Left"
            window._refresh_table()
            for table in (window.curves,panel.curves):
                self.assertEqual(table.rowCount(),8)
                self.assertLess(table.height(),table.horizontalHeader().height()+
                                4*table.rowHeight(0))
        finally:
            window.close()

    def test_rt_individual_scaling(self):
        window=HardwareTrendWindow([])
        try:
            panel=window._fast_capture
            panel.resize(900,600)
            position="ax1.enc.actpos"
            velocity="ax1.enc.actvel"
            counter="plcs.plc0.static.counter"
            series={position:[(0.,1.),(1.,2.)],
                    velocity:[(0.,0.),(1.,1.)],
                    counter:[(0.,6000.),(1.,7000.)]}
            panel._display(series,live=False)
            panel.curves.cellWidget(2,3).setCurrentText("Auto")
            self.assertEqual(panel.plot.auto_keys,{counter})
            self.assertEqual(panel.plot.right_keys,{velocity})
            panel.plot.resize(700,250)
            panel.plot.grab()
            ranges=panel.plot._paint_view[1]
            self.assertAlmostEqual(ranges[1][0],.95)
            self.assertAlmostEqual(ranges[1][1],2.05)
            self.assertEqual(panel.plot.auto_ranges[counter],(5950.,7050.))
            self.assertEqual(panel._displayed[counter],series[counter])
            panel.curves.cellWidget(2,3).setCurrentText("Left")
            self.assertFalse(panel.plot.auto_keys)
            panel.plot.grab()
            self.assertGreater(panel.plot._paint_view[1][1][1],7000.)
        finally:
            window.close()

    def test_attach_and_reuse(self):
        window=HardwareTrendWindow(["TEST:M1-PosAct"],demo_value=lambda _:0.)
        factory=Mock(side_effect=lambda parent:TuningWindow(parent,None,"TEST:M1",demo=True,compact=True))
        try:
            window.attach_tuning(factory,True)
            window.attach_tuning(factory,True)
            self.assertEqual(factory.call_count,1)
            self.assertEqual(window._pages.count(),2)
            self.assertIs(window._pages.currentWidget(),window._trend_page)
            self.assertTrue(window._tuning.isWindow())
            self.assertIsNone(window._tuning.position)
            self.assertIsNone(window._tuning.error)
            self.assertFalse(window._tuning.active)
        finally:
            window.close()
    def test_fast_capture_shares_motion_panel(self):
        window=HardwareTrendWindow([])
        try:
            panel=window._fast_capture
            panel.set_axis("TEST",1)
            self.assertTrue(panel.motion_button.isHidden())
            factory=Mock(side_effect=lambda parent:TuningWindow(parent,None,"TEST:M1",demo=True,compact=True))
            window.attach_tuning(factory)
            window._pages.setCurrentWidget(panel)
            self.assertFalse(panel.motion_button.isHidden())
            panel.motion_button.click()
            self.assertTrue(window._tuning.isVisible())
            window.motion_button.click()
            self.assertEqual(factory.call_count,1)
            panel.prefix.setText("OTHER")
            self.assertTrue(panel.motion_button.isHidden())
            panel.prefix.setText("TEST")
            self.assertFalse(panel.motion_button.isHidden())
        finally:
            window.close()

    def test_close_refused_until_stop_confirmed(self):
        window=HardwareTrendWindow(["TEST:M1-PosAct"],demo_value=lambda _:0.)
        window.attach_tuning(lambda parent:TuningWindow(parent,None,"TEST:M1",demo=True,compact=True))
        with patch.object(window._tuning,"close",return_value=False):
            self.assertFalse(window.close())
            self.assertFalse(window._closed)
        window.close()
    def test_motion_close_after_ioc_disconnect(self):
        panel=TuningWindow(None,None,"TEST:M1",demo=True,compact=True)
        panel.demo=False
        panel.stop_pending=True
        panel.pvs={"Stat":Mock(connected=False)}
        try:
            with patch.object(QtWidgets.QMessageBox,"warning",return_value=QtWidgets.QMessageBox.No):
                self.assertFalse(panel.close())
                self.assertTrue(panel.stop_pending)
            with patch.object(QtWidgets.QMessageBox,"warning",return_value=QtWidgets.QMessageBox.Yes):
                self.assertTrue(panel.close())
                self.assertFalse(panel.stop_pending)
                self.assertFalse(panel.active)
                self.assertFalse(panel.timer.isActive())
                self.assertFalse(panel.pvs)
        finally:
            panel.demo=True
            panel.close()

    def test_compact_snake_scan_defaults(self):
        panel=TuningWindow(None,None,"TEST:M1",demo=True,compact=True)
        try:
            self.assertFalse(panel.relative.isChecked())
            self.assertTrue(panel.snake.isChecked())
            self.assertEqual(float(panel.inputs['dwell'].text()),0.)
            self.assertEqual(float(panel.inputs['a'].text()),0.)
            self.assertAlmostEqual(float(panel.inputs['b'].text()),.1)
            panel.inputs['a'].clear()
            panel.inputs['b'].clear()
            panel.sim_pos=3.
            panel.sim_target=4.
            panel.tweak_edit.setText("0.25")
            panel._initialize_compact_scan()
            self.assertEqual(float(panel.inputs['a'].text()),3.)
            self.assertEqual(float(panel.inputs['b'].text()),3.25)
            panel.sim_pos=5.
            panel._initialize_compact_scan()
            self.assertEqual(float(panel.inputs['a'].text()),3.)
        finally:
            panel.close()

    def test_compact_tweak_and_write_protection(self):
        allowed=[False]
        panel=TuningWindow(None,None,"TEST:M1",demo=True,compact=True,
                           writes_allowed=lambda:allowed[0])
        try:
            panel.show()
            panel.tweak_edit.setText("0.5")
            panel.tweak_move(1)
            self.assertFalse(panel.tweak_pending)
            allowed[0]=True
            panel.tweak_move(1)
            self.assertTrue(panel.tweak_pending)
            self.assertAlmostEqual(panel.sim_target,0.5)
            panel.tweak_move(1)
            self.assertAlmostEqual(panel.sim_target,0.5)
            panel.stop_scan()
            self.assertFalse(panel.tweak_pending)
        finally:
            panel.close()

    def test_compact_position_readback_keeps_tweak_geometry(self):
        panel=TuningWindow(None,None,"TEST:M1",demo=True,compact=True)
        try:
            panel.show()
            self.app.processEvents()
            widgets=(panel.tweak_edit,panel.tweak_minus,panel.tweak_plus,panel.actual_label)
            geometry=[w.geometry().getRect() for w in widgets]
            for value in ("0","-0.000999999","123456","-1.23456e+100","—"):
                panel.actual_label.setText(value)
                panel.layout().activate()
                self.app.processEvents()
                self.assertEqual([w.geometry().getRect() for w in widgets],geometry)
        finally:
            panel.close()

    def test_mixed_stream_keeps_epics_and_rt_independent(self):
        window=HardwareTrendWindow([])
        try:
            epics="TEST:M1-PosAct"
            with patch("ecmc_pv_subscriptions.shared_subscriptions.acquire") as acquire:
                window.add_pv(epics)
                callback=acquire.call_args.kwargs["callback"]
            callback(value=42.,severity=0)
            window._tick()
            epics_before=list(window.trend.samples[epics])
            self.assertEqual(epics_before[-1][1],42.)
            window._rt_started("TEST",("ax1.enc.actpos","ax1.traj.setpos"),"live")
            a="RT TEST:ax1.enc.actpos"
            b="RT TEST:ax1.traj.setpos"
            self.assertNotIn(a,window._pvs)
            self.assertNotIn(b,window._pvs)
            self.assertTrue(window._add_rt_to_trend("ax1.enc.actpos"))
            self.assertTrue(window._add_rt_to_trend("ax1.traj.setpos"))
            self.assertTrue(window._add_rt_to_trend("ax1.enc.actpos"))
            self.assertEqual(window._pvs.count(a),1)
            info=dict(rate=1000,sequence=0,dropped=0,missing=0)
            window._rt_data({"ax1.enc.actpos":[(0.,1.),(.001,2.)],
                             "ax1.traj.setpos":[(0.,3.),(.001,4.)]},info)
            window._rt_data({"ax1.enc.actpos":[(0.,1.),(.001,2.),(.004,5.)],
                             "ax1.traj.setpos":[(0.,3.),(.001,4.),(.004,6.)]},info)
            self.assertEqual([v for _,v in window.trend.samples[a]],[1.,2.,None,5.])
            self.assertEqual([t for t,_ in window.trend.samples[a]],
                             [t for t,_ in window.trend.samples[b]])
            self.assertAlmostEqual(window.trend.samples[a][1][0]-window.trend.samples[a][0][0],.001)
            self.assertIn(a,window.trend.sampled_keys)
            self.assertNotIn(epics,window.trend.sampled_keys)
            window._rt_finished()
            window._rt_started("TEST",("ax1.enc.actpos",),"live")
            window._rt_data({"ax1.enc.actpos":[(0.,9.)]},info)
            self.assertEqual(list(window.trend.samples[epics]),epics_before)
            callback(value=43.,severity=0)
            window._tick()
            self.assertEqual(window.trend.samples[epics][-1][1],43.)
            self.assertEqual(window.trend.samples[a][-1][1],9.)
            self.assertEqual(window.trend.samples[a][-2][1],None)
            self.assertTrue(all(x[0]<y[0] for x,y in zip(window.trend.samples[a],list(window.trend.samples[a])[1:])))
            window._rt_finished()
        finally:
            window.close()

    def test_rt_opt_in_after_capture_started(self):
        window=HardwareTrendWindow([])
        try:
            panel=window._fast_capture
            window._pages.setCurrentWidget(panel)
            window._rt_started("TEST",("ax1.enc.actpos","ax1.traj.setpos"),"live")
            info=dict(rate=1000,sequence=0,dropped=0,missing=0)
            series={"ax1.enc.actpos":[(0.,1.),(.001,2.)],
                    "ax1.traj.setpos":[(0.,3.),(.001,4.)]}
            panel._live_result(series,info)
            self.assertEqual(window._pvs,[])
            self.assertIs(window._pages.currentWidget(),panel)
            panel.add_to_trend.emit("ax1.enc.actpos")
            key="RT TEST:ax1.enc.actpos"
            self.assertEqual(window._pvs,[key])
            self.assertEqual([v for _,v in window.trend.samples[key]],[1.,2.])
            self.assertTrue(window._add_rt_to_trend("ax1.enc.actpos"))
            self.assertEqual(window._pvs,[key])
            window._rt_finished()
            panel.add_to_trend.emit("ax1.traj.setpos")
            other="RT TEST:ax1.traj.setpos"
            self.assertEqual([t for t,_ in window.trend.samples[key]],
                             [t for t,_ in window.trend.samples[other]])
        finally:
            window.close()

    def test_live_rt_tab_keeps_display_buffer(self):
        window=HardwareTrendWindow([])
        try:
            panel=window._fast_capture
            window._pages.setCurrentWidget(panel)
            series={"ax1.enc.actpos":[(0.,1.),(.001,2.)]}
            panel._live_result(series,dict(rate=1000,sequence=0,dropped=0,missing=0))
            self.assertEqual(panel.series,series)
            self.assertEqual(panel._displayed,series)
            self.assertTrue(panel.export.isEnabled())
        finally:
            window.close()

    def test_axis_context_is_fixed(self):
        client=Mock()
        client.get.return_value="1"
        context=AxisTuningContext(client,"TEST","7","TEST:M1",lambda:False)
        self.assertEqual(context.read("GetAxisJerk"),1.)
        client.put.assert_any_call("TEST:MCU-Cmd.AOUT","GetAxisJerk(7)",wait=True)
        with self.assertRaises(RuntimeError):
            context.write_jerk(2.)
