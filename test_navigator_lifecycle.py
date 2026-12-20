"""Offline tests for Navigator tool shutdown and tab reuse."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest.mock import patch, Mock
from types import SimpleNamespace
from qt_compat import QtCore, QtWidgets
from ecmc_ioc_navigator import IocNavigator
from ecmc_mtn_qt import MotionWindow
from ecmc_cntrl_qt import CntrlWindow
from ecmc_axis_cfg import AxisYamlConfigWindow
from ecmc_iso230_qt import Iso230Window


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

    def test_axis_tuning_tabs_are_only_shown_for_real_axes(self):
        for axis, value, expected in zip(
            self.nav._snapshot["axes"], ("1", "2"), (["Trend", "Excitation", "Analysis"], ["Trend"])
        ):
            with self.subTest(axis_type=value):
                self.nav._open_native_axis_expert(dict(axis, axis_type=value))
                panel = self.nav.tabs.currentWidget()
                self.assertEqual(panel._tuning_action is not None, value == "1")
                scan = next((a for a in panel.extra_menu.actions() if a.text()=="Scan"),None)
                self.assertEqual(scan is not None,value == "1")
                panel._trend_position()
                window = self.nav._hardware_trends[-1]
                self.assertEqual([window._pages.tabText(i) for i in range(window._pages.count())], expected)
                if value == "1":
                    count=len(self.nav._hardware_trends)
                    window.hide()
                    scan.trigger()
                    self.assertFalse(window.isVisible())
                    self.assertEqual(len(self.nav._hardware_trends),count)
                    self.assertTrue(window._tuning.isVisible())

    def test_motion_shortcut_does_not_open_trend(self):
        axis=dict(self.nav._snapshot["axes"][0],axis_type="1")
        self.nav._open_native_axis_expert(axis)
        panel=self.nav.tabs.currentWidget()
        next(a for a in panel.extra_menu.actions() if a.text()=="Scan").trigger()
        window=self.nav._hardware_trends[-1]
        self.assertFalse(window.isVisible())
        self.assertTrue(window._tuning.isVisible())
        self.assertEqual(window._pvs,[])
        motion=window._tuning
        panel._trend_position()
        self.assertTrue(window.isVisible())
        self.assertEqual(len(window._pvs),4)
        self.assertIs(window._tuning,motion)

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

    def test_online_axis_config_enables_initial_read_only_for_new_tab(self):
        nav = self.nav
        class FakeConfig(QtWidgets.QWidget):
            def __init__(self, **kw):
                super().__init__()
                self.cmd_pv = QtWidgets.QLineEdit(kw["default_cmd_pv"], self)
                self.qry_pv = QtWidgets.QLineEdit(kw["default_qry_pv"], self)
                self.axis_edit = QtWidgets.QLineEdit(kw["axis_id"], self)
            def _axis_id(self):
                return self.axis_edit.text()
        nav._demo = False
        try:
            with patch("ecmc_ioc_navigator.AxisYamlConfigWindow", side_effect=FakeConfig) as create:
                nav._open_axis_config({"id": "1"})
                config = nav.tabs.currentWidget()
                self.assertTrue(create.call_args.kwargs["auto_read_on_startup"])
                nav._open_axis_config({"id": "1"})
                self.assertIs(nav.tabs.currentWidget(), config)
                self.assertEqual(create.call_count, 1)
        finally:
            nav._demo = True

    def test_axis_expert_config_action_uses_normal_launcher(self):
        nav = self.nav
        axis = nav._snapshot["axes"][0]
        nav._demo = False
        try:
            with patch.object(nav, "_add_tool_tab"), patch.object(nav, "_open_axis_config") as open_config:
                from ecmc_axis_expert_panel import AxisExpertPanel
                with patch.object(AxisExpertPanel, "__init__", autospec=True) as factory:
                    factory.side_effect = lambda self,*args,**kwargs: QtWidgets.QWidget.__init__(self)
                    nav._open_native_axis_expert(axis)
                actions = dict(factory.call_args.kwargs["actions"])
                actions["Axis config"]()
                open_config.assert_called_once_with(axis, prefix=nav._snapshot["prefix"])
        finally:
            nav._demo = True

    def test_axis_config_reuse_tracks_current_axis_and_command_pvs(self):
        nav = self.nav
        nav._open_axis_config({"id": "1"})
        original = nav.tabs.currentWidget()
        original.axis_edit.setText("2")
        nav._open_axis_config({"id": "2"})
        self.assertIs(nav.tabs.currentWidget(), original)
        nav._open_axis_config({"id": "1"})
        second = nav.tabs.currentWidget()
        self.assertIsNot(second, original)
        second.cmd_pv.setText("OTHER:MCU-Cmd.AOUT")
        second.qry_pv.setText("OTHER:MCU-Cmd.AINP")
        nav._open_axis_config({"id": "1"})
        self.assertIsNot(nav.tabs.currentWidget(), second)
        self.assertEqual(nav.tabs.count(), 3)

    def test_motion_and_iso230_reuse_current_target(self):
        nav = self.nav
        class FakeAxisTool(QtWidgets.QWidget):
            def __init__(self, prefix, axis_id, *args, **kwargs):
                super().__init__()
                self.prefix_edit = QtWidgets.QLineEdit(prefix, self)
                self.axis_edit = QtWidgets.QLineEdit(axis_id, self)
            def _axis_id_text(self):
                return self.axis_edit.text()
        for kind, factory, launch in (
                ("motion", "MotionWindow", nav._open_motion),
                ("iso230", "Iso230Window", nav._open_iso230)):
            with self.subTest(kind=kind), patch(
                    "ecmc_ioc_navigator."+factory, side_effect=FakeAxisTool) as create:
                launch({"id": "1"})
                first = nav.tabs.currentWidget()
                launch({"id": "1"})
                self.assertIs(nav.tabs.currentWidget(), first)
                first.axis_edit.setText("2")
                launch({"id": "2"})
                self.assertIs(nav.tabs.currentWidget(), first)
                first.prefix_edit.setText("OTHER")
                launch({"id": "2"})
                second = nav.tabs.currentWidget()
                self.assertIsNot(second, first)
                self.assertEqual(create.call_count, 2)
                nav._close_tool_tab(nav.tabs.currentIndex())
                launch({"id": "2"})
                self.assertEqual(create.call_count, 3)

    def test_controller_reuse_checks_both_command_pvs(self):
        nav = self.nav
        class FakeController(QtWidgets.QWidget):
            def __init__(self, **kw):
                super().__init__()
                self.cmd_pv = QtWidgets.QLineEdit(kw["default_cmd_pv"], self)
                self.qry_pv = QtWidgets.QLineEdit(kw["default_qry_pv"], self)
                self.axis_all_edit = QtWidgets.QLineEdit(kw["default_axis_id"], self)
        with patch("ecmc_ioc_navigator.CntrlWindow", side_effect=FakeController) as create:
            nav._open_controller({"id": "1"})
            first = nav.tabs.currentWidget()
            nav._open_controller({"id": "1"})
            self.assertIs(nav.tabs.currentWidget(), first)
            first.axis_all_edit.setText("2")
            nav._open_controller({"id": "2"})
            self.assertIs(nav.tabs.currentWidget(), first)
            first.qry_pv.setText("OTHER:MCU-Cmd.AINP")
            nav._open_controller({"id": "2"})
            self.assertIsNot(nav.tabs.currentWidget(), first)
            self.assertEqual(create.call_count, 2)

    def test_cross_tool_menu_forwarding_and_standalone_fallback(self):
        for cls, action, fallback in (
                (MotionWindow, "axis", "_open_axis_window"),
                (CntrlWindow, "motion", "_open_motion_window"),
                (AxisYamlConfigWindow, "controller", "_open_controller_window"),
                (Iso230Window, "motion", "_open_motion_window")):
            with self.subTest(tool=cls.__name__):
                source = SimpleNamespace(
                    open_app_combo=Mock(), _reset_open_app_combo=Mock(),
                    prefix_edit=QtWidgets.QLineEdit("OTHER:IOC"),
                    cmd_pv=QtWidgets.QLineEdit("OTHER:IOC:MCU-Cmd.AOUT"),
                    qry_pv=QtWidgets.QLineEdit("OTHER:IOC:MCU-Cmd.AINP"),
                    axis_all_edit=QtWidgets.QLineEdit("7"),
                    _axis_id_text=lambda: "7", _axis_id=lambda: "7",
                    _embedded_axis_launcher=Mock(return_value=True), _log=Mock())
                source.open_app_combo.itemData.return_value = action
                legacy = Mock()
                setattr(source, fallback, legacy)
                cls._on_open_app_selected(source, 1)
                source._embedded_axis_launcher.assert_called_once_with(action, "OTHER:IOC", "7")
                legacy.assert_not_called()
                source._reset_open_app_combo.assert_called_once()
                if cls in (CntrlWindow, AxisYamlConfigWindow):
                    source.qry_pv.setText("WRONG:IOC:MCU-Cmd.AINP")
                    source._embedded_axis_launcher.reset_mock()
                    cls._on_open_app_selected(source, 1)
                    source._embedded_axis_launcher.assert_not_called()
                    legacy.assert_not_called()
                    source.qry_pv.setText("OTHER:IOC:MCU-Cmd.AINP")
                source._embedded_axis_launcher.return_value = False
                cls._on_open_app_selected(source, 1)
                legacy.assert_called_once_with()
                del source._embedded_axis_launcher
                cls._on_open_app_selected(source, 1)
                self.assertEqual(legacy.call_count, 2)

    def test_navigation_routes_explicit_prefix_and_blocks_demo_live_launch(self):
        nav = self.nav
        with patch.object(nav, "_open_motion") as motion, patch.object(nav, "_open_axis_config") as config:
            self.assertTrue(nav._navigate_axis_tool("motion", "OTHER:IOC", "7"))
            motion.assert_not_called()
            self.assertTrue(nav._navigate_axis_tool("axis", "OTHER:IOC:", "7"))
            config.assert_called_once_with({"id": "7"}, prefix="OTHER:IOC")
            nav._demo = False
            try:
                self.assertTrue(nav._navigate_axis_tool("motion", "OTHER:IOC", "7"))
                motion.assert_called_once_with({"id": "7"}, prefix="OTHER:IOC")
                motion.reset_mock()
                self.assertTrue(nav._navigate_axis_tool("motion", "OTHER:IOC", "invalid"))
                motion.assert_not_called()
                nav.embed_tools_check.setChecked(False)
                self.assertFalse(nav._navigate_axis_tool("motion", "OTHER:IOC", "7"))
                motion.assert_not_called()
            finally:
                nav._demo = True
                nav.embed_tools_check.setChecked(True)

    def test_embedded_daq_preserves_presets_and_unarmed_trigger(self):
        nav = self.nav
        pvs = ["OTHER:M1-PosAct", "OTHER:M1-Busy"]
        with patch.object(nav, "_open_daq") as open_daq:
            self.assertTrue(nav._navigate_daq("OTHER", pvs, pvs[1]))
            open_daq.assert_not_called()
            nav._demo = False
            try:
                self.assertTrue(nav._navigate_daq("OTHER", pvs, pvs[1]))
                open_daq.assert_called_once_with(pvs, prefix="OTHER",
                    motion_trigger=pvs[1], title="Triggered DAQ")
                nav.embed_tools_check.setChecked(False)
                self.assertFalse(nav._navigate_daq("OTHER", pvs))
            finally:
                nav._demo = True
                nav.embed_tools_check.setChecked(True)
        class FakeDaq(QtWidgets.QWidget):
            def __init__(self, **kwargs):
                super().__init__()
                self.trigger_pv = QtWidgets.QLineEdit(self)
                self.trigger_edge = QtWidgets.QComboBox(self)
                self.trigger_edge.addItems(["Rising", "Falling"])
                self.trigger_edge.setCurrentIndex(1)
                self.trigger_threshold = QtWidgets.QDoubleSpinBox(self)
                self.trigger_enabled = QtWidgets.QCheckBox(self)
                self.start_capture = Mock()
        with patch("ecmc_ioc_navigator.DaqWindow", side_effect=FakeDaq) as create:
            nav._open_daq(pvs, prefix="OTHER", motion_trigger=pvs[1])
            create.assert_called_once_with(default_prefix="OTHER", initial_pvs=pvs,
                                           timeout=max(nav.timeout, 2.0))
            pane = nav.tabs.currentWidget()
            self.assertEqual(pane.trigger_pv.text(), pvs[1])
            self.assertEqual(pane.trigger_edge.currentIndex(), 0)
            self.assertEqual(pane.trigger_threshold.value(), 0.5)
            self.assertTrue(pane.trigger_enabled.isChecked())
            pane.start_capture.assert_not_called()

    def test_motion_daq_menu_preserves_trigger_and_standalone_fallback(self):
        source = SimpleNamespace(prefix_edit=QtWidgets.QLineEdit("OTHER"),
            default_prefix="DEFAULT", motor_record_edit=QtWidgets.QLineEdit("OTHER:M1"),
            _embedded_daq_launcher=Mock(return_value=True), _log=Mock())
        with patch("ecmc_mtn_qt.launch_tool") as legacy:
            MotionWindow._open_daq_window(source, triggered=True)
            prefix, pvs, trigger = source._embedded_daq_launcher.call_args.args
            self.assertEqual(prefix, "OTHER")
            self.assertIn("OTHER:M1-VelAct", pvs)
            self.assertIn("OTHER:M1-Busy", pvs)
            self.assertEqual(trigger, "OTHER:M1-Busy")
            legacy.assert_not_called()
            source._embedded_daq_launcher.return_value = False
            MotionWindow._open_daq_window(source, triggered=True)
            legacy.assert_called_once_with("daq", prefix, *pvs, "--motion-trigger", trigger)

    def test_rtlog_launch_forwards_current_context(self):
        for cls in (MotionWindow, CntrlWindow, AxisYamlConfigWindow, Iso230Window):
            with self.subTest(tool=cls.__name__):
                source = SimpleNamespace(
                    prefix_edit=QtWidgets.QLineEdit("OTHER:IOC"),
                    default_prefix="DEFAULT", default_axis_id="1",
                    cmd_pv=QtWidgets.QLineEdit("OTHER:IOC:MCU-Cmd.AOUT"),
                    qry_pv=QtWidgets.QLineEdit("OTHER:IOC:MCU-Cmd.AINP"),
                    axis_all_edit=QtWidgets.QLineEdit("7"),
                    _axis_id_text=lambda: "7", _axis_id=lambda: "7",
                    _embedded_rtlog_launcher=Mock(return_value=True), _log=Mock())
                cls._open_rtlog_window(source)
                source._embedded_rtlog_launcher.assert_called_once_with("OTHER:IOC", "7")
                if cls in (CntrlWindow, AxisYamlConfigWindow):
                    source._embedded_rtlog_launcher.reset_mock()
                    source.qry_pv.setText("WRONG:IOC:MCU-Cmd.AINP")
                    cls._open_rtlog_window(source)
                    source._embedded_rtlog_launcher.assert_not_called()
                    source._log.assert_called_once()

    def test_rtlog_routing_validates_target_and_demo(self):
        nav = self.nav
        with patch.object(nav, "_open_rtlog") as launch:
            self.assertTrue(nav._navigate_rtlog("OTHER:IOC", "7"))
            launch.assert_not_called()
            nav._demo = False
            try:
                self.assertTrue(nav._navigate_rtlog("OTHER:IOC:", "7"))
                launch.assert_called_once_with({"id": "7"}, prefix="OTHER:IOC")
                launch.reset_mock()
                self.assertTrue(nav._navigate_rtlog("OTHER:IOC", "invalid"))
                launch.assert_not_called()
                nav.embed_tools_check.setChecked(False)
                self.assertFalse(nav._navigate_rtlog("OTHER:IOC", "7"))
                launch.assert_not_called()
            finally:
                nav._demo = True
                nav.embed_tools_check.setChecked(True)
        with patch("ecmc_ioc_navigator.RtLogWindow", return_value=QtWidgets.QWidget()) as create:
            nav._open_rtlog({"id": "7"}, prefix="OTHER:IOC")
            create.assert_called_once_with(prefix="OTHER:IOC", timeout=max(nav.timeout, 2.0),
                poll_ms=250, history_limit=200, launch_axis_id="7")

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
