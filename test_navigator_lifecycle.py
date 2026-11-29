"""Offline tests for Navigator tool shutdown and tab reuse."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest.mock import patch
from qt_compat import QtCore, QtWidgets
from ecmc_ioc_navigator import IocNavigator


class RefusingTool(QtWidgets.QWidget):
    def closeEvent(self, event):
        event.ignore()


class NavigatorLifecycleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.nav = IocNavigator(prefix="DEMO", demo=True)
        self.nav.show()
        self.app.processEvents()

    def tearDown(self):
        self.nav.close()
        self.nav.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.app.processEvents()

    def test_explicit_session_mode(self):
        self.assertIn("DEMO", self.nav.session_label.text())
        with patch.dict(os.environ, {"ECMC_ONLINE_SESSION": "simulation"}):
            with patch.object(IocNavigator, "refresh", lambda self: None):
                navigator = IocNavigator(prefix="CUSTOM", demo=False)
                try:
                    self.assertIn("SIMULATION", navigator.windowTitle())
                    self.assertIn("not discovered", navigator.session_label.text())
                    navigator._snapshot = {"prefix": "CUSTOM"}
                    navigator._update_session_label()
                    self.assertEqual(navigator.session_label.text(), "SIMULATION · CUSTOM")
                    navigator.prefix_edit.setText("OTHER")
                    self.assertIn("refresh required", navigator.session_label.text())
                finally:
                    navigator.close()
                    navigator.deleteLater()
                    self.app.processEvents()

    def test_close_axis_tab_stops_monitoring(self):
        self.nav._open_native_axis_expert(self.nav._snapshot["axes"][0])
        panel = self.nav.tabs.currentWidget()
        self.app.processEvents()
        self.nav._close_tool_tab(self.nav.tabs.currentIndex())
        self.assertTrue(panel._closed)
        self.assertFalse(panel.timer.isActive())
        self.assertFalse(panel._pvs)
        self.assertNotIn(panel, self.nav._embedded_tools)
        self.assertTrue(self.nav.tabs.currentWidget().property("placeholder"))

    def test_config_reuse_and_shutdown(self):
        axis = self.nav._snapshot["axes"][0]
        self.nav._open_axis_config(axis)
        config = self.nav.tabs.currentWidget()
        self.app.processEvents()
        self.assertTrue(config.demo)
        self.assertFalse(config._auto_read_on_startup)
        self.nav._open_axis_config(axis)
        self.assertIs(self.nav.tabs.currentWidget(), config)
        self.assertEqual(self.nav.tabs.count(), 1)
        self.nav._open_native_axis_expert(axis)
        expert = self.nav.tabs.currentWidget()
        self.assertTrue(self.nav.close())
        self.assertTrue(config._closed)
        self.assertFalse(config._poll_timer.isActive())
        self.assertTrue(expert._closed)
        self.assertFalse(expert.timer.isActive())
        self.assertFalse(self.nav._health_timer.isActive())
        self.assertFalse(self.nav._embedded_tools)

    def test_refused_close_keeps_tool(self):
        tool = RefusingTool()
        self.nav._add_tool_tab(tool, "Refuses close")
        self.nav._close_tool_tab(self.nav.tabs.currentIndex())
        self.assertIs(self.nav.tabs.currentWidget(), tool)
        self.assertIn(tool, self.nav._embedded_tools)
        self.assertFalse(self.nav.close())
        self.assertFalse(self.nav._closing)
        # Remove the deliberately refusing fixture before teardown.
        self.nav.tabs.removeTab(self.nav.tabs.indexOf(tool))
        self.nav._embedded_tools.remove(tool)
        tool.deleteLater()
