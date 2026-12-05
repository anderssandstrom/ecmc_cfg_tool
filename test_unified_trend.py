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

    def test_axis_context_is_fixed(self):
        client=Mock()
        client.get.return_value="1"
        context=AxisTuningContext(client,"TEST","7","TEST:M1",lambda:False)
        self.assertEqual(context.read("GetAxisJerk"),1.)
        client.put.assert_any_call("TEST:MCU-Cmd.AOUT","GetAxisJerk(7)",wait=True)
        with self.assertRaises(RuntimeError):
            context.write_jerk(2.)
