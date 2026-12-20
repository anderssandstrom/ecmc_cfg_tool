#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import json
from ecmc_caqtdm import launch_caqtdm, panel_directories
from ecmc_hardware_panel import HardwarePanel
from ecmc_compact_layout import BoundedTabWidget
from ecmc_hardware_trend import HardwareTrendWindow
from ecmc_app_launcher import script_command
from ecmc_diagnostic_presets import axis_diagnostic_pvs
from ecmc_settings import UiSettings
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ecmc_tree_health import object_prefix, health_pvs, health_status, is_problem
from qt_compat import QtCore, QtGui, QtWidgets
from ecmc_stream_qt import EpicsClient, MainWindow as StreamWindow, _join_prefix_pv
from ecmc_axis_cfg import AxisYamlConfigWindow
from ecmc_axis_hardware import (
    axis_hardware, write_axis_hardware_display, write_hardware_overview, write_motion_overview,
)
from ecmc_mtn_qt import MotionWindow
from ecmc_cntrl_qt import CntrlWindow
from ecmc_iso230_qt import Iso230Window
from ecmc_daq_qt import DaqWindow
from ecmc_plot_widgets import SeriesPlotWidget
from ecmc_acquisition import bounded_series, append_sample
from ecmc_rtlog_qt import RtLogWindow
from ecmc_ioc_tree import demo_ioc, discover_ioc, normalize_axis_type
from ecmc_sdo_qt import SdoBrowserWindow
from ecmc_ethercat_qt import EthercatToolWindow

INSTALLED_QT_DIR = Path("/ioc/modules/qt")


class DiscoverySignals(QtCore.QObject):
    finished = QtCore.pyqtSignal(object, str) if hasattr(QtCore, "pyqtSignal") else QtCore.Signal(object, str)


class DiscoveryTask(QtCore.QRunnable):
    def __init__(self, prefix, timeout, ssh_host_pv):
        super().__init__()
        self.prefix = prefix
        self.timeout = timeout
        self.ssh_host_pv = ssh_host_pv
        self.signals = DiscoverySignals()

    def run(self):
        try:
            client = EpicsClient(timeout=self.timeout)
            self.signals.finished.emit(discover_ioc(client, self.prefix, self.ssh_host_pv), "")
        except Exception as ex:
            self.signals.finished.emit({}, str(ex))


class StatusReadTask(QtCore.QRunnable):
    def __init__(self, pvs, timeout):
        super().__init__()
        self.pvs, self.timeout = pvs, timeout
        self.signals = DiscoverySignals()

    def run(self):
        try:
            client = EpicsClient(timeout=self.timeout)
            values = {}
            for pv in self.pvs:
                values[pv] = str(client.get(pv, as_string=True) or "").strip().strip('"')
            self.signals.finished.emit(values, "")
        except Exception as ex:
            self.signals.finished.emit({}, f"Could not read status values: {ex}")


class AxisHardwareTask(QtCore.QRunnable):
    def __init__(self, prefix, motor, master, timeout):
        super().__init__()
        self.signals = DiscoverySignals()
        self.prefix = prefix
        self.motor = motor
        self.master = master
        self.timeout = timeout

    def run(self):
        try:
            client = EpicsClient(timeout=self.timeout)
            self.signals.finished.emit(axis_hardware(client, self.prefix, self.motor, self.master), "")
        except Exception as ex:
            self.signals.finished.emit([], str(ex))


