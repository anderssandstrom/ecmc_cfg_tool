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
        factory=Mock(side_effect=lambda parent:TuningWindow(parent,None,"TEST:M1",demo=True))
        try:
            window.attach_tuning(factory,True)
            window.attach_tuning(factory,True)
            self.assertEqual(factory.call_count,1)
            self.assertEqual(window._pages.count(),2)
            self.assertIs(window._pages.currentWidget(),window._tuning)
            self.assertFalse(window._tuning.active)
        finally:
            window.close()
    def test_close_refused_until_stop_confirmed(self):
        window=HardwareTrendWindow(["TEST:M1-PosAct"],demo_value=lambda _:0.)
        window.attach_tuning(lambda parent:TuningWindow(parent,None,"TEST:M1",demo=True))
        with patch.object(window._tuning,"close",return_value=False):
            self.assertFalse(window.close())
            self.assertFalse(window._closed)
        window.close()
    def test_axis_context_is_fixed(self):
        client=Mock()
        client.get.return_value="1"
        context=AxisTuningContext(client,"TEST","7","TEST:M1",lambda:False)
        self.assertEqual(context.read("GetAxisJerk"),1.)
        client.put.assert_any_call("TEST:MCU-Cmd.AOUT","GetAxisJerk(7)",wait=True)
        with self.assertRaises(RuntimeError):
            context.write_jerk(2.)
