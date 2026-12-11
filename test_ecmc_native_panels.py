import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import unittest
from qt_compat import QtWidgets
from ecmc_plugin_monitor import plugin_pv
from ecmc_axis_expert_panel import AxisExpertPanel
from ecmc_ioc_dashboard import IocDashboard
from ecmc_native_diagnostic_panel import NativeDiagnosticPanel

class NativePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    def test_plugin_names(self):
        self.assertEqual(plugin_pv("IOC","Signal"),"IOC:Signal")
        with self.assertRaises(ValueError): plugin_pv("IOC","OTHER:Signal")
    def test_axis_demo(self):
        panel=AxisExpertPanel("DEMO:X",1,demo=True)
        try:
            panel.show()
            self.app.processEvents()
            panel.arm.setChecked(True)
            panel.move_velocity.setText("1")
            panel._press_jog(1,panel._jog_buttons[1])
            self.assertTrue(panel._demo_motion[True].active)
            panel._release_jog()
            self.assertFalse(panel._demo_motion[True].active)
            panel.interface.setCurrentIndex(1)
            self.app.processEvents()
            panel.interface.setCurrentIndex(0)
            self.app.processEvents()
        finally:
            panel.close()
            panel.deleteLater()
            self.app.processEvents()
    def test_stop_kill_preserve_write_setting(self):
        panel=AxisExpertPanel("DEMO:X",1,demo=True)
        try:
            panel.show()
            self.app.processEvents()
            for interface in (0,1):
                panel.interface.setCurrentIndex(interface)
                self.app.processEvents()
                for checked in (True,False):
                    panel.arm.setChecked(checked)
                    for action in (panel._stop_motion,panel._kill_motion,panel.cancel_pending_motion):
                        action()
                        self.assertEqual(panel.arm.isChecked(),checked)
                panel.set_write_protected(True)
                panel._stop_motion()
                panel._kill_motion()
                self.assertFalse(panel.arm.isChecked())
                panel.set_write_protected(False)
                self.assertTrue(panel.arm.isChecked())
        finally:
            panel.close()
            panel.deleteLater()
            self.app.processEvents()

    def test_diagnostics(self):
        for kind,obj in (("plugin",0),("state_machine",0),("safety_plugin",0),("thread",None)):
            panel=NativeDiagnosticPanel("DEMO",kind,obj,demo=True)
            try:
                panel.show()
                self.app.processEvents()
                panel._tick()
            finally:
                panel.close()
                panel.deleteLater()
                self.app.processEvents()
    def test_safety_timing_histogram(self):
        panel=NativeDiagnosticPanel("DEMO","safety_plugin",0,demo=True)
        try:
            panel.show()
            self.app.processEvents()
            profile=panel.safety_profile
            profile._tick()
            self.assertTrue(profile._can_write("DEMO:MCU-SafetyProfileEnable"))
            history=profile.timing_histogram.history
            for key in ("ExeAvg","ExeMax","ExeMin"):
                self.assertTrue(history.samples[key])
                self.assertLess(history.samples[key][-1],100)
            profile.timing_histogram.clear()
            self.assertFalse(history.samples)
        finally:
            panel.close()
            panel.deleteLater()
            self.app.processEvents()
    def test_dashboard(self):
        panel=IocDashboard({"prefix":"DEMO"},lambda key:None,lambda kill:None,demo=True)
        try:
            panel.show()
            self.app.processEvents()
            panel._tick()
        finally:
            panel.close()
            panel.deleteLater()
            self.app.processEvents()