class ThreadTrendWindow(QtWidgets.QMainWindow):
    def __init__(self, pvs, title="Thread Timing", timeout=1.0, poll_ms=500, history_s=120.0, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(850, 520)
        self.pvs = [str(pv) for pv in pvs if str(pv).strip()]
        self.timeout = float(timeout)
        self.history_s = float(history_s)
        self._start = time.monotonic()
        self._samples = bounded_series(self.pvs, 100000)
        from ecmc_pv_subscriptions import shared_subscriptions
        self._trend_monitors = {}
        for pv in self.pvs:
            try:
                self._trend_monitors[pv] = shared_subscriptions.acquire(pv)
            except Exception:
                pass

        root = QtWidgets.QWidget()
        self.setCentralWidget(root)
        layout = QtWidgets.QVBoxLayout(root)
        top = QtWidgets.QHBoxLayout()
        self.status = QtWidgets.QLabel("Starting...")
        self.clear_btn = QtWidgets.QPushButton("Clear")
        self.clear_btn.clicked.connect(self._clear)
        top.addWidget(self.status, 1)
        top.addWidget(self.clear_btn)
        layout.addLayout(top)
        self.plot = SeriesPlotWidget()
        self.plot.set_axes(title=title, x_label="Time [s]", y_label="Value", empty_text="Waiting for samples...")
        layout.addWidget(self.plot, 1)

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(max(100, int(poll_ms)))

    def _clear(self):
        self._start = time.monotonic()
        self._samples = bounded_series(self.pvs, 100000)
        self.plot.set_series({})
        self.status.setText("Cleared")

    def _poll(self):
        now = time.monotonic()
        elapsed = now - self._start
        cutoff = elapsed - self.history_s
        ok = 0
        errors = []
        for pv in self.pvs:
            try:
                monitor = self._trend_monitors.get(pv)
                cached = monitor.snapshot() if monitor is not None else {}
                if not cached.get('connected') or cached.get('value') is None:
                    errors.append(f'{pv}: disconnected')
                    continue
                value = float(cached['value'])
            except Exception as ex:
                errors.append(f"{pv}: {ex}")
                continue
            if append_sample(self._samples[pv], elapsed, value, cutoff=cutoff):
                ok += 1
        self.plot.set_series(self._samples)
        if errors and ok == 0:
            self.status.setText(errors[0])
        else:
            self.status.setText(f"{ok}/{len(self.pvs)} PVs, {elapsed:.1f} s")

    def closeEvent(self, event):
        self.timer.stop()
        for monitor in self._trend_monitors.values():
            monitor.close()
        self._trend_monitors.clear()
        super().closeEvent(event)


class IocNavigator(QtWidgets.QMainWindow):
    DATA_ROLE = int(QtCore.Qt.UserRole)

    def __init__(
        self, prefix="IOC:ECMC", ssh_host="", ssh_host_pv="MCU-Cfg-Hostname", timeout=1.0, caqtdm_dir="", demo=False,
        parent=None, live_health=True
    ):
        super().__init__(parent, QtCore.Qt.Widget if parent is not None else QtCore.Qt.Window)
        self._session_mode = ("DEMO" if demo else "SIMULATION" if os.environ.get("ECMC_ONLINE_SESSION") == "simulation" else "EPICS")
        self.setWindowTitle("ecmc IOC Navigator [" + self._session_mode + "]")
        self.resize(980, 700)
        self.timeout = float(timeout)
        self.app_dir = Path(__file__).resolve().parent.parent
        default_qt = self.app_dir.parent / "ecmccfg" / "qt"
        self.caqtdm_dir = Path(caqtdm_dir).expanduser() if caqtdm_dir else default_qt
        self.caqtdm_override = caqtdm_dir or None
        self.safety_qt_dir = self.app_dir.parent / "ecmc_plugin_safety" / "qt"
        self.thread_pool = QtCore.QThreadPool.globalInstance()
        self._tasks = set()
        self._closing = False
        self._global_motion_pool = QtCore.QThreadPool(self)
        self._global_motion_pool.setMaxThreadCount(1)
        tools_menu = self.menuBar().addMenu("Engineering tools")
        for title, kind in (("Custom / multi-IOC dashboard", "dashboard"),
                            ("Axis parameter comparison", "axis_compare"),
                            ("Physical EtherCAT port map", "topology")):
            tools_menu.addAction(title, lambda checked=False, kind=kind: self._open_engineering_tool(kind))
        tools_menu.addAction("Motion sequencer", self._open_sequence_editor)
        tools_menu.addAction("Subscription diagnostics", self._open_subscription_diagnostics)
        self._snapshot = {}
        self._demo=demo
        self._health_pvs={}
        self._health_values={}
        self._health_generation=0
        self._health_client=None
        self._ssh_host = ssh_host
        self._embedded_tools = []
        self._build_ui(prefix, ssh_host, ssh_host_pv)
        protection_bar = self.addToolBar("Widget write protection")
        self.widget_protection = QtWidgets.QCheckBox("Write protection (axis / hardware / PLC)")
        self.widget_protection.setToolTip("Disable writes in native axis, hardware and PLC widgets. STOP and KILL remain available.")
        protection_bar.addWidget(self.widget_protection)
        self.widget_protection.toggled.connect(self._apply_widget_protection)
        self._ui_settings = None if demo or parent is not None else UiSettings('navigator')
        if self._ui_settings is not None:
            self._ui_settings.restore_geometry(self)
            self._ui_settings.restore_layout('workspace', self.workspace)
            self._ui_settings.restore_layout('tree_header', self.tree.header())
            self.embed_tools_check.setChecked(self._ui_settings.boolean('embed_tools', True))
        self._health_timer=QtCore.QTimer(self)
        self._health_timer.setInterval(500)
        self._health_timer.timeout.connect(self._update_health)
        self._health_timer.start()
        self.health_check.setChecked(live_health)
        if demo:
            self._snapshot = demo_ioc(prefix)
            self._ssh_host = ssh_host or self._snapshot["ssh_host"]
            self._populate(self._snapshot)
            self.statusBar().showMessage("Offline demo data loaded; launch actions are not simulated")
        else:
            QtCore.QTimer.singleShot(0, self.refresh)

    def _build_ui(self, prefix, ssh_host, ssh_host_pv):
        root = QtWidgets.QWidget()
        self.setCentralWidget(root)
        layout = QtWidgets.QVBoxLayout(root)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        workspace = self.workspace = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        workspace.setChildrenCollapsible(False)
        workspace.setHandleWidth(8)
        layout.addWidget(workspace, 1)

        navigator = QtWidgets.QWidget()
        navigator.setMinimumWidth(280)
        nav_layout = QtWidgets.QVBoxLayout(navigator)
        workspace.addWidget(navigator)

        nav_layout.setContentsMargins(4, 4, 4, 4)
        nav_layout.setSpacing(5)

        ioc_row = QtWidgets.QHBoxLayout()
        ioc_row.setSpacing(4)
        self.prefix_edit = QtWidgets.QLineEdit(prefix)
        self.prefix_edit.setPlaceholderText("IOC prefix")
        self.prefix_edit.setMinimumWidth(70)
        self.prefix_edit.returnPressed.connect(self.refresh)
        self.refresh_btn = QtWidgets.QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh)
        ioc_row.addWidget(QtWidgets.QLabel("IOC"))
        ioc_row.addWidget(self.prefix_edit, 1)
        ioc_row.addWidget(self.refresh_btn)
        nav_layout.addLayout(ioc_row)

        motion_row = QtWidgets.QHBoxLayout()
        motion_row.setSpacing(4)
        self.stop_all_btn = QtWidgets.QPushButton("■ Stop all")
        self.kill_all_btn = QtWidgets.QPushButton("⏻ Kill all")
        for button,kill in ((self.stop_all_btn,False),(self.kill_all_btn,True)):
            button.setStyleSheet("font-weight: bold; color: #c43c3c;")
            button.setToolTip("IOC-wide motion command; not a safety-rated emergency stop")
            button.clicked.connect(lambda checked=False,kill=kill: self._global_motion(kill))
            motion_row.addWidget(button)
        nav_layout.addLayout(motion_row)

        filter_row = QtWidgets.QHBoxLayout()
        filter_row.setSpacing(4)
        self.filter_edit = QtWidgets.QLineEdit()
        self.filter_edit.setPlaceholderText("Filter objects…")
        self.filter_edit.setMinimumWidth(60)
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._filter_tree)
        filter_row.addWidget(self.filter_edit, 1)
        self.collapse_tree_btn = QtWidgets.QPushButton("Collapse")
        self.collapse_tree_btn.setToolTip("Collapse or expand the navigator tree")
        self.collapse_tree_btn.clicked.connect(self._toggle_tree_collapsed)
        filter_row.addWidget(self.collapse_tree_btn)
        nav_layout.addLayout(filter_row)

        health_row = QtWidgets.QHBoxLayout()
        health_row.setSpacing(4)
        self.health_check = QtWidgets.QCheckBox("Live")
        self.health_check.setToolTip("Monitor visible object health. Problems mode scans all objects while enabled.")
        self.health_check.setChecked(True)
        self.health_check.toggled.connect(self._configure_health)
        self.errors_only = QtWidgets.QCheckBox("Problems")
        self.errors_only.setToolTip("Monitor all discovered objects and show reported problems (more subscriptions).")
        self.errors_only.toggled.connect(self._filter_tree)
        health_row.addWidget(self.health_check)
        health_row.addWidget(self.errors_only)
        health_row.addStretch(1)
        more = QtWidgets.QToolButton()
        more.setText("More")
        more.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        menu = QtWidgets.QMenu(more)
        menu.addAction("Capture incident…", self._export_health)
        menu.addAction("Open incident…", self._open_incident)
        menu.addSeparator()
        self.embed_tools_check = QtWidgets.QCheckBox("Open Python tools in tabs", navigator)
        self.embed_tools_check.setChecked(True)
        self.embed_tools_check.hide()
        embed_action = menu.addAction("Open tools in tabs")
        embed_action.setCheckable(True)
        embed_action.setChecked(True)
        embed_action.toggled.connect(self.embed_tools_check.setChecked)
        self.embed_tools_check.toggled.connect(embed_action.setChecked)
        self.host_pv_edit = QtWidgets.QLineEdit(ssh_host_pv, navigator)
        self.host_pv_edit.setPlaceholderText("Optional hostname PV or suffix")
        self.host_pv_edit.hide()
        menu.addAction("SSH host PV…", self._edit_ssh_host_pv)
        more.setMenu(menu)
        health_row.addWidget(more)
        nav_layout.addLayout(health_row)

        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["Object", "ID", "Type", "PV / Motor", "Health"])
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.tree.setIndentation(14)
        self.tree.setTextElideMode(QtCore.Qt.ElideMiddle)
        self.tree.setAlternatingRowColors(True)
        self.tree.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemDoubleClicked.connect(self._default_action)
        header = self.tree.header()
        for column in range(5):
            header.setSectionResizeMode(column, QtWidgets.QHeaderView.Interactive)
        header.setStretchLastSection(False)
        header.moveSection(header.visualIndex(4), 2)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeToContents)
        self.tree.setColumnWidth(2, 85)
        self.tree.setColumnWidth(3, 160)
        self.tree.setColumnHidden(3, True)
        self.tree.setColumnHidden(2, True)
        header.setToolTip("Right-click to show optional columns")
        header.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self._tree_header_menu)
        nav_layout.addWidget(self.tree, 1)

        self.tree.setToolTip("Double-click to open · Right-click for actions")

        right = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self.tabs = BoundedTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(QtCore.Qt.ElideNone)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self._close_tool_tab)
        self.close_all_tabs_btn = QtWidgets.QPushButton("Close all tabs")
        self.close_all_tabs_btn.clicked.connect(self._close_all_tool_tabs)
        self.tabs.setCornerWidget(self.close_all_tabs_btn, QtCore.Qt.TopRightCorner)
        self.tool_scroll = QtWidgets.QScrollArea()
        self.tool_scroll.setWidgetResizable(True)
        self.tool_scroll.setWidget(self.tabs)
        self.tool_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.tabs.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)
        self.tabs.setMinimumSize(0,0)
        right_layout.addWidget(self.tool_scroll, 1)
        self._add_workspace_placeholder()
        workspace.addWidget(right)
        workspace.setSizes([330, 650])
        self.busy_progress = QtWidgets.QProgressBar()
        self.busy_progress.setMaximumWidth(160)
        self.busy_progress.setRange(0, 0)
        self.busy_progress.setVisible(False)
        self.session_label = QtWidgets.QLabel()
        self.session_label.setStyleSheet("font-weight: bold; padding: 0 4px;")
        self.statusBar().addPermanentWidget(self.session_label)
        self._update_session_label()
        self.prefix_edit.textChanged.connect(self._update_session_label)
        self.statusBar().addPermanentWidget(self.busy_progress)
        self.statusBar().showMessage("Ready")

    def _update_session_label(self, *_):
        discovered = self._snapshot.get("prefix", "")
        requested = self._prefix()
        if self._demo:
            label = "DEMO · " + (discovered or requested)
            tip = "Offline demo data; no native IOC writes. External launch actions may not be simulated."
        elif discovered and discovered == requested:
            label = self._session_mode + " · " + discovered
            tip = ("Simulation launcher context; verify individual IOC connections." if self._session_mode == "SIMULATION" else "Discovered IOC; may control physical or simulated hardware. Check individual connection indicators.")
        elif discovered:
            label = self._session_mode + " · " + discovered + " (refresh required)"
            tip = "Displayed data belongs to the last discovered IOC, not the newly entered prefix."
        else:
            label = self._session_mode + " · not discovered"
            tip = "No IOC has been discovered yet."
        self.session_label.setText(label)
        self.session_label.setToolTip(tip)

    def _edit_ssh_host_pv(self):
        value, accepted = QtWidgets.QInputDialog.getText(
            self, "SSH host PV", "Hostname PV or suffix:",
            QtWidgets.QLineEdit.Normal, self.host_pv_edit.text())
        if accepted:
            self.host_pv_edit.setText(value.strip())

    def _add_workspace_placeholder(self):
        placeholder = QtWidgets.QLabel("Open a Python tool from the navigator to show it here.")
        placeholder.setAlignment(QtCore.Qt.AlignCenter)
        placeholder.setProperty("placeholder", True)
        self.tabs.addTab(placeholder, "Workspace")

    def _apply_widget_protection(self, protected):
        for widget in list(self._embedded_tools)+list(getattr(self,"_compact_windows",[])):
            setter = getattr(widget,"set_write_protected",None)
            if setter:
                setter(protected)

    def _add_tool_tab(self, widget, title):
        from ecmc_axis_expert_panel import AxisExpertPanel
        if hasattr(widget,"set_write_protected"):
            widget.set_write_protected(self.widget_protection.isChecked())
            for name in ("arm","write_enable"):
                control = getattr(widget,name,None)
                if control is not None and not (name=="arm" and isinstance(widget,AxisExpertPanel)):
                    control.hide()
        if self.tabs.count() == 1 and self.tabs.widget(0).property("placeholder"):
            old = self.tabs.widget(0)
            self.tabs.removeTab(0)
            old.deleteLater()
        widget.setParent(self.tabs)
        self._embedded_tools.append(widget)
        index = self.tabs.addTab(widget, title)
        self.tabs.setCurrentIndex(index)
        self.tabs.setTabToolTip(index,title)
        self.statusBar().showMessage(f"Opened tab: {title}", 5000)

    def _add_error_tab(self, title, message):
        pane = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(pane)
        label = QtWidgets.QLabel(str(message))
        label.setWordWrap(True)
        layout.addWidget(label)
        layout.addStretch(1)
        self._add_tool_tab(pane, title)

    def _close_tool_tab(self, index):
        widget = self.tabs.widget(index)
        if widget is None or widget.property("placeholder"):
            return
        if not widget.close():
            return
        self.tabs.removeTab(index)
        if widget in self._embedded_tools:
            self._embedded_tools.remove(widget)
        if isinstance(widget,DaqWindow):
            widget.deleteLater()
        if self.tabs.count() == 0 and not self._closing:
            self._add_workspace_placeholder()

    def _close_all_tool_tabs(self):
        for index in range(self.tabs.count() - 1, -1, -1):
            widget = self.tabs.widget(index)
            if widget is not None and not widget.property("placeholder"):
                self._close_tool_tab(index)

    def refresh(self):
        if self._closing or not self.refresh_btn.isEnabled():
            return
        prefix = self.prefix_edit.text().strip().rstrip(":")
        if not prefix:
            QtWidgets.QMessageBox.warning(self, "Missing IOC", "Enter an IOC prefix.")
            return
        self.refresh_btn.setEnabled(False)
        self.busy_progress.setVisible(True)
        self.statusBar().showMessage(f"Discovering {prefix}...")
        task = DiscoveryTask(prefix, self.timeout, self.host_pv_edit.text().strip())
        self._tasks.add(task)

        def done(snapshot, error):
            self._tasks.discard(task)
            if self._closing:
                return
            self.refresh_btn.setEnabled(True)
            self.busy_progress.setVisible(False)
            if error:
                self.statusBar().showMessage("Discovery failed")
                QtWidgets.QMessageBox.critical(self, "IOC discovery failed", error)
                return
            self._snapshot = snapshot
            if snapshot.get("ssh_host") and not self._ssh_host:
                self._ssh_host = snapshot["ssh_host"]
            self._populate(snapshot)
            for window in getattr(self, "_hardware_trends", ()):
                self._update_fast_sources(window)

        task.signals.finished.connect(done)
        self.thread_pool.start(task)

    def _tree_header_menu(self, pos):
        menu = QtWidgets.QMenu(self)
        for column, label in ((2, "Type / Panel"), (3, "PV / Motor")):
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(not self.tree.isColumnHidden(column))
            action.toggled.connect(lambda checked, c=column: self.tree.setColumnHidden(c, not checked))
        header = self.tree.header()
        if hasattr(menu, "exec"):
            menu.exec(header.mapToGlobal(pos))
        else:
            menu.exec_(header.mapToGlobal(pos))

    def _populate(self, snapshot):
        self._update_session_label()
        self._disconnect_health()
        self.tree.clear()
        self._add_ecmc_info(snapshot)
        specs = [
            ("Hardware", "hardware", "hardware"),
            ("Motion", "axes", "axis"),
            ("Axis Groups", "axis_groups", "axis_group"),
            ("State Machines", "state_machines", "state_machine"),
            ("Sequences", "sequences", "sequence"),
            ("PLCs", "plcs", "plc"),
            ("Plugins", "plugins", "plugin"),
            ("Data Storage", "data_storages", "data_storage"),
            ("CppLogic", "cpp_logic", "cpp_logic"),
            ("SafetyPlugin", "safety_plugins", "safety_plugin"),
        ]
        total = 0
        for title, key, kind in specs:
            objects = snapshot.get(key, [])
            if kind == "sequence" and not objects:
                continue
            parent = QtWidgets.QTreeWidgetItem([f"{title} ({len(objects)})", "", "", ""])
            font = parent.font(0)
            font.setBold(True)
            parent.setFont(0, font)
            group_kind = "motion_group" if kind == "axis" else f"{kind}_group"
            parent.setData(0, self.DATA_ROLE, {"kind": group_kind})
            self.tree.addTopLevelItem(parent)
            for obj in objects:
                if kind == "hardware":
                    columns = [obj["name"], obj["id"], obj["panel"], obj["pv_base"]]
                elif kind == "axis":
                    columns = [obj["name"], obj["id"], obj.get("axis_type", ""), obj.get("motor", "")]
                elif kind == "axis_group":
                    columns = [obj["name"], obj["id"], "Axis Group", obj.get("axes", "")]
                elif kind == "state_machine":
                    columns = [obj["name"], obj["id"], "State Machine", ""]
                elif kind == "sequence":
                    columns = [obj["name"], obj["id"], "Sequence", obj.get("pv_prefix", "")]
                elif kind == "cpp_logic":
                    columns = [obj["name"], obj["id"], "C++ Logic", f"{obj.get('rate_ms', '')} ms"]
                elif kind == "safety_plugin":
                    columns = [obj["name"], obj["id"], "Safety Plugin", f"{obj.get('group_count', '')} groups"]
                else:
                    columns = [obj["name"], obj["id"], kind.replace("_", " ").upper(), ""]
                item = QtWidgets.QTreeWidgetItem(columns)
                item.setData(0, self.DATA_ROLE, {"kind": kind, **obj})
                item.setToolTip(0, "\\n".join(str(v) for v in columns if v))
                parent.addChild(item)
                total += 1
            parent.setExpanded(True)
        self._configure_health()
        self._filter_tree()
        self.statusBar().showMessage(
            f"Discovered {total} objects on {snapshot.get('prefix', '')} (EtherCAT master {snapshot.get('master', '0')})"
        )

    def _add_ecmc_info(self, snapshot):
        groups = snapshot.get("ecmc", [])
        parent = QtWidgets.QTreeWidgetItem(["ecmc / IOC", "", "Main", snapshot.get("prefix", "")])
        font = parent.font(0)
        font.setBold(True)
        parent.setFont(0, font)
        parent.setData(0, self.DATA_ROLE, {"kind": "ecmc_group"})
        self.tree.addTopLevelItem(parent)
        # Keep the tree for navigation; actual configuration values belong
        # in the IOC dashboard, not in hidden Type/PV columns.
        thread=next((g for g in groups if g.get("name")=="Thread"),{})
        for name,caption,items in (("Overview","Overview / configuration",[]),
                                    ("Thread","RT thread diagnostics",thread.get("items",[]))):
            item=QtWidgets.QTreeWidgetItem([caption,"","",""])
            item.setData(0,self.DATA_ROLE,{"kind":"ecmc_info_group","name":name,"items":items})
            parent.addChild(item)
        event=QtWidgets.QTreeWidgetItem(["Event / alarm history","","",""])
        event.setData(0,self.DATA_ROLE,{"kind":"event_history"})
        parent.addChild(event)
        compare=QtWidgets.QTreeWidgetItem(["Compare snapshots","","",""])
        compare.setData(0,self.DATA_ROLE,{"kind":"snapshot_compare"})
        parent.addChild(compare)
        parent.setExpanded(True)

    def _add_thread_info(self, parent, items):
        items_by_suffix = {}
        for info in items:
            pv = info.get("pv", "")
            suffix = pv.rsplit(":", 1)[-1]
            items_by_suffix[suffix] = info

        for name in ("Period", "Send", "Execute", "Latency"):
            group_item = QtWidgets.QTreeWidgetItem([name, "", "", ""])
            group_item.setData(0, self.DATA_ROLE, {"kind": "ecmc_thread_group", "name": name})
            parent.addChild(group_item)
            for suffix in self.THREAD_TIMING_GROUPS[name]:
                info = items_by_suffix.get(suffix) or {
                    "label": self._thread_label_from_suffix(suffix),
                    "pv": f"{self._prefix()}:{suffix}",
                    "value": "",
                }
                label = info.get("label", "")
                value = info.get("value", "")
                pv = info.get("pv", "")
                item = QtWidgets.QTreeWidgetItem([label, "", value, pv])
                item.setData(0, self.DATA_ROLE, {"kind": "ecmc_info", **info})
                group_item.addChild(item)

    def _disconnect_health(self):
        for pv in self._health_pvs.values():
            try:
                pv.disconnect()
            except Exception:
                pass
        self._health_pvs.clear()
        self._health_values.clear()
        self._health_generation+=1

    def _health_items(self):
        for i in range(self.tree.topLevelItemCount()):
            parent=self.tree.topLevelItem(i)
            for j in range(parent.childCount()):
                item=parent.child(j)
                data=item.data(0,self.DATA_ROLE) or {}
                kind=data.get('kind')
                names=health_pvs(self._snapshot.get('prefix',''),data)
                if names:
                    yield item,kind,names

    def _visible_health_scope(self,items):
        if not self.health_check.isChecked() or not self.isVisible() or not self.tree.isVisible():
            return set()
        # Problems mode must also inspect hidden rows or new faults would never appear.
        if self.errors_only.isChecked():
            return {name for _,_,names in items for name in names}
        viewport=self.tree.viewport().rect()
        return {name for item,_,names in items
                if not item.isHidden() and item.parent().isExpanded()
                and viewport.intersects(self.tree.visualItemRect(item))
                for name in names}

    def _sync_health_scope(self,wanted):
        if self._demo:
            return
        from ecmc_pv_subscriptions import shared_subscriptions
        for name in set(self._health_pvs)-wanted:
            try: self._health_pvs.pop(name).close()
            except Exception: pass
        for name in wanted-set(self._health_pvs):
            try: self._health_pvs[name]=shared_subscriptions.acquire(name)
            except Exception: pass

    def _configure_health(self, *_):
        self._disconnect_health()
        self._update_health()

    def _health_value(self,name):
        pv=self._health_pvs.get(name)
        if pv is None:
            return None
        try:
            cached=pv.snapshot()
            value=cached['value']
            return float(value) if cached['connected'] and value is not None and cached['severity']!=3 else None
        except Exception:
            return None

    def _update_health(self):
        enabled=self.health_check.isChecked()
        items=list(self._health_items())
        wanted=self._visible_health_scope(items)
        self._sync_health_scope(wanted)
        from ecmc_event_history import EventHistory
        if not hasattr(self,'_event_history'): self._event_history=EventHistory()
        self._health_values={}
        for item,kind,names in items:
            if not enabled:
                status=''
            elif not all(name in wanted for name in names):
                status='Paused'
            elif self._demo:
                status={'hardware':'OP','axis':'Enabled','plc':'Enabled','state_machine':'Enabled','cpp_logic':'Connected','data_storage':'Ready'}.get(kind,'Unknown')
            else:
                a,b=(self._health_value(p) for p in names)
                status=health_status(kind,a,b)
            if item.text(4) != status:
                item.setText(4,status)
            if item.toolTip(4) != status:
                item.setToolTip(4, status)
            # Correlation is presented separately from the observed status.
            # Never infer physical topology from numerical slave order.

            problem=is_problem(status)
            brush = QtGui.QBrush(QtGui.QColor('#b91c1c' if problem else '#16803b' if status in ('OP','Enabled','Connected','Ready') else '#64748b'))
            if item.foreground(4) != brush:
                item.setForeground(4,brush)
            self._health_values['|'.join(names)]={'status':status,'pvs':names}
        hardware_faults=[]
        axis_faults=[]
        for item,kind,names in items:
            status=item.text(4)
            if kind=='hardware' and status in ('Offline','Not OP'):
                hardware_faults.append((item,names[0],status))
            elif kind=='axis' and status.startswith('Error'):
                axis_faults.append(item)
        if enabled and hardware_faults:
            summary=', '.join(f'{name}: {status}' for _,name,status in hardware_faults[:5])
            if len(hardware_faults)>5:
                summary+=f' (+{len(hardware_faults)-5} more)'
            for item in axis_faults:
                item.setToolTip(4,item.text(4)+'\nConcurrent EtherCAT faults: '+summary+
                    '\nPossible common cause; axis hardware mapping and event order must be checked.')
            for item,_,status in hardware_faults:
                item.setToolTip(4,status+f'\n{len(hardware_faults)} hardware faults and {len(axis_faults)} axis errors currently observed.')
        for i in range(self.tree.topLevelItemCount()):
            parent=self.tree.topLevelItem(i)
            statuses=[parent.child(j).text(4) for j in range(parent.childCount())]
            count=sum(is_problem(v) for v in statuses)
            parent.setText(4,f'{count} observed' if count else '')
            parent.setToolTip(4,'Count includes monitored rows only; paused rows are not evaluated.')
        prefix=self._snapshot.get("prefix","")
        if enabled and prefix:
            self._event_history.observe(prefix,{key:row["status"] if row["status"] not in ("Paused","Unknown") else None for key,row in self._health_values.items()})
        else:
            self._event_history.reset_scope(prefix)
        self._filter_tree()

    def _export_health(self):
        from ecmc_incident import build_incident, save_incident
        if not self._snapshot.get('prefix') or self._snapshot['prefix'] != self._prefix() or not self.refresh_btn.isEnabled():
            QtWidgets.QMessageBox.warning(self,'Capture incident','Discover the selected IOC first.')
            return
        try:
            now=time.monotonic()
            trends={}
            for window in getattr(self,'_hardware_trends',[]):
                if not window._closed:
                    for name, samples in window.trend.samples.items():
                        trends.setdefault(name, list(samples)[-2000:])
            bundle=build_incident(self._snapshot,self._health_values,
                {name: lease.snapshot() for name,lease in self._health_pvs.items()},
                getattr(getattr(self,'_event_history',None),'events',()),
                trends, demo=self._demo, now=now)
            path,_=QtWidgets.QFileDialog.getSaveFileName(self,'Save incident','ioc_incident.json','JSON (*.json)')
            if not path:
                return
            save_incident(path,bundle)
            self.statusBar().showMessage('Incident saved: '+path,5000)
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self,'Capture failed',str(ex))

    def _open_incident(self):
        from ecmc_incident import load_incident
        from ecmc_incident_panel import IncidentPanel
        path,_=QtWidgets.QFileDialog.getOpenFileName(self,'Open incident','','JSON (*.json)')
        if not path:
            return
        try:
            bundle=load_incident(path)
            self._add_tool_tab(IncidentPanel(bundle),'Incident: '+bundle['discovery'].get('prefix','Unknown'))
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self,'Open incident failed',str(ex))

    def closeEvent(self,event):
        self._closing = True
        self._close_all_tool_tabs()
        for widget in list(self._embedded_tools):
            if widget.close():
                self._embedded_tools.remove(widget)
        if self._embedded_tools:
            self._closing = False
            event.ignore()
            return
        for window in list(getattr(self,"_compact_windows",[]))+list(getattr(self,"_hardware_trends",[])):
            if not window.close():
                self._closing = False
                event.ignore()
                return
        if self._ui_settings is not None:
            self._ui_settings.save_geometry(self)
            self._ui_settings.save_layout('workspace', self.workspace)
            self._ui_settings.save_layout('tree_header', self.tree.header())
            self._ui_settings.set_boolean('embed_tools', self.embed_tools_check.isChecked())
            self._ui_settings.sync()
        self._health_timer.stop()
        self._disconnect_health()
        super().closeEvent(event)

    def _filter_tree(self, _text=None):
        needle = self.filter_edit.text().strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            parent = self.tree.topLevelItem(i)
            visible = self._filter_item(parent, needle)
            parent.setHidden(not visible)

    def _filter_item(self, item, needle):
        own_match = not needle or needle in " ".join(item.text(c).lower() for c in range(5))
        if self.errors_only.isChecked():
            state=item.text(4)
            own_match=own_match and is_problem(state)
        child_match = False
        for i in range(item.childCount()):
            child = item.child(i)
            visible = self._filter_item(child, needle)
            child.setHidden(not visible)
            child_match = child_match or visible
        if (needle or self.errors_only.isChecked()) and child_match:
            item.setExpanded(True)
        return own_match or child_match

    def _toggle_tree_collapsed(self):
        if self.collapse_tree_btn.text() == "Collapse":
            self.tree.collapseAll()
            self.collapse_tree_btn.setText("Expand")
        else:
            self.tree.expandAll()
            self.collapse_tree_btn.setText("Collapse")

    def _is_status_item(self, item):
        parent = item.parent() if item else None
        data = parent.data(0, self.DATA_ROLE) if parent else {}
        return data.get("kind") == "ecmc_info_group" and data.get("name") == "Status"

    def _update_status_values(self, status_item):
        if not status_item or self._closing or getattr(self, "_status_read_task", None) is not None:
            return
        snapshot = self._snapshot
        prefix = self._prefix()
        pvs = tuple((status_item.child(row).data(0, self.DATA_ROLE) or {}).get("pv", "")
                    for row in range(status_item.childCount()))
        task = StatusReadTask(tuple(pv for pv in pvs if pv), max(self.timeout, 1.0))
        self._status_read_task = task
        self._tasks.add(task)
        self.statusBar().showMessage("Reading status values...")

        def done(values, error):
            self._tasks.discard(task)
            self._status_read_task = None
            if self._closing or self._snapshot is not snapshot or self._prefix() != prefix:
                return
            if error:
                QtWidgets.QMessageBox.warning(self, "Status update failed", error)
                return
            updated = 0
            for row in range(status_item.childCount()):
                child = status_item.child(row)
                data = child.data(0, self.DATA_ROLE) or {}
                pv = data.get("pv", "")
                if pv in values:
                    data["value"] = values[pv]
                    child.setData(0, self.DATA_ROLE, data)
                    child.setText(2, values[pv])
                    updated += 1
            self.statusBar().showMessage(f"Updated {updated} status values", 5000)

        task.signals.finished.connect(done)
        self.thread_pool.start(task)

    def _reset_status_errors(self, status_item):
        if self._demo:
            self.statusBar().showMessage("DEMO: no reset write",5000)
            return
        if self._snapshot.get("prefix")!=self._prefix():
            self.statusBar().showMessage("Refresh IOC before resetting errors",5000)
            return
        reset_pv = _join_prefix_pv(self._prefix(), "MCU-ErrRst")
        answer = QtWidgets.QMessageBox.question(
            self,
            "Reset Error PV",
            f"Write 1 to {reset_pv}?",
        )
        if answer != QtWidgets.QMessageBox.Yes:
            return
        try:
            client = EpicsClient(timeout=max(self.timeout, 1.0))
            client.put(reset_pv, 1, wait=True)
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self, "Reset failed", f"Could not write 1 to {reset_pv}.\n\n{ex}")
            return
        self.statusBar().showMessage(f"Wrote 1 to {reset_pv}", 5000)
        self._update_status_values(status_item)

    def _context_menu(self, pos):
        item = self.tree.itemAt(pos)
        data = item.data(0, self.DATA_ROLE) if item else None
        if not data:
            return
        menu = QtWidgets.QMenu(self)
        kind = data.get("kind")
        if kind == "axis":
            selected = [i.data(0,self.DATA_ROLE) or {} for i in self.tree.selectedItems()]
            selected = [a for a in selected if a.get("kind")=="axis"] if item.isSelected() else [data]
            self._menu_action(menu,"Compact axes overview",lambda:self._open_compact_overview(selected,True))
            self._menu_action(menu,"Compact axes overview in separate window",lambda:self._open_compact_overview(selected,True,separate=True))
            self._menu_action(menu,"Troubleshoot selected axes…",lambda:self._open_axis_troubleshooting(selected))
            self._menu_action(menu,"Native Axis Expert (ECMC)",lambda:self._open_native_axis_expert(data))
            self._menu_action(menu,"Native Axis Expert (Motor Record)",lambda:self._open_native_axis_expert(data,"motor"))
            menu.addSeparator()
            self._menu_action(menu,"Motion App",lambda:self._open_motion(data))
            self._menu_action(menu,"Axis Configuration",lambda:self._open_axis_config(data))
            self._menu_action(menu,"Controller",lambda:self._open_controller(data))
            if normalize_axis_type(data.get("axis_type")) == "REAL":
                self._menu_action(menu,"Tuning",lambda:self._open_axis_trend(data,expanded=True))
            self._menu_action(menu,"ISO230",lambda:self._open_iso230(data))
            self._menu_action(menu,"DAQ / FFT",lambda:self._open_daq(axis_diagnostic_pvs(data.get("motor"),"controller"),title=f"DAQ Axis {data.get('id','')}"))
            self._menu_action(menu,"Axis Hardware Overview",lambda:self._open_axis_hardware(data))
            classic=menu.addMenu("caQtDM")
            self._menu_action(classic,"Axis panel",lambda:self._open_axis_panel(data,"ecmcAxis.ui"))
            self._menu_action(classic,"Axis expert",lambda:self._open_axis_panel(data,"ecmcAxisExpert.ui"))
            self._menu_action(classic,"Motor record",lambda:self._open_motor_record_panel(data))
        elif kind == "hardware":
            selected = [i.data(0,self.DATA_ROLE) or {} for i in self.tree.selectedItems()] if item.isSelected() else [data]
            self._menu_action(menu,"Compact hardware overview",lambda:self._open_compact_overview([a for a in selected if a.get("kind")=="hardware"],False))
            self._menu_action(menu,"Compact hardware overview in separate window",lambda:self._open_compact_overview([a for a in selected if a.get("kind")=="hardware"],False,separate=True))
            self._menu_action(menu, "Open EtherCAT Tool", lambda: self._open_ethercat_tool(data))
            self._menu_action(menu, "Open Remote SDO Browser", lambda: self._open_sdo(data))
            menu.addSeparator()
            self._menu_action(menu, "Open Hardware Panel", lambda: self._open_hardware_panel(data))
        elif kind == "sequence":
            self._menu_action(menu, "Open sequence editor", lambda: self._open_sequence_editor(data))
        elif kind == "sequence_group":
            self._menu_action(menu, "Offline sequence editor", self._open_sequence_editor)
        elif kind == "snapshot_compare":
            self._menu_action(menu,"Compare snapshots",self._open_snapshot_compare)
        elif kind == "event_history":
            self._menu_action(menu,"Open event history",self._open_event_history)
        elif kind == "ecmc_group":
            self._menu_action(menu,"Event / alarm history",self._open_event_history)
            self._menu_action(menu, "Native IOC Overview", self._open_ioc_dashboard)
            self._menu_action(menu, "Open Command Parser", self._open_command_parser)
            self._menu_action(menu, "Open DAQ / FFT App", self._open_daq)
            self._menu_action(menu, "Open RT Log App", self._open_rtlog)
            menu.addSeparator()
            self._menu_action(menu.addMenu("caQtDM"), "Main panel", self._open_main_panel)
        elif kind == "ecmc_info_group" and data.get("name") == "Overview":
            self._menu_action(menu,"Open IOC overview",self._open_ioc_dashboard)
            self._menu_action(menu,"Reset IOC error",lambda:self._reset_status_errors(None))
        elif kind == "ecmc_info_group" and data.get("name") == "Thread":
            self._menu_action(menu, "Native Thread Diagnostics", lambda: self._open_native_diagnostic("thread"))
            self._menu_action(menu, "Print All Thread PVs", lambda: self._print_thread_pvs(data.get("items", [])))
            menu.addSeparator()
            self._menu_action(menu, "Graph All Thread Timing", self._open_thread_timing_graph)
        elif kind == "ecmc_info_group" and data.get("name") == "Status":
            self._menu_action(
                menu,
                "Update Status Values",
                lambda _checked=False, tree_item=item: self._update_status_values(tree_item),
            )
            self._menu_action(
                menu,
                "Reset Error PV",
                lambda _checked=False, tree_item=item: self._reset_status_errors(tree_item),
            )
        elif kind == "ecmc_thread_group":
            group_name = data.get("name", "")
            self._menu_action(
                menu,
                f"Graph {group_name} Timing",
                lambda _checked=False, name=group_name: self._open_thread_group_graph(name),
            )
            menu.addSeparator()
            self._menu_action(menu, "Graph All Thread Timing", self._open_thread_timing_graph)
        elif kind == "ecmc_info" and self._is_thread_timing_pv(data.get("pv", "")):
            self._menu_action(
                menu,
                "Graph This PV",
                lambda: self._open_thread_trend([data["pv"]], title=data.get("label", "Thread PV")),
            )
            menu.addSeparator()
            self._menu_action(menu, "Graph All Thread Timing", self._open_thread_timing_graph)
        elif kind == "ecmc_info" and self._is_status_item(item):
            self._menu_action(
                menu,
                "Update Status Values",
                lambda _checked=False, tree_item=item.parent(): self._update_status_values(tree_item),
            )
            self._menu_action(
                menu,
                "Reset Error PV",
                lambda _checked=False, tree_item=item.parent(): self._reset_status_errors(tree_item),
            )
        elif kind == "plc":
            self._menu_action(menu, "Native PLC Diagnostics", lambda: self._open_native_diagnostic("plc",data))
            self._menu_action(menu.addMenu("caQtDM"), "PLC panel", lambda: self._open_object_panel("ecmcPLCxx.ui", data))
        elif kind == "axis_group":
            self._menu_action(menu,"Compact axes overview",lambda:self._open_compact_group(data))
            self._menu_action(menu,"Compact axes overview in separate window",lambda:self._open_compact_group(data,separate=True))
            self._menu_action(menu, "Open Axis Group Overview", lambda: self._open_axes_for_group(data))
            menu.addSeparator()
            self._menu_action(menu.addMenu("caQtDM"), "Axis group panel", lambda: self._open_axis_group_panel(data))
        elif kind == "motion_group":
            self._menu_action(menu,"Compact axes overview",lambda:self._open_compact_overview(self._snapshot.get("axes",[]),True))
            self._menu_action(menu,"Compact axes overview in separate window",lambda:self._open_compact_overview(self._snapshot.get("axes",[]),True,separate=True))
            self._menu_action(menu, "Troubleshoot axes…", self._open_axis_troubleshooting)
            self._menu_action(menu, "Native motion overview", lambda:self._open_native_group("axes"))
            self._menu_action(menu.addMenu("caQtDM"), "Motion axes overview", self._open_motion_overview)
        elif kind == "axis_group_group":
            self._menu_action(menu, "Native axis groups overview", lambda:self._open_native_group("axis_groups"))
            self._menu_action(menu.addMenu("caQtDM"), "Axis groups overview", self._open_axis_groups_overview)
        elif kind == "state_machine":
            self._menu_action(menu, "Native State Machine Diagnostics", lambda: self._open_native_diagnostic("state_machine",data))
            self._menu_action(menu, "Open State Machine Axis Overview", lambda: self._open_axes_for_state_machine(data))
            menu.addSeparator()
            self._menu_action(menu.addMenu("caQtDM"), "State machine panel", lambda: self._open_state_machine_panel(data))
        elif kind == "state_machine_group":
            self._menu_action(menu, "Native state machines overview", lambda:self._open_native_group("state_machines"))
            self._menu_action(menu.addMenu("caQtDM"), "State machines overview", self._open_state_machines_overview)
        elif kind in ("plc_group","plugin_group","data_storage_group","cpp_logic_group"):
            key={"plc_group":"plcs","plugin_group":"plugins","data_storage_group":"data_storages","cpp_logic_group":"cpp_logic"}[kind]
            self._menu_action(menu,"Native overview",lambda:self._open_native_group(key))
        elif kind == "plugin":
            self._menu_action(menu, "Native Plugin Diagnostics", lambda: self._open_native_diagnostic("plugin",data))
            self._menu_action(menu.addMenu("caQtDM"), "Plugin panel", lambda: self._open_object_panel("ecmcPLGxx.ui", data))
        elif kind == "data_storage":
            self._menu_action(menu, "Native Data Storage Diagnostics", lambda: self._open_native_diagnostic("data_storage",data))
            self._menu_action(menu.addMenu("caQtDM"), "Data storage panel", lambda: self._open_object_panel("ecmcDSxx.ui", data))
        elif kind == "cpp_logic":
            self._menu_action(menu, "Open CppLogic Overview", self._open_cpp_logic_overview)
            menu.addSeparator()
            self._menu_action(menu, "Native CppLogic Diagnostics", lambda: self._open_cpp_logic(data))
            self._menu_action(menu.addMenu("caQtDM"), "CppLogic panel", lambda:self._caqtdm("ecmcCppLogic.ui",f"IOC={self._prefix()},CPP_ID={int(data['id'])}"))
        elif kind == "safety_plugin":
            self._menu_action(menu,"Native safety plugin diagnostics",lambda:self._open_native_diagnostic("safety_plugin",data))
            self._menu_action(menu.addMenu("caQtDM"), "Safety plugin panel", self._open_safety_plugin)
        elif kind == "hardware_group":
            self._menu_action(menu,"Compact hardware overview",lambda:self._open_compact_overview(self._snapshot.get("hardware",[]),False))
            self._menu_action(menu,"Compact hardware overview in separate window",lambda:self._open_compact_overview(self._snapshot.get("hardware",[]),False,separate=True))
            self._menu_action(menu, "Open EtherCAT Master Diagnostics", self._open_master_diagnostics)
            self._menu_action(menu, "Open Hardware Overview", self._open_hardware_overview)
            self._menu_action(menu,"Domain working counters",self._open_domain_monitor)
            self._menu_action(menu,"Slave order view",self._open_slave_order)
        pv=data.get("pv") or object_prefix(self._snapshot.get("prefix",""),data)
        if not pv and (kind=="ecmc_group" or kind.endswith("_group")): pv=self._snapshot.get("prefix")
        if pv:
            menu.addSeparator()
            self._menu_action(menu,"Copy PV / prefix",lambda:QtWidgets.QApplication.clipboard().setText(str(pv)))
        if not menu.isEmpty():
            menu.exec_(self.tree.viewport().mapToGlobal(pos)) if hasattr(menu, "exec_") else menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _menu_action(self, menu, title, callback):
        action = menu.addAction(title)
        action.triggered.connect(callback)
        capabilities = self._snapshot.get("capabilities", {})
        if "rt log" in title.lower() or "rt logger" in title.lower():
            if capabilities.get("rt_log") is False:
                action.setEnabled(False)
                action.setToolTip("RT Logger interface not detected on this IOC")

    def _default_action(self, item, _column):
        data = item.data(0, self.DATA_ROLE) or {}
        kind = data.get("kind")
        if kind == "axis":
            self._open_native_axis_expert(data)
        elif kind == "ecmc_group":
            self._open_ioc_dashboard()
        elif kind == "event_history":
            self._open_event_history()
        elif kind == "snapshot_compare":
            self._open_snapshot_compare()
        elif kind == "hardware":
            self._open_hardware_panel(data)
        elif kind == "hardware_group":
            self._open_master_diagnostics()
        elif kind == "plc":
            self._open_native_diagnostic("plc",data)
        elif kind == "ecmc_info_group":
            if data.get("name")=="Thread": self._open_native_diagnostic("thread")
            else: self._open_ioc_dashboard()
        elif kind == "axis_group":
            self._open_axes_for_group(data)
        elif kind == "motion_group":
            self._open_native_group("axes")
        elif kind == "axis_group_group":
            self._open_native_group("axis_groups")
        elif kind == "sequence":
            self._open_sequence_editor(data)
        elif kind == "sequence_group":
            item.setExpanded(not item.isExpanded())
        elif kind == "state_machine":
            self._open_native_diagnostic("state_machine",data)
        elif kind == "state_machine_group":
            self._open_native_group("state_machines")
        elif kind in ("plc_group","plugin_group","data_storage_group","cpp_logic_group"):
            self._open_native_group({"plc_group":"plcs","plugin_group":"plugins","data_storage_group":"data_storages","cpp_logic_group":"cpp_logic"}[kind])
        elif kind == "plugin":
            self._open_native_diagnostic("plugin",data)
        elif kind == "data_storage":
            self._open_native_diagnostic("data_storage",data)
        elif kind == "cpp_logic":
            self._open_cpp_logic(data)
        elif kind == "safety_plugin":
            self._open_native_diagnostic("safety_plugin",data)

    def _global_motion(self,kill):
        from ecmc_axis_write import AxisWriteTask
        prefix = self._snapshot.get("prefix","")
        if not prefix or prefix != self._prefix():
            QtWidgets.QMessageBox.warning(self,"IOC not selected","Refresh the selected IOC before sending global motion commands.")
            return
        # Cancel locally queued native commands for this discovered IOC.
        bases = {a.get("motor") for a in self._snapshot.get("axes",[])}
        for panel in [self.tabs.widget(index) for index in range(self.tabs.count())]+list(getattr(self,"_compact_windows",[])):
            if (getattr(panel,"base",None) in bases or any(a.get("motor") in bases for a,_,_,_ in getattr(panel,"cards",[]))) and hasattr(panel,"cancel_pending_motion"):
                panel.cancel_pending_motion()
        suffix = "MCU-DisableAll" if kill else "MCU-StopAll"
        if self._demo:
            self.statusBar().showMessage(f"DEMO: {prefix}:{suffix}; no CA write",5000)
            return
        # These mbbo records use enum index 1 (RVAL 4 / 2).
        task = AxisWriteTask(prefix+":"+suffix,(1,),timeout=self.timeout)
        self._tasks.add(task)
        def done(error):
            self._tasks.discard(task)
            if error:
                QtWidgets.QMessageBox.warning(self,"Global command not confirmed",error)
            else:
                self.statusBar().showMessage(f"{prefix}:{suffix} write confirmed; check axis status",5000)
        task.signals.finished.connect(done)
        self._global_motion_pool.start(task)

    def _prefix(self):
        return self.prefix_edit.text().strip().rstrip(":")

    def _spawn(self, command, cwd=None):
        try:
            subprocess.Popen(command, cwd=str(cwd or self.app_dir), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.statusBar().showMessage("Started: " + " ".join(str(part) for part in command), 5000)
        except Exception as ex:
            QtWidgets.QMessageBox.critical(self, "Launch failed", str(ex))

    def _open_script(self, script_name, object_id, prefix=None):
        self._spawn(script_command(script_name, prefix or self._prefix(), object_id, app_dir=self.app_dir), self.app_dir)

    def _open_script_no_object(self, script_name):
        self._spawn(script_command(script_name, self._prefix(), app_dir=self.app_dir), self.app_dir)

    def _caqtdm(self, panel, macro, panel_dir=None):
        try:
            launch_caqtdm(panel, macro, panel_dir or self.caqtdm_override)
            self.statusBar().showMessage("Started caQtDM: " + str(panel), 5000)
        except Exception as ex:
            QtWidgets.QMessageBox.critical(self, "Launch failed", str(ex))

    def _open_event_history(self):
        from ecmc_event_history import EventHistory
        from ecmc_event_panel import EventPanel
        if not hasattr(self,"_event_history"): self._event_history=EventHistory()
        for i in range(self.tabs.count()):
            if isinstance(self.tabs.widget(i),EventPanel):
                self.tabs.setCurrentIndex(i)
                return
        self._add_tool_tab(EventPanel(self._event_history),"Event history")

    def _open_ioc_dashboard(self):
        from ecmc_ioc_dashboard import IocDashboard
        prefix=self._snapshot.get("prefix")
        if not prefix: return
        for i in range(self.tabs.count()):
            if getattr(self.tabs.widget(i),"_dashboard_key",None)==prefix:
                self.tabs.setCurrentIndex(i)
                return
        pane=IocDashboard(self._snapshot,lambda key:self._open_native_group(key) if self._snapshot.get("prefix")==prefix and self._prefix()==prefix else self.statusBar().showMessage("Select dashboard IOC before opening objects",5000),
                          lambda kill:self._global_motion(kill) if self._snapshot.get("prefix")==prefix and self._prefix()==prefix else self.statusBar().showMessage("Select dashboard IOC before issuing commands",5000),
                          demo=self._demo)
        pane._dashboard_key=prefix
        self._add_tool_tab(pane,"IOC Overview")

    def _open_native_group(self,key):
        from ecmc_ioc_dashboard import ObjectOverview
        prefix=self._snapshot.get("prefix")
        if not prefix: return
        callbacks={"axes":self._open_native_axis_expert,"hardware":self._open_hardware_panel,
                   "axis_groups":self._open_axes_for_group,"plcs":lambda d:self._open_native_diagnostic("plc",d),
                   "state_machines":lambda d:self._open_native_diagnostic("state_machine",d),
                   "plugins":lambda d:self._open_native_diagnostic("plugin",d),
                   "data_storages":lambda d:self._open_native_diagnostic("data_storage",d),
                   "cpp_logic":self._open_cpp_logic}
        if key not in callbacks: return
        def open_object(obj):
            if self._snapshot.get("prefix")==prefix and self._prefix()==prefix:
                callbacks[key](obj)
            else: self.statusBar().showMessage("Select original IOC before opening objects",5000)
        def health(obj):
            if self._snapshot.get("prefix")!=prefix: return ""
            for i in range(self.tree.topLevelItemCount()):
                parent=self.tree.topLevelItem(i)
                for j in range(parent.childCount()):
                    item=parent.child(j)
                    data=item.data(0,self.DATA_ROLE) or {}
                    if data.get("id")==obj.get("id") and data.get("name")==obj.get("name"):
                        return item.text(4)
            return ""
        pane=ObjectOverview(key.replace("_"," ").title(),self._snapshot.get(key,[]),open_object,health)
        self._add_tool_tab(pane,key.replace("_"," ").title())

    def _open_main_panel(self):
        self._caqtdm("ecmcMain.ui", f"IOC={self._prefix()}")

    def _open_hardware_overview(self):
        prefix = self._snapshot.get("prefix") or self._prefix()
        master = int(self._snapshot.get("master", "0"))
        hardware = [
            {"master": master, "id": int(slave["id"]), "panels": [slave["panel"], slave["name"]]}
            for slave in self._snapshot.get("hardware", [])
        ]
        if not hardware:
            self.statusBar().showMessage(f"No EtherCAT slaves found for {prefix}.", 5000)
            return
        rows = int(self._snapshot.get("ec_rows", "1"))
        self._open_native_hardware(hardware, "EtherCAT Overview")

    def _open_command_parser(self, separate=False):
        if self.embed_tools_check.isChecked() and not separate:
            prefix = self._prefix()
            window = StreamWindow(
                catalog_path=str(self.app_dir / "ecmc_commands.json"),
                blocklist_path=str(self.app_dir / "ecmc_commands_blocklist_all.json"),
                default_cmd_pv=_join_prefix_pv(prefix, "MCU-Cmd.AOUT"),
                default_qry_pv=_join_prefix_pv(prefix, "MCU-Cmd.AINP"),
                timeout=max(self.timeout, 2.0),
                error_db_path=str(self.app_dir / "ecmc_error_codes.json"),
            )
            self._add_tool_tab(window, f"Command {prefix}")
            return
        self._open_script_no_object("start.sh")

    def _navigate_axis_tool(self, kind, prefix, axis_id):
        """Handle an embedded application's Open App menu in this workspace."""
        if self._closing:
            return True
        prefix = str(prefix or "").strip().rstrip(":")
        axis_id = str(axis_id or "").strip()
        if not prefix or not axis_id.isdecimal():
            self.statusBar().showMessage("Select a valid IOC and numeric axis ID first", 5000)
            return True
        if self._demo and kind != "axis":
            self.statusBar().showMessage("This tool has no offline demo backend", 5000)
            return True
        if not self.embed_tools_check.isChecked():
            return False
        actions = {"axis": self._open_axis_config, "controller": self._open_controller,
                   "motion": self._open_motion, "iso230": self._open_iso230}
        if kind not in actions:
            return False
        actions[kind]({"id": axis_id}, prefix=prefix)
        return True

    def _reuse_axis_tool(self, kind, prefix, axis_id):
        # Use the current editable target, not the original launch identity.
        for index in range(self.tabs.count()):
            widget = self.tabs.widget(index)
            if getattr(widget, "_axis_tool_kind", None) != kind or getattr(widget, "_closed", False):
                continue
            try:
                if kind in ("motion", "iso230"):
                    current_prefix = widget.prefix_edit.text().strip()
                    current_axis = widget._axis_id_text()
                else:
                    cmd = widget.cmd_pv.text().strip()
                    qry = widget.qry_pv.text().strip()
                    if cmd != _join_prefix_pv(prefix, "MCU-Cmd.AOUT") or qry != _join_prefix_pv(prefix, "MCU-Cmd.AINP"):
                        continue
                    current_prefix = prefix
                    current_axis = widget._axis_id() if kind == "axis" else widget.axis_all_edit.text().strip()
                if current_prefix.rstrip(":") == prefix.rstrip(":") and str(current_axis).strip() == str(axis_id).strip():
                    self.tabs.setCurrentIndex(index)
                    return True
            except (AttributeError, RuntimeError):
                continue
        return False

    def _open_motion(self, data, separate=False, prefix=None):
        prefix = prefix or self._prefix()
        if self.embed_tools_check.isChecked() and not separate:
            axis_id = str(data.get("id", ""))
            if self._reuse_axis_tool("motion", prefix, axis_id):
                return
            try:
                window = MotionWindow(prefix, axis_id, max(self.timeout, 2.0), axis_id_was_provided=True)
            except Exception as ex:
                self._add_error_tab(f"Motion {axis_id}", f"Could not open Motion App inside the navigator.\n\n{ex}")
                return
            window._axis_tool_kind = "motion"
            window._embedded_axis_launcher = self._navigate_axis_tool
            window._embedded_daq_launcher = self._navigate_daq
            window._embedded_rtlog_launcher = self._navigate_rtlog
            self._add_tool_tab(window, f"Motion {axis_id}")
            return
        self._open_script("start_mtn.sh", data["id"], prefix=prefix)

    def _open_axis_config(self, data, separate=False, prefix=None):
        prefix = prefix or self._snapshot.get("prefix") or self._prefix()
        if self.embed_tools_check.isChecked() and not separate:
            axis_id = str(data.get("id", ""))
            if self._reuse_axis_tool("axis", prefix, axis_id):
                return
            try:
                window = AxisYamlConfigWindow(
                    catalog_path=str(self.app_dir / "ecmc_commands.json"),
                    yaml_path=str(self.app_dir / "axis_template.yaml"),
                    mapping_path="",
                    default_cmd_pv=_join_prefix_pv(prefix, "MCU-Cmd.AOUT"),
                    default_qry_pv=_join_prefix_pv(prefix, "MCU-Cmd.AINP"),
                    timeout=max(self.timeout, 2.0),
                    axis_id=axis_id,
                    title_prefix=prefix,
                    error_db_path=str(self.app_dir / "ecmc_error_codes.json"),
                    axis_id_was_provided=True,
                    demo=self._demo,
                    auto_read_on_startup=not self._demo,
                )
            except Exception as ex:
                self._add_error_tab(
                    f"Axis {axis_id}",
                    f"Could not open Axis Config App inside the navigator.\n\n{ex}",
                )
                return
            window._axis_tool_kind = "axis"
            window._embedded_axis_launcher = self._navigate_axis_tool
            window._embedded_daq_launcher = self._navigate_daq
            window._embedded_rtlog_launcher = self._navigate_rtlog
            window._axis_config_key = (prefix, axis_id, self._demo)
            self._add_tool_tab(window, f"Axis {axis_id} Config")
            return
        self._open_script("start_axis.sh", data["id"], prefix=prefix)

    def _open_controller(self, data, separate=False, prefix=None):
        prefix = prefix or self._snapshot.get("prefix") or self._prefix()
        if self.embed_tools_check.isChecked() and not separate:
            axis_id = str(data.get("id", ""))
            if self._reuse_axis_tool("controller", prefix, axis_id):
                return
            try:
                window = CntrlWindow(
                    catalog_path=str(self.app_dir / "ecmc_commands_cntrl.json"),
                    default_cmd_pv=_join_prefix_pv(prefix, "MCU-Cmd.AOUT"),
                    default_qry_pv=_join_prefix_pv(prefix, "MCU-Cmd.AINP"),
                    timeout=max(self.timeout, 2.0),
                    default_axis_id=axis_id,
                    title_prefix=prefix,
                    error_db_path=str(self.app_dir / "ecmc_error_codes.json"),
                    axis_id_was_provided=True,
                )
            except Exception as ex:
                self._add_error_tab(
                    f"Controller {axis_id}",
                    f"Could not open Controller App inside the navigator.\n\n{ex}",
                )
                return
            window._axis_tool_kind = "controller"
            window._embedded_axis_launcher = self._navigate_axis_tool
            window._embedded_daq_launcher = self._navigate_daq
            window._embedded_rtlog_launcher = self._navigate_rtlog
            self._add_tool_tab(window, f"Controller {axis_id}")
            return
        self._open_script("start_cntrl.sh", data["id"], prefix=prefix)

    def _open_iso230(self, data, separate=False, prefix=None):
        prefix = prefix or self._prefix()
        if self.embed_tools_check.isChecked() and not separate:
            axis_id = str(data.get("id", ""))
            if self._reuse_axis_tool("iso230", prefix, axis_id):
                return
            try:
                window = Iso230Window(prefix, axis_id, max(self.timeout, 2.0), axis_id_was_provided=True)
            except Exception as ex:
                self._add_error_tab(f"ISO230 {axis_id}", f"Could not open ISO230 App inside the navigator.\n\n{ex}")
                return
            window._axis_tool_kind = "iso230"
            window._embedded_axis_launcher = self._navigate_axis_tool
            window._embedded_daq_launcher = self._navigate_daq
            window._embedded_rtlog_launcher = self._navigate_rtlog
            self._add_tool_tab(window, f"ISO230 {axis_id}")
            return
        self._open_script("start_iso230.sh", data["id"], prefix=prefix)

    THREAD_TIMING_GROUPS = {
        "Period": ("MCU-ThdPrdMin", "MCU-ThdPrdMax"),
        "Send": ("MCU-ThdSndMin", "MCU-ThdSndMax"),
        "Execute": ("MCU-ThdExeMin", "MCU-ThdExeMax"),
        "Latency": ("MCU-ThdLatMin", "MCU-ThdLatMax"),
    }

    def _is_thread_timing_pv(self, pv):
        return any(token in str(pv) for token in ("MCU-ThdPrd", "MCU-ThdLat", "MCU-ThdExe", "MCU-ThdSnd"))

    def _thread_pvs(self, suffixes):
        return [f"{self._prefix()}:{suffix}" for suffix in suffixes]

    def _thread_label_from_suffix(self, suffix):
        labels = {
            "MCU-ThdPrdMin": "Period min",
            "MCU-ThdPrdMax": "Period max",
            "MCU-ThdSndMin": "Send min",
            "MCU-ThdSndMax": "Send max",
            "MCU-ThdExeMin": "Execute min",
            "MCU-ThdExeMax": "Execute max",
            "MCU-ThdLatMin": "Latency min",
            "MCU-ThdLatMax": "Latency max",
        }
        return labels.get(suffix, suffix)

    def _print_thread_pvs(self, items):
        lines = ["Thread PVs", ""]
        for info in items:
            label = info.get("label", "")
            value = info.get("value", "")
            pv = info.get("pv", "")
            if value != "":
                lines.append(f"{pv}\t{label}\t{value}")
            else:
                lines.append(f"{pv}\t{label}")
        text = "\n".join(lines)
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("Thread PVs")
        dialog.resize(760, 520)
        layout = QtWidgets.QVBoxLayout(dialog)
        edit = QtWidgets.QPlainTextEdit()
        edit.setReadOnly(True)
        edit.setPlainText(text)
        layout.addWidget(edit, 1)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        copy_button = buttons.addButton("Copy", QtWidgets.QDialogButtonBox.ActionRole)
        copy_button.clicked.connect(lambda: QtWidgets.QApplication.clipboard().setText(text))
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _open_thread_timing_graph(self):
        suffixes = []
        for group_suffixes in self.THREAD_TIMING_GROUPS.values():
            suffixes.extend(group_suffixes)
        self._open_thread_trend(self._thread_pvs(suffixes), title="All Thread Timing")

    def _open_thread_group_graph(self, group_name):
        suffixes = self.THREAD_TIMING_GROUPS.get(group_name, ())
        if suffixes:
            self._open_thread_trend(self._thread_pvs(suffixes), title=f"Thread {group_name}")

    def _open_thread_latency_graph(self):
        self._open_thread_group_graph("Latency")

    def _open_thread_execute_graph(self):
        self._open_thread_group_graph("Execute")

    def _open_thread_trend(self, pvs, title="Thread Timing", separate=False):
        pvs = list(pvs or [])
        if self.embed_tools_check.isChecked() and not separate:
            window = ThreadTrendWindow(pvs, title=title, timeout=max(self.timeout, 1.0))
            self._add_tool_tab(window, title)
            return
        window = ThreadTrendWindow(pvs, title=title, timeout=max(self.timeout, 1.0))
        window.show()
        self._embedded_tools.append(window)

    def _navigate_daq(self, prefix, pvs, motion_trigger=""):
        if self._closing:
            return True
        if self._demo:
            self.statusBar().showMessage("DAQ requires an online IOC", 5000)
            return True
        if not self.embed_tools_check.isChecked():
            return False
        self._open_daq(pvs, prefix=prefix, motion_trigger=motion_trigger,
                       title="Triggered DAQ" if motion_trigger else "DAQ / FFT")
        return True

    def _open_daq(self, initial_pvs=None, separate=False, title=None, prefix=None, motion_trigger=""):
        prefix = prefix or self._prefix()
        initial_pvs = list(initial_pvs or [])
        if self.embed_tools_check.isChecked() and not separate:
            window = DaqWindow(default_prefix=prefix, initial_pvs=initial_pvs, timeout=max(self.timeout, 2.0))
            if motion_trigger:
                window.trigger_pv.setText(motion_trigger)
                window.trigger_edge.setCurrentIndex(0)
                window.trigger_threshold.setValue(0.5)
                window.trigger_enabled.setChecked(True)
            self._add_tool_tab(window, title or ("PV Graph" if initial_pvs else "DAQ / FFT"))
            return
        args = ["--motion-trigger", motion_trigger] if motion_trigger else []
        self._spawn(script_command("start_daq.sh", prefix, *initial_pvs, *args, app_dir=self.app_dir), self.app_dir)

    def _navigate_rtlog(self, prefix, axis_id):
        if self._closing:
            return True
        if self._demo:
            self.statusBar().showMessage("RT Logger requires an online IOC", 5000)
            return True
        prefix = str(prefix or "").strip().rstrip(":")
        axis_id = str(axis_id or "").strip()
        if not prefix or not axis_id.isdecimal():
            self.statusBar().showMessage("Select a valid IOC and numeric axis ID first", 5000)
            return True
        if not self.embed_tools_check.isChecked():
            return False
        self._open_rtlog({"id": axis_id}, prefix=prefix)
        return True

    def _open_rtlog(self, data=None, separate=False, prefix=None):
        prefix = prefix or self._prefix()
        if (prefix.rstrip(":") == self._snapshot.get("prefix", "").rstrip(":")
                and self._snapshot.get("capabilities", {}).get("rt_log") is False):
            self.statusBar().showMessage("RT Logger interface not detected on this IOC. Refresh to check again.", 6000)
            return
        axis_id = str((data or {}).get("id", "1"))
        if self.embed_tools_check.isChecked() and not separate:
            window = RtLogWindow(
                prefix=prefix,
                timeout=max(self.timeout, 2.0),
                poll_ms=250,
                history_limit=200,
                launch_axis_id=axis_id,
            )
            self._add_tool_tab(window, f"RT Log {axis_id}")
            return
        if data is None:
            self._open_script_no_object("start_rtlog.sh")
        else:
            self._open_script("start_rtlog.sh", axis_id, prefix=prefix)

    def _open_axis_troubleshooting(self, selected=None):
        from ecmc_axis_troubleshooting import AxisTroubleshooting, MAX_AXES
        axes=self._snapshot.get("axes",[])
        if not axes:
            self.statusBar().showMessage("No axes discovered",5000)
            return
        if selected is not None and len(selected)>MAX_AXES:
            self.statusBar().showMessage("Select at most 8 axes per troubleshooting view",5000)
            return
        pane=AxisTroubleshooting(axes,selected or [],demo=self._demo,
                                 on_axis=self._open_native_axis_expert,on_plot=self._open_hardware_trend)
        self._add_tool_tab(pane,"Axis troubleshooting")
        if not selected:
            pane._choose()

    def _open_native_axis_expert(self, data, interface="native",prefix=None,master=None):
        from ecmc_axis_expert_panel import AxisExpertPanel
        base = data.get("motor", "")
        if not base:
            self.statusBar().showMessage("No axis PV base discovered.", 5000)
            return
        prefix=prefix or self._snapshot.get("prefix") or self._prefix()
        master=self._snapshot.get("master","0") if master is None else master
        data=dict(data)
        key = (prefix, base, self._demo)
        for index in range(self.tabs.count()):
            panel = self.tabs.widget(index)
            if getattr(panel,"_axis_expert_key",None) == key:
                panel.interface.setCurrentIndex(1 if interface == "motor" else 0)
                self.tabs.setCurrentIndex(index)
                return
        is_real = normalize_axis_type(data.get("axis_type")) == "REAL"
        actions = [("Hardware",lambda: self._open_axis_hardware(data,prefix=prefix,master=master)),
                   ("Trend & Tuning" if is_real else "Trend",lambda: self._open_axis_trend(data,prefix=prefix))]
        if is_real:
            actions.append(("Tuning",lambda: self._open_axis_trend(data,prefix=prefix,expanded=True)))
        if not self._demo:
            actions.extend([("Controller",lambda: self._open_controller(data,prefix=prefix)),
                            ("Axis config",lambda: self._open_axis_config(data,prefix=prefix))])
        panel = AxisExpertPanel(base,data["id"],demo=self._demo,on_plot=self._open_hardware_trend,
                                actions=actions,interface=interface,ioc_prefix=prefix)
        # Capture only discovery for the same IOC; never borrow groups from another IOC.
        import copy
        snapshot=copy.deepcopy(self._snapshot) if self._snapshot.get("prefix")==prefix else {}
        timeout=min(self.timeout,0.35)
        if not self._demo:
            def load_diagnosis_context():
                from ecmc_motion_diagnosis_context import resolve_context
                return resolve_context(EpicsClient(timeout=timeout),prefix,base,master,snapshot)
            panel.diagnosis_context_loader=load_diagnosis_context
        panel._axis_expert_key = key
        self._add_tool_tab(panel,f"Axis {data['id']} Expert")

    def _open_axis_panel(self, data, panel="ecmcAxis.ui"):
        motor = data.get("motor", "")
        motor_prefix, _, name = motor.rpartition(":")
        macro = f"DEV={motor_prefix},IOC={self._prefix()},Axis={name},AX_ID={data['id']}"
        self._caqtdm(panel, macro)

    def _open_motor_record_panel(self, data):
        motor = data.get("motor", "")
        motor_prefix, _, name = motor.rpartition(":")
        macro = f"DEV={motor_prefix},IOC={self._prefix()},Axis={name},AX_ID={data['id']}"
        panel = "ecmc_motorx_all.ui" if any(
            (directory / "ecmc_motorx_all.ui").is_file()
            for directory in panel_directories(self.caqtdm_override)) else "motorx_all.ui"
        self._caqtdm(panel, macro)

    def _open_linked_axis(self,prefix,motor):
        key=(prefix,motor,self._demo)
        for i in range(self.tabs.count()):
            if getattr(self.tabs.widget(i),"_axis_expert_key",None)==key:
                self.tabs.setCurrentIndex(i)
                return
        snapshot=self._snapshot
        if snapshot.get("prefix")==prefix:
            matches=[a for a in snapshot.get("axes",[]) if a.get("motor")==motor]
            if len(matches)==1:
                self._open_native_axis_expert(matches[0],prefix=prefix,master=snapshot.get("master","0"))
                return
        if self._demo:
            self.statusBar().showMessage("Linked demo axis unavailable",5000)
            return
        # Resolve the actual axis ID from discovery, never guess it from channel or slave.
        task=DiscoveryTask(prefix,self.timeout,self.host_pv_edit.text().strip())
        self._tasks.add(task)
        def done(snapshot,error):
            self._tasks.discard(task)
            if self._closing:
                return
            matches=[a for a in snapshot.get("axes",[]) if a.get("motor")==motor] if not error else []
            if len(matches)!=1:
                QtWidgets.QMessageBox.warning(self,"Axis unavailable",error or f"No unique axis found for {motor} in {prefix}.")
                return
            self._open_native_axis_expert(matches[0],prefix=prefix,master=snapshot.get("master","0"))
        task.signals.finished.connect(done)
        self.thread_pool.start(task)

    def _open_axis_hardware(self, data, prefix=None, master=None):
        prefix = prefix or self._snapshot.get("prefix") or self._prefix()
        master = self._snapshot.get("master","0") if master is None else master
        motor = data.get("motor")
        if not motor:
            self.statusBar().showMessage("This axis has no motor PV prefix.", 5000)
            return
        if self._demo:
            self._show_axis_hardware(prefix, motor, data.get("hardware_links", []),master=master)
            return
        task = AxisHardwareTask(prefix, motor, master, self.timeout)
        self._tasks.add(task)
        self.statusBar().showMessage(f"Reading hardware links for {motor}…")

        def done(hardware, error):
            self._tasks.discard(task)
            if self._closing:
                return
            if error:
                self.statusBar().showMessage(f"Could not read hardware links for {motor}.", 5000)
                QtWidgets.QMessageBox.warning(self, "Axis hardware lookup failed", error)
                return
            self._show_axis_hardware(prefix, motor, hardware,master=master)

        task.signals.finished.connect(done)
        self.thread_pool.start(task)

    def _show_axis_hardware(self, prefix, motor, hardware,master="0"):
        if not hardware:
            self.statusBar().showMessage(f"No EtherCAT hardware links found for {motor}.", 5000)
            return
        # One workspace with one directly accessible tab per unique linked slave.
        # HardwarePanel monitors only the visible page; propagate write protection.
        key=(prefix,motor,self._demo)
        for index in range(self.tabs.count()):
            existing=self.tabs.widget(index)
            if getattr(existing,"_axis_hardware_key",None)==key:
                self.tabs.setCurrentIndex(index)
                return
        from ecmc_axis_hardware_panel import AxisHardwarePanel
        panel=AxisHardwarePanel(prefix,master,hardware,
                                timeout=self.timeout,demo=self._demo,on_plot=self._open_hardware_trend,
                                on_axis=self._open_linked_axis,axis_context=(prefix,motor))
        panel._axis_hardware_key=key
        self._add_tool_tab(panel,f"{motor} Hardware")

    def _launch_generated_overview(self, write_display, name, *args):
        directory = tempfile.TemporaryDirectory(prefix="ecmc_overview_")
        display = Path(directory.name) / f"{name}.ui"
        try:
            panel_dir = self.caqtdm_override or INSTALLED_QT_DIR
            write_display(display, *args, panel_dir=panel_dir)
            # The PSI caqtdm wrapper backgrounds caQtDM. Track the viewer itself
            # so the temporary display stays available while it is open.
            process = launch_caqtdm(display, "", panel_dir, prefer_binary=True)
        except Exception as ex:
            directory.cleanup()
            QtWidgets.QMessageBox.critical(self, "Launch failed", str(ex))
            return
        self.statusBar().showMessage("Opened caQtDM overview.", 5000)
        timer = QtCore.QTimer(QtWidgets.QApplication.instance())

        def cleanup():
            if process.poll() is not None:
                timer.stop()
                directory.cleanup()
                timer.deleteLater()

        timer.timeout.connect(cleanup)
        timer.start(1000)

    def _open_hardware_panel(self, data):
        master = int(data.get("master", self._snapshot.get("master", "0")))
        slave = int(data["id"])
        name = data.get("name") or data.get("panel") or ""
        prefix = self._snapshot.get("prefix") or self._prefix()
        key = (prefix, master, slave, self._demo)
        for index in range(self.tabs.count()):
            existing = self.tabs.widget(index)
            if getattr(existing, "_hardware_tab_key", None) == key:
                self.tabs.setCurrentIndex(index)
                return
        title = f"s{slave:03d} {name}" if master == 0 else f"m{master} s{slave:03d} {name}"
        self._open_native_hardware([data], title.strip())
        panel = self.tabs.currentWidget()
        panel._hardware_tab_key = key
        self.tabs.setTabToolTip(self.tabs.currentIndex(), f"{prefix}: m{master} s{slave:03d} {name}")

    def _open_signal_daq(self,pvs):
        if self._demo or not pvs:
            return
        self._open_daq(pvs,title="DAQ / FFT — "+(pvs[0] if len(pvs)==1 else "Signals"))

    def _open_axis_trend(self, data, prefix=None, expanded=False):
        from ecmc_tuning_qt import TuningWindow
        from ecmc_axis_tuning_context import AxisTuningContext
        base = data.get("motor", "")
        prefix = prefix or self._snapshot.get("prefix") or self._prefix()
        axis_id = str(data.get("id", ""))
        if not base or not axis_id.isdecimal():
            self.statusBar().showMessage("Axis identity unavailable", 5000)
            return
        is_real = normalize_axis_type(data.get("axis_type")) == "REAL"
        if expanded and not is_real:
            self.statusBar().showMessage("Tuning requires a real axis", 5000)
            return
        key = (prefix, base, axis_id, self._demo)
        for window in getattr(self, "_hardware_trends", []):
            if not window._closed and window._axis_key == key:
                if expanded and window._tuning is not None:
                    window.show_motion()
                elif not expanded:
                    if not window._pvs:
                        for suffix in ('-PosAct','-PosSet','-TgtPosCmd','-PosErr'):
                            window.add_pv(base+suffix)
                    window.show()
                    window.raise_()
                    window.activateWindow()
                return
        pvs = [base+s for s in ("-PosAct","-PosSet","-TgtPosCmd","-PosErr")]
        demo_value = (lambda name: 0.) if self._demo else None
        window = self._open_hardware_trend(pvs if not expanded else [], demo_value=demo_value,
                                           show=not expanded, allow_empty=expanded)
        if window is None:
            return
        window._axis_key = key
        if window._fast_capture is not None:
            window._fast_capture.set_axis(prefix, int(axis_id))
            self._update_fast_sources(window)
        if not is_real:
            return
        try:
            client = None if self._demo else EpicsClient(timeout=max(self.timeout, 2.0))
            allowed = lambda: not self.widget_protection.isChecked()
            options = (dict(writes_allowed=allowed) if self._demo else
                       AxisTuningContext(client,prefix,axis_id,base,allowed).kwargs())
            window.attach_tuning(lambda parent:TuningWindow(self,client,base,
                                 demo=self._demo,compact=True,**options), expanded)
        except Exception as ex:
            self.statusBar().showMessage("Tuning unavailable: "+str(ex), 10000)

    def _open_hardware_trend(self, pvs, add=False, demo_value=None, show=True, allow_empty=False):
        if (not pvs and not allow_empty) or (self._demo and demo_value is None):
            return
        windows = getattr(self, "_hardware_trends", [])
        windows = [w for w in windows if not w._closed]
        self._hardware_trends = windows
        if add and windows:
            labels = [f"{i+1}: {', '.join(w._pvs) or 'Empty trend'}" for i,w in enumerate(windows)]
            choice, ok = QtWidgets.QInputDialog.getItem(self, "Add to trend",
                "Select trend window:", labels, len(labels)-1, False)
            if not ok:
                return
            window = windows[labels.index(choice)]
            for pv in pvs:
                window.add_pv(pv, demo_value)
            window.show()
            window.raise_()
            window.activateWindow()
            return
        window = HardwareTrendWindow(pvs, parent=self, demo_value=demo_value)
        windows.append(window)
        window.destroyed.connect(lambda *_: self._hardware_trends.remove(window)
                                 if window in self._hardware_trends else None)
        if window._fast_capture is not None:
            prefix = self._snapshot.get("prefix", "").rstrip(":")
            if prefix and pvs and pvs[0].startswith(prefix + ":"):
                window._fast_capture.prefix.setText(prefix)
            self._update_fast_sources(window)
        if show:
            window.show()
        return window

    def _open_plc_fast_capture(self, prefix, sources, add=False):
        """Stage sources without starting acquisition or changing an active sampler."""
        if self._closing or self._demo:
            return
        from ecmc_hardware_trend import HardwareTrendWindow
        prefix = prefix.strip().rstrip(":")
        if (prefix == self._snapshot.get("prefix", "").rstrip(":")
                and self._snapshot.get("capabilities", {}).get("rt_trend") is False):
            self.statusBar().showMessage("RT Trend sampler interface not detected on this IOC. Refresh to check again.", 6000)
            return
        sources = list(dict.fromkeys(sources))
        if not prefix or not sources or len(sources) > 32:
            return
        windows = [w for w in getattr(self, "_hardware_trends", []) if not w._closed]
        self._hardware_trends = windows
        candidates = [w for w in windows if w._fast_capture is not None
                      and w._fast_capture.prefix.text().strip().rstrip(":") == prefix]
        if any(w._fast_capture.worker is not None for w in candidates):
            self.statusBar().showMessage("Stop active Fast Capture on this IOC before changing sources", 6000)
            return
        window = None
        if add and candidates:
            labels = [f"{i+1}: {w.windowTitle()}" for i,w in enumerate(candidates)]
            labels.append("New Fast Capture window")
            choice, ok = QtWidgets.QInputDialog.getItem(self, "Add PLC variables",
                "Fast Capture window", labels, 0, False)
            if not ok:
                return
            if choice != labels[-1]:
                window = candidates[labels.index(choice)]
        if window is None:
            window = HardwareTrendWindow([], parent=self)
            window.setWindowTitle("Fast Capture — " + prefix)
            windows.append(window)
            window.destroyed.connect(lambda *_: self._hardware_trends.remove(window)
                                     if window in self._hardware_trends else None)
            window._fast_capture.prefix.setText(prefix)
            existing = []
        else:
            existing = [line.strip() for line in window._fast_capture.sources.toPlainText().splitlines() if line.strip()]
        panel = window._fast_capture
        combined = list(dict.fromkeys(existing + sources))
        if len(combined) > 32:
            self.statusBar().showMessage("Fast Capture supports at most 32 sources", 6000)
            return
        panel.sources.setPlainText("\n".join(combined))
        panel.mode.setCurrentIndex(0)
        self._update_fast_sources(window)
        window._pages.setCurrentWidget(panel)
        window.show()
        window.raise_()
        window.activateWindow()

    def _update_fast_sources(self, window):
        from ecmc_fast_source_discovery import axis_sources, catalog_ethercat_sources

        panel = window._fast_capture
        snapshot = self._snapshot
        prefix = snapshot.get("prefix", "").rstrip(":")
        if panel is None or window._closed or not prefix or panel.prefix.text().strip().rstrip(":") != prefix:
            return
        sources = list(axis_sources(snapshot.get("axes", ())))
        sources.extend(catalog_ethercat_sources(snapshot))
        panel.set_discovered_sources(prefix, sources)

    def _open_snapshot_compare(self):
        from ecmc_snapshot_compare_panel import SnapshotCompare
        self._add_tool_tab(SnapshotCompare(lambda:self._snapshot),"Snapshot comparison")

    def _open_domain_monitor(self):
        from ecmc_domain_monitor import DomainMonitor
        prefix=self._snapshot.get("prefix")
        if not prefix:return
        count=next((item.get("value") for group in self._snapshot.get("ecmc",[]) for item in group.get("items",[]) if item.get("label")=="EtherCAT domains"),None)
        if count is None:
            self.statusBar().showMessage("Domain count unavailable in discovery",5000)
            return
        self._add_tool_tab(DomainMonitor(prefix,self._snapshot.get("master",0),count,demo=self._demo,on_plot=self._open_hardware_trend),"Domain working counters")

    def _open_slave_order(self):
        from ecmc_slave_order import SlaveOrderPanel
        prefix=self._snapshot.get("prefix")
        if not prefix:return
        def health(obj):
            if self._snapshot.get("prefix")!=prefix:return "Unknown"
            base=_join_prefix_pv(prefix,obj.get("pv_base",""))
            return self._health_values.get(base+"-Online|"+base+"-Operational",{}).get("status","Unknown")
        def open_slave(obj):
            if self._snapshot.get("prefix")==prefix and self._prefix()==prefix:self._open_hardware_panel(obj)
        self._add_tool_tab(SlaveOrderPanel(self._snapshot.get("hardware",[]),health,open_slave),"Slave order")

    def _open_master_diagnostics(self):
        from ecmc_master_panel import MasterPanel
        prefix = self._snapshot.get("prefix") or self._prefix()
        master = self._snapshot.get("master", "0")
        key = (prefix, str(master), self._demo)
        for index in range(self.tabs.count()):
            if getattr(self.tabs.widget(index), "_master_key", None) == key:
                self.tabs.setCurrentIndex(index)
                return
        panel = MasterPanel(prefix, master, self._snapshot.get("hardware", []),
                            timeout=self.timeout, demo=self._demo,
                            on_plot=self._open_hardware_trend, on_slave=self._open_hardware_panel)
        panel._master_key = key
        self._add_tool_tab(panel, f"EtherCAT m{master}")

    def _open_native_hardware(self, slaves, title):
        prefix=self._snapshot.get("prefix") or self._prefix()
        master=self._snapshot.get("master","0")
        panel = HardwarePanel(prefix,master,slaves,
                              timeout=self.timeout, demo=self._demo,
                              on_plot=self._open_hardware_trend,on_axis=self._open_linked_axis,
                              known_axes=self._snapshot.get('axes',[]))
        self._add_tool_tab(panel, title)

    def _open_subscription_diagnostics(self):
        from ecmc_subscription_diagnostics import SubscriptionDiagnostics
        for index in range(self.tabs.count()):
            if isinstance(self.tabs.widget(index),SubscriptionDiagnostics):
                self.tabs.setCurrentIndex(index)
                return
        self._add_tool_tab(SubscriptionDiagnostics(),"Subscriptions")

    def _open_sequence_editor(self, data=None):
        from ecmc_sequence_editor import SequenceEditor
        data = data if isinstance(data, dict) else {}
        prefix = self._snapshot.get("prefix") or self._prefix()
        sequence_id = str(data["id"]) if "id" in data else None
        key = (prefix, sequence_id)
        for index in range(self.tabs.count()):
            widget = self.tabs.widget(index)
            if getattr(widget, "_sequence_key", None) == key:
                self.tabs.setCurrentIndex(index)
                return
        from ecmc_fast_source_discovery import axis_sources, catalog_ethercat_sources
        axes = self._snapshot.get("axes", [])
        suggestions = list(axis_sources(axes))
        # Bit-qualified fast sampler sources are not necessarily scalar
        # sequencer data items; suggest the underlying word instead.
        suggestions = [(name, label) for name, label in suggestions
                       if not name.rsplit(".", 1)[-1].isdigit()]
        try:
            suggestions.extend(catalog_ethercat_sources(self._snapshot))
        except (OSError, ValueError, KeyError):
            pass  # Offline or missing catalog: manual entry still works.
        pane = SequenceEditor(prefix, demo=self._demo, axes=axes,
                              sequences=self._snapshot.get("sequences", []),
                              data_items=suggestions)
        pane._sequence_key = key
        pane.sequence_id = sequence_id
        pane.sequence_pv_prefix = data.get("pv_prefix", "")
        title = ("Sequence " + sequence_id + ": " + data.get("name", "")) if sequence_id is not None else "Offline sequencer: " + prefix
        self._add_tool_tab(pane, title)

    def _open_engineering_tool(self, kind):
        if kind == "dashboard":
            from ecmc_custom_dashboard import CustomDashboard
            pane = CustomDashboard(on_plot=self._open_hardware_trend, demo=self._demo)
        elif kind == "axis_compare":
            from ecmc_axis_compare import AxisCompare
            pane = AxisCompare(demo=self._demo)
        else:
            from ecmc_physical_topology import PhysicalTopology
            pane = PhysicalTopology()
        self._add_tool_tab(pane, {"dashboard":"Multi-IOC dashboard", "axis_compare":"Axis comparison", "topology":"Physical port map"}[kind])

    def _open_native_diagnostic(self,kind,data=None):
        from ecmc_native_diagnostic_panel import NativeDiagnosticPanel
        prefix=self._snapshot.get("prefix") or self._prefix()
        object_id=(data or {}).get("id")
        key=(prefix,kind,object_id)
        for i in range(self.tabs.count()):
            if getattr(self.tabs.widget(i),"_native_diagnostic_key",None)==key:
                self.tabs.setCurrentIndex(i)
                return
        pane=NativeDiagnosticPanel(prefix,kind,object_id,demo=self._demo,
                                   on_plot=self._open_hardware_trend,timeout=self.timeout)
        if kind == "plc" and object_id is not None:
            from ecmc_plc_browser import PlcBrowser
            diagnostics = pane
            pane = QtWidgets.QTabWidget()
            pane.addTab(diagnostics, "Existing PV diagnostics / trends")
            browser = PlcBrowser(prefix, object_id, demo=self._demo, on_plot=self._open_hardware_trend,
                                 on_fast=self._open_plc_fast_capture
                                 if self._snapshot.get("capabilities", {}).get("rt_trend") is not False else None)
            pane.addTab(browser, "Compiled source / variables")
            profile=NativeDiagnosticPanel(prefix,"plc_profile",object_id,demo=self._demo,
                                          on_plot=self._open_hardware_trend,timeout=self.timeout)
            pane.addTab(profile,"PLC profiling")
            def protect(protected):
                browser.set_write_protected(protected)
                profile.set_write_protected(protected)
            pane.set_write_protected = protect
        elif kind == "thread":
            diagnostics=pane
            pane=QtWidgets.QTabWidget()
            pane.addTab(diagnostics,"RT timing")
            pane.addTab(NativeDiagnosticPanel(prefix,"asyn_profile",demo=self._demo,
                       on_plot=self._open_hardware_trend,timeout=self.timeout),"Asyn profiling")
        pane._native_diagnostic_key=key
        self._add_tool_tab(pane,kind.replace("_"," ").title()+(" "+str(object_id) if object_id is not None else ""))

    def _open_object_panel(self, panel, data):
        item_id = int(data["id"])
        macro = f"SYS={self._prefix()},IOC={self._prefix()},ID_1={item_id},ID_2={item_id:02d}"
        self._caqtdm(panel, macro)

    def _open_axis_group_panel(self, data):
        self._caqtdm("ecmcAxesGrpxx.ui", f"IOC={self._prefix()},GRP_ID={int(data['id'])}")

    def _open_state_machine_panel(self, data):
        item_id = int(data["id"])
        macro = f"SYS={self._prefix()},IOC={self._prefix()},ID_1={item_id},ID_2={item_id:02d}"
        self._caqtdm("ecmcSMxx.ui", macro)

    def _open_overview(self, script_name, *filters):
        for directory in (self.caqtdm_dir, INSTALLED_QT_DIR):
            script = (directory / script_name).absolute()
            if script.is_file():
                self._spawn(
                    ["python3", str(script), "--rows", "1", *filters, self._prefix()],
                    script.parent,
                )
                return
        QtWidgets.QMessageBox.critical(
            self, "Launch failed",
            f"{script_name} was not found in {self.caqtdm_dir} or {INSTALLED_QT_DIR}.",
        )

    def _open_axis_groups_overview(self):
        self._open_overview("ecmc_start_axesgroup_overview.py")

    def _open_motion_overview(self):
        prefix = self._snapshot.get("prefix") or self._prefix()
        axes = [axis for axis in self._snapshot.get("axes", []) if axis.get("motor")]
        if not axes:
            self.statusBar().showMessage(f"No motion axes found for {prefix}.", 5000)
            return
        self._launch_generated_overview(write_motion_overview, "MotionAxesOverview", prefix, axes)

    def _open_state_machines_overview(self):
        self._open_overview("ecmc_start_sm_overview.py")

    def _open_compact_group(self,data,separate=False):
        from ecmc_axis_group_panel import group_members
        members=group_members(data.get("axes",""),self._snapshot.get("axes",[]))
        self._open_compact_overview([axis for _,axis in members if axis],True,separate=separate)

    def _open_compact_overview(self,objects,axis,separate=False):
        from ecmc_compact_overviews import CompactOverview
        prefix=self._snapshot.get("prefix") or self._prefix()
        master=self._snapshot.get("master","0")
        if not objects: return
        def expert(obj):
            if axis:
                self._open_native_axis_expert(obj,prefix=prefix,master=master)
            elif self._snapshot.get("prefix")==prefix:
                self._open_hardware_panel(obj)
            else:
                self.statusBar().showMessage("Select the overview IOC before opening hardware",5000)
        pane=CompactOverview(objects,prefix,master,expert,axis=axis,demo=self._demo)
        title=("Compact axes" if axis else "Compact hardware")+" — "+prefix
        if not separate:
            self._add_tool_tab(pane,title)
            return
        pane.setParent(self,QtCore.Qt.Window)
        pane.setWindowTitle(title)
        screen=QtWidgets.QApplication.screenAt(self.mapToGlobal(self.rect().center()))
        pane.fit_window(screen)
        pane.set_write_protected(self.widget_protection.isChecked())
        pane.setAttribute(QtCore.Qt.WA_DeleteOnClose,True)
        windows=getattr(self,"_compact_windows",None)
        if windows is None:
            windows=self._compact_windows=[]
        windows.append(pane)
        def cleanup(*_):
            if pane in windows:
                windows.remove(pane)
        pane.destroyed.connect(cleanup)
        pane.show()

    def _open_axes_for_group(self, data):
        from ecmc_axis_group_panel import AxisGroupPanel
        pane=AxisGroupPanel(data,self._snapshot.get("axes",[]),self._open_native_axis_expert,demo=self._demo)
        self._add_tool_tab(pane,data.get("name","Axis group"))

    def _open_axes_for_state_machine(self, data):
        self._open_overview("ecmc_start_axis_overview.py", "--sm_id_mst", str(data["id"]))

    def _open_cpp_logic(self, data):
        self._open_native_diagnostic("cpp_logic",data)

    def _open_cpp_logic_overview(self):
        self._caqtdm("ecmcCppLogicOverview.ui", f"IOC={self._prefix()}")

    def _open_safety_plugin(self):
        panel_dir = self.safety_qt_dir if self.safety_qt_dir.exists() else self.caqtdm_dir
        self._caqtdm("ecmc_plugin_safety_main.ui", f"IOC={self._prefix()}", panel_dir)

    def _open_ethercat_tool(self, data):
        prefix = self._snapshot.get("prefix") or self._prefix()
        master = self._snapshot.get("master", "0")
        slave = data["id"]
        window = EthercatToolWindow(prefix, master, slave, timeout=self.timeout, demo=self._demo)
        window.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        if self.embed_tools_check.isChecked():
            self._add_tool_tab(window, f"EtherCAT m{master} · Slave {slave}")
        else:
            window.setParent(self, QtCore.Qt.Window)
            window.show()

    def _open_sdo(self, data, separate=False):
        default_host = self._ssh_host or self._snapshot.get("ssh_host", "")
        host, accepted = QtWidgets.QInputDialog.getText(
            self,
            "Open Remote SDO Browser",
            "SSH server / host:",
            QtWidgets.QLineEdit.Normal,
            default_host,
        )
        if not accepted:
            return
        host = host.strip()
        if not host:
            QtWidgets.QMessageBox.warning(self, "Missing SSH host", "Enter the SSH host before opening the SDO browser.")
            return
        self._ssh_host = host
        master = self._snapshot.get("master", "0")
        slave = str(data["id"])
        if self.embed_tools_check.isChecked() and not separate:
            window = SdoBrowserWindow(host, master, slave)
            hw_name = str(data.get("name") or data.get("panel") or "").strip()
            title = f"SDO {slave} {hw_name}".strip()
            self._add_tool_tab(window, title)
            return
        self._spawn(script_command("start_sdo.sh", host, master, slave, app_dir=self.app_dir), self.app_dir)


def main():
    parser = argparse.ArgumentParser(description="Browse an ecmc IOC and launch object-specific tools")
    parser.add_argument("prefix", nargs="?", default="IOC:ECMC", help="IOC PV prefix")
    parser.add_argument("--ssh-host", default="", help="SSH host used by the SDO browser")
    parser.add_argument(
        "--ssh-host-pv", default="MCU-Cfg-Hostname", help="optional hostname PV or suffix read during refresh"
    )
    parser.add_argument("--timeout", type=float, default=1.0, help="PV read timeout")
    parser.add_argument("--caqtdm-dir", default="", help="directory containing ecmc caQtDM panels")
    parser.add_argument("--demo", action="store_true", help="show an offline example IOC without reading PVs")
    args = parser.parse_args()
    app = QtWidgets.QApplication(sys.argv)
    from core.ecmc_fault_log import enable_fault_log
    enable_fault_log()
    window = IocNavigator(args.prefix, args.ssh_host, args.ssh_host_pv, args.timeout, args.caqtdm_dir, args.demo)
    window.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
