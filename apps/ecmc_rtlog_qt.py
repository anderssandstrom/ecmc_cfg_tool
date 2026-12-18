#!/usr/bin/env python3
import argparse
import ast
import os
import re
from ecmc_caqtdm import launch_caqtdm
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from qt_compat import QtCore, QtGui, QtWidgets


Signal = getattr(QtCore, "pyqtSignal", None)
if Signal is None:
    Signal = getattr(QtCore, "Signal")

from ecmc_stream_qt import CompactDoubleSpinBox, EpicsClient, _join_prefix_pv


APP_LAUNCH_PLACEHOLDER = "Open app..."
APP_LAUNCH_RTLOG = "New ecmc Log App"
APP_LAUNCH_STREAM = "Stream App"
APP_LAUNCH_AXIS = "Axis Cfg App"
APP_LAUNCH_CONTROLLER = "Cntrl Cfg App"
APP_LAUNCH_MOTION = "Motion App"
APP_LAUNCH_ISO230 = "ISO230 App"
APP_LAUNCH_DAQ = "DAQ App"
APP_LAUNCH_CAQTDM_MAIN = "caqtdm Main"

LEVEL_COLORS = {
    "INFO": "#1d4ed8",
    "WARNING": "#b45309",
    "ERROR": "#b91c1c",
    "DEBUG": "#4b5563",
}

FILTER_MODE_NONE = 0
FILTER_MODE_ALL = 1
FILTER_MODE_SELECTED = 2

SOURCE_TYPE_OPTIONS = [
    ("Axis Family", 1),
    ("Axis Base", 2),
    ("Axis Sequencer", 3),
    ("Axis Data", 4),
    ("Axis Monitor", 5),
    ("Axis Encoder", 6),
    ("Axis Drive", 7),
    ("Axis PID", 8),
    ("Axis Trajectory", 9),
    ("Axis PVT", 10),
    ("Motor Family", 11),
    ("Motor Axis", 12),
    ("Motor Controller", 13),
    ("Master/Slave", 14),
    ("EtherCAT", 15),
    ("PLC", 16),
]

SOURCE_TYPE_LABELS = {value: label for label, value in SOURCE_TYPE_OPTIONS}

LOG_LINE_RE = re.compile(
    r"^(?P<path>.+?)/(?P<func>[^/:]+):(?P<line>\d+):\s*"
    r"(?P<level>INFO|ERROR|WARNING|DEBUG):\s*(?P<body>.*)$"
)


def _parse_int(value, default=0):
    try:
        return int(float(str(value).strip()))
    except Exception:
        return int(default)


def _truthy_pv(value):
    s = str(value or "").strip().strip('"').lower()
    if s in {"1", "true", "yes", "on", "enabled"}:
        return True
    if s in {"0", "false", "no", "off", "disabled"}:
        return False
    try:
        return float(s) != 0.0
    except Exception:
        return False


def _decode_waveform_text(value):
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
        if b"\x00" in raw:
            raw = raw.split(b"\x00", 1)[0]
        return raw.decode("utf-8", errors="replace")

    text = str(value).strip()
    if not text:
        return ""
    if not (text.startswith("[") and text.endswith("]")):
        return text
    try:
        parsed = ast.literal_eval(text)
    except Exception:
        return text
    if not isinstance(parsed, (list, tuple)):
        return text
    try:
        vals = []
        for item in parsed:
            iv = int(item)
            if iv == 0:
                break
            if 0 <= iv <= 255:
                vals.append(iv)
            else:
                return text
        return bytes(vals).decode("utf-8", errors="replace")
    except Exception:
        return text


def _filter_mode_label(mode_value):
    try:
        mode = int(mode_value)
    except Exception:
        mode = FILTER_MODE_ALL
    if mode == FILTER_MODE_NONE:
        return "Send None"
    if mode == FILTER_MODE_SELECTED:
        return "Selected Objects"
    return "Send All"


def _normalize_axis_object_id(value):
    s = str(value or "").strip().strip('"')
    if not s:
        return ""
    if re.fullmatch(r"[+-]?\d+\.0+", s):
        return s.split(".", 1)[0].lstrip("+")
    return s.lstrip("+")


def _combine_motor_record(axis_pfx, motor_name):
    a = str(axis_pfx or "").strip()
    m = str(motor_name or "").strip()
    if a and m:
        if m.startswith(a) or ":" in m:
            return m
        return f"{a}{m}" if a.endswith(":") else f"{a}:{m}"
    return a or m


def _mask_labels(mask_value):
    labels = []
    try:
        mask = int(mask_value)
    except Exception:
        mask = 0
    for label, type_value in SOURCE_TYPE_OPTIONS:
        if mask & (1 << int(type_value)):
            labels.append(label)
    return labels


def _compact_log_text(text, fallback_level="INFO"):
    raw = str(text or "").strip()
    if not raw:
        return ""
    m = LOG_LINE_RE.match(raw)
    if not m:
        return raw
    path = m.group("path").strip()
    func = m.group("func").strip()
    line = m.group("line").strip()
    level = (m.group("level") or fallback_level or "INFO").strip().upper()
    body = (m.group("body") or "").strip()
    body = re.sub(r"^(INFO|ERROR|WARNING|DEBUG):\s*", "", body)
    file_name = os.path.basename(path)
    return f"{level} {file_name}:{line} {func} | {body}"


class RtLogWindow(QtWidgets.QMainWindow):
    monitor_triggered = Signal()

    def __init__(self, prefix, timeout, poll_ms=250, history_limit=200, launch_axis_id="1"):
        super().__init__()
        self._base_title = "ecmc Log"
        self.setWindowTitle(self._base_title)
        self.resize(780, 560)

        self.client = EpicsClient(timeout=timeout)
        self.default_prefix = str(prefix or "").strip()
        self._last_count = None
        self._history_limit = max(10, int(history_limit or 200))
        self._updating_ctrl_widgets = False
        self._updating_filter_widgets = False
        self._axis_combo_updating = False
        self._filter_supported = True
        self._filter_missing_logged = False
        self._last_filter_rb_state = None
        self._axis_dbg_supported = True
        self._axis_dbg_missing_logged = False
        self._last_axis_dbg_state = None
        self._updating_axis_dbg_widgets = False
        self._monitor_pvs = []
        self._monitor_mode = False
        self._refresh_pending = False
        self._monitor_generation = 0
        self._live_running = False
        self._daq_windows = []

        self._build_ui(timeout=float(timeout), poll_ms=int(poll_ms or 250), launch_axis_id=launch_axis_id)
        self.monitor_triggered.connect(self._schedule_monitor_refresh)
        self._log(f"Connected via backend: {self.client.backend}")

        self._poll_timer = QtCore.QTimer(self)
        self._poll_timer.setInterval(max(50, int(poll_ms or 250)))
        self._poll_timer.timeout.connect(self.refresh_status)

        self._refresh_timer = QtCore.QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(max(50, int(poll_ms or 250)))
        self._refresh_timer.timeout.connect(self._run_scheduled_refresh)

        self.prefix_edit.editingFinished.connect(self._reconnect_live_updates)
        self._detect_filter_support()
        QtCore.QTimer.singleShot(0, self._refresh_axis_pick_combo)

    def _build_ui(self, timeout, poll_ms, launch_axis_id):
        root = QtWidgets.QWidget()
        self.setCentralWidget(root)
        layout = QtWidgets.QVBoxLayout(root)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        top_row = QtWidgets.QHBoxLayout()
        top_row.setSpacing(4)

        self.cfg_toggle_btn = QtWidgets.QPushButton("Show Config")
        self.cfg_toggle_btn.setAutoDefault(False)
        self.cfg_toggle_btn.setDefault(False)
        self.cfg_toggle_btn.clicked.connect(self._toggle_config_panel)

        self.status_toggle_btn = QtWidgets.QPushButton("Show Status")
        self.status_toggle_btn.setAutoDefault(False)
        self.status_toggle_btn.setDefault(False)
        self.status_toggle_btn.clicked.connect(self._toggle_status_panel)

        self.app_log_toggle_btn = QtWidgets.QPushButton("Show App Log")
        self.app_log_toggle_btn.setAutoDefault(False)
        self.app_log_toggle_btn.setDefault(False)
        self.app_log_toggle_btn.clicked.connect(self._toggle_app_log_panel)

        self.open_app_combo = QtWidgets.QComboBox()
        self.open_app_combo.setMinimumWidth(170)
        self.open_app_combo.addItem(APP_LAUNCH_PLACEHOLDER, "")
        self.open_app_combo.addItem(APP_LAUNCH_RTLOG, "rtlog")
        self.open_app_combo.addItem(APP_LAUNCH_STREAM, "stream")
        self.open_app_combo.addItem(APP_LAUNCH_AXIS, "axis")
        self.open_app_combo.addItem(APP_LAUNCH_CONTROLLER, "controller")
        self.open_app_combo.addItem(APP_LAUNCH_MOTION, "motion")
        self.open_app_combo.addItem(APP_LAUNCH_ISO230, "iso230")
        self.open_app_combo.addItem(APP_LAUNCH_DAQ, "daq")
        self.open_app_combo.addItem(APP_LAUNCH_CAQTDM_MAIN, "caqtdm_main")
        self.open_app_combo.activated.connect(self._on_open_app_selected)

        for w in (self.cfg_toggle_btn, self.status_toggle_btn, self.app_log_toggle_btn, self.open_app_combo):
            try:
                w.setMaximumHeight(24)
            except Exception:
                pass

        top_row.addWidget(self.cfg_toggle_btn)
        top_row.addWidget(self.status_toggle_btn)
        top_row.addWidget(self.app_log_toggle_btn)
        top_row.addWidget(QtWidgets.QLabel("Launch"))
        top_row.addWidget(self.open_app_combo)
        top_row.addStretch(1)
        layout.addLayout(top_row)

        self.cfg_group = QtWidgets.QGroupBox("Logger Configuration")
        cfg = QtWidgets.QGridLayout(self.cfg_group)
        cfg.setContentsMargins(6, 6, 6, 6)
        cfg.setHorizontalSpacing(4)
        cfg.setVerticalSpacing(4)

        self.prefix_edit = QtWidgets.QLineEdit(self.default_prefix or "IOC:ECMC")
        self.launch_axis_edit = QtWidgets.QLineEdit(str(launch_axis_id or "1").strip() or "1")
        self.launch_axis_edit.setVisible(False)
        self.axis_pick_combo = QtWidgets.QComboBox()
        self.axis_pick_combo.setMinimumWidth(170)
        self.axis_pick_combo.setMaximumWidth(260)
        self.axis_pick_combo.activated.connect(self._on_axis_combo_activated)
        self.axis_refresh_btn = QtWidgets.QPushButton("Refresh Axis")
        self.axis_refresh_btn.setAutoDefault(False)
        self.axis_refresh_btn.setDefault(False)
        self.axis_refresh_btn.clicked.connect(self._refresh_axis_pick_combo)
        self.timeout_edit = CompactDoubleSpinBox()
        self.timeout_edit.setRange(0.1, 60.0)
        self.timeout_edit.setDecimals(1)
        self.timeout_edit.setValue(float(timeout))
        self.timeout_edit.valueChanged.connect(self._set_timeout)
        self.poll_spin = QtWidgets.QSpinBox()
        self.poll_spin.setRange(50, 10000)
        self.poll_spin.setSuffix(" ms")
        self.poll_spin.setValue(max(50, int(poll_ms)))
        self.poll_spin.valueChanged.connect(self._set_poll_ms)
        self.history_spin = QtWidgets.QSpinBox()
        self.history_spin.setRange(10, 5000)
        self.history_spin.setValue(self._history_limit)
        self.history_spin.valueChanged.connect(self._set_history_limit)

        refresh_btn = QtWidgets.QPushButton("Read Status")
        refresh_btn.setAutoDefault(False)
        refresh_btn.setDefault(False)
        refresh_btn.clicked.connect(self.refresh_status)
        clear_history_btn = QtWidgets.QPushButton("Clear History")
        clear_history_btn.setAutoDefault(False)
        clear_history_btn.setDefault(False)
        clear_history_btn.clicked.connect(self._clear_history)

        cfg.addWidget(QtWidgets.QLabel("IOC Prefix"), 0, 0)
        cfg.addWidget(self.prefix_edit, 0, 1)
        cfg.addWidget(QtWidgets.QLabel("Launch Axis"), 0, 2)
        cfg.addWidget(self.axis_pick_combo, 0, 3)
        cfg.addWidget(QtWidgets.QLabel("Timeout [s]"), 0, 4)
        cfg.addWidget(self.timeout_edit, 0, 5)

        cfg.addWidget(QtWidgets.QLabel("Poll"), 1, 0)
        cfg.addWidget(self.poll_spin, 1, 1)
        cfg.addWidget(QtWidgets.QLabel("History Limit"), 1, 2)
        cfg.addWidget(self.history_spin, 1, 3)
        cfg.addWidget(self.axis_refresh_btn, 1, 4)
        cfg.addWidget(refresh_btn, 1, 5)
        cfg.addWidget(clear_history_btn, 1, 6)
        self.cfg_group.setVisible(False)
        layout.addWidget(self.cfg_group)

        self.control_group = QtWidgets.QGroupBox("Log Control")
        ctrl = QtWidgets.QGridLayout(self.control_group)
        ctrl.setContentsMargins(6, 6, 6, 6)
        ctrl.setHorizontalSpacing(4)
        ctrl.setVerticalSpacing(4)

        self.info_enable_chk = QtWidgets.QCheckBox("INFO Enabled")
        self.warn_enable_chk = QtWidgets.QCheckBox("WARNING Enabled")
        self.err_enable_chk = QtWidgets.QCheckBox("ERROR Enabled")
        self.dbg_enable_chk = QtWidgets.QCheckBox("DEBUG Enabled")
        self.info_enable_chk.toggled.connect(self._sync_word_from_checks)
        self.warn_enable_chk.toggled.connect(self._sync_word_from_checks)
        self.err_enable_chk.toggled.connect(self._sync_word_from_checks)
        self.dbg_enable_chk.toggled.connect(self._sync_word_from_checks)
        self.axis_dbg_chk = QtWidgets.QCheckBox("Axis Debug Printouts")
        self.axis_dbg_chk.toggled.connect(self._write_axis_dbg_enabled)

        ctrl.addWidget(self.info_enable_chk, 0, 0)
        ctrl.addWidget(self.warn_enable_chk, 0, 1)
        ctrl.addWidget(self.err_enable_chk, 0, 2)
        ctrl.addWidget(self.dbg_enable_chk, 0, 3)
        ctrl.addWidget(self.axis_dbg_chk, 0, 4)
        ctrl.setColumnStretch(5, 1)
        layout.addWidget(self.control_group)

        self.filter_group = QtWidgets.QGroupBox("Asyn Filter")
        flt = QtWidgets.QGridLayout(self.filter_group)
        flt.setContentsMargins(6, 4, 6, 4)
        flt.setHorizontalSpacing(8)
        flt.setVerticalSpacing(2)

        self.filter_mode_combo = QtWidgets.QComboBox()
        self.filter_mode_combo.addItem("Send None", FILTER_MODE_NONE)
        self.filter_mode_combo.addItem("Send All", FILTER_MODE_ALL)
        self.filter_mode_combo.addItem("Selected Objects", FILTER_MODE_SELECTED)
        self.filter_mode_combo.setCurrentIndex(0)
        self.filter_mode_combo.setMinimumWidth(180)
        self.filter_mode_combo.currentIndexChanged.connect(self._sync_filter_from_widgets)

        self.filter_index_spin = QtWidgets.QSpinBox()
        self.filter_index_spin.setRange(-1, 9999)
        self.filter_index_spin.setSpecialValueText("All")
        self.filter_index_spin.setValue(-1)
        self.filter_index_spin.setMaximumWidth(90)
        self.filter_index_spin.valueChanged.connect(self._sync_filter_from_widgets)

        self.filter_clear_btn = QtWidgets.QPushButton("Clear Types")
        self.filter_clear_btn.setAutoDefault(False)
        self.filter_clear_btn.setDefault(False)
        self.filter_clear_btn.clicked.connect(self._clear_filter_types)

        self.filter_type_checks = {}
        filter_checks_widget = QtWidgets.QWidget()
        filter_checks_layout = QtWidgets.QGridLayout(filter_checks_widget)
        filter_checks_layout.setContentsMargins(0, 0, 0, 0)
        filter_checks_layout.setHorizontalSpacing(12)
        filter_checks_layout.setVerticalSpacing(0)
        filter_checks_layout.setColumnStretch(4, 1)
        for idx, (label, type_value) in enumerate(SOURCE_TYPE_OPTIONS):
            chk = QtWidgets.QCheckBox(label)
            chk.toggled.connect(self._sync_filter_from_widgets)
            self.filter_type_checks[type_value] = chk
            row = idx // 4
            col = idx % 4
            filter_checks_layout.addWidget(chk, row, col)

        flt.addWidget(QtWidgets.QLabel("Mode"), 0, 0)
        flt.addWidget(self.filter_mode_combo, 0, 1)
        flt.addWidget(QtWidgets.QLabel("Index"), 0, 2)
        flt.addWidget(self.filter_index_spin, 0, 3)
        flt.addWidget(self.filter_clear_btn, 0, 4)
        flt.addWidget(filter_checks_widget, 0, 5, 2, 1)
        flt.setColumnStretch(1, 1)
        flt.setColumnStretch(5, 3)
        layout.addWidget(self.filter_group)

        self.status_group = QtWidgets.QGroupBox("Log Status")
        status = QtWidgets.QGridLayout(self.status_group)
        status.setContentsMargins(6, 6, 6, 6)
        status.setHorizontalSpacing(4)
        status.setVerticalSpacing(4)

        self.backend_edit = QtWidgets.QLineEdit(str(self.client.backend or ""))
        self.backend_edit.setReadOnly(True)
        self.level_edit = QtWidgets.QLineEdit()
        self.level_edit.setReadOnly(True)
        self.level_text_edit = QtWidgets.QLineEdit()
        self.level_text_edit.setReadOnly(True)
        self.count_edit = QtWidgets.QLineEdit()
        self.count_edit.setReadOnly(True)
        self.drop_count_edit = QtWidgets.QLineEdit()
        self.drop_count_edit.setReadOnly(True)
        self.ctrl_rb_edit = QtWidgets.QLineEdit()
        self.ctrl_rb_edit.setReadOnly(True)
        self.source_type_edit = QtWidgets.QLineEdit()
        self.source_type_edit.setReadOnly(True)
        self.source_index_edit = QtWidgets.QLineEdit()
        self.source_index_edit.setReadOnly(True)
        self.last_msg_edit = QtWidgets.QPlainTextEdit()
        self.last_msg_edit.setReadOnly(True)
        self.last_msg_edit.setMaximumHeight(64)
        self.status_group.setVisible(False)

        status.addWidget(QtWidgets.QLabel("Backend"), 0, 0)
        status.addWidget(self.backend_edit, 0, 1)
        status.addWidget(QtWidgets.QLabel("Level"), 0, 2)
        status.addWidget(self.level_edit, 0, 3)
        status.addWidget(QtWidgets.QLabel("Level Text"), 1, 0)
        status.addWidget(self.level_text_edit, 1, 1)
        status.addWidget(QtWidgets.QLabel("Message Count"), 1, 2)
        status.addWidget(self.count_edit, 1, 3)
        status.addWidget(QtWidgets.QLabel("Dropped Count"), 2, 0)
        status.addWidget(self.drop_count_edit, 2, 1)
        status.addWidget(QtWidgets.QLabel("Control RB"), 2, 2)
        status.addWidget(self.ctrl_rb_edit, 2, 3)
        status.addWidget(QtWidgets.QLabel("Source Type"), 3, 0)
        status.addWidget(self.source_type_edit, 3, 1)
        status.addWidget(QtWidgets.QLabel("Source Index"), 3, 2)
        status.addWidget(self.source_index_edit, 3, 3)
        status.addWidget(QtWidgets.QLabel("Last Message"), 4, 0)
        status.addWidget(self.last_msg_edit, 4, 1, 1, 3)
        layout.addWidget(self.status_group)

        history_group = QtWidgets.QGroupBox("Buffered Log Messages")
        history_layout = QtWidgets.QVBoxLayout(history_group)
        history_layout.setContentsMargins(6, 6, 6, 6)
        history_layout.setSpacing(4)
        history_top = QtWidgets.QHBoxLayout()
        history_top.setSpacing(4)
        trend_btn = QtWidgets.QPushButton("Axis + log DAQ")
        trend_btn.setToolTip("Open live axis signals and logger counters in DAQ; does not reconstruct past samples")
        trend_btn.clicked.connect(self._open_diagnostic_daq)
        history_top.addWidget(trend_btn)
        self.background_log = QtWidgets.QCheckBox("Record while hidden")
        self.background_log.setToolTip("Keep collecting log updates when this tab is hidden; otherwise release monitors and pause reads.")
        self.background_log.toggled.connect(self._sync_live_visibility)
        history_top.addWidget(self.background_log)
        history_top.addStretch(1)
        self.clear_history_btn = QtWidgets.QPushButton("Clear Log")
        self.clear_history_btn.setAutoDefault(False)
        self.clear_history_btn.setDefault(False)
        self.clear_history_btn.clicked.connect(self._clear_history)
        history_top.addWidget(self.clear_history_btn)
        history_layout.addLayout(history_top)
        self.history_list = QtWidgets.QListWidget()
        self.history_list.setAlternatingRowColors(True)
        self.history_list.setSpacing(0)
        self.history_list.setUniformItemSizes(False)
        self.history_list.setWordWrap(False)
        self.history_list.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self.history_list.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.history_list.setStyleSheet(
            "QListWidget { font-size: 11px; } "
            "QListWidget::item { padding-top: 0px; padding-bottom: 0px; margin: 0px; min-height: 16px; }"
        )
        history_layout.addWidget(self.history_list, stretch=1)
        layout.addWidget(history_group, stretch=1)

        self.app_log = QtWidgets.QPlainTextEdit()
        self.app_log.setReadOnly(True)
        self.app_log.setMaximumHeight(110)
        self.app_log.setVisible(False)
        layout.addWidget(self.app_log)

    def _toggle_config_panel(self):
        visible = not self.cfg_group.isVisible()
        self.cfg_group.setVisible(visible)
        self.cfg_toggle_btn.setText("Hide Config" if visible else "Show Config")

    def _toggle_status_panel(self):
        visible = not self.status_group.isVisible()
        self.status_group.setVisible(visible)
        self.status_toggle_btn.setText("Hide Status" if visible else "Show Status")

    def _toggle_app_log_panel(self):
        visible = not self.app_log.isVisible()
        self.app_log.setVisible(visible)
        self.app_log_toggle_btn.setText("Hide App Log" if visible else "Show App Log")

    def _set_timeout(self, value):
        self.client.timeout = float(value)
        if self._monitor_mode:
            self._reconnect_live_updates()

    def _set_poll_ms(self, value):
        if hasattr(self, "_poll_timer"):
            self._poll_timer.setInterval(max(50, int(value or 250)))
        if hasattr(self, '_refresh_timer'):
            self._refresh_timer.setInterval(max(50, int(value or 250)))

    def _set_filter_controls_enabled(self):
        self.filter_group.setEnabled(self._filter_supported)
        selected_mode_data = self.filter_mode_combo.currentData()
        selected_mode = (FILTER_MODE_NONE if selected_mode_data is None else int(selected_mode_data)) == FILTER_MODE_SELECTED
        self.filter_index_spin.setEnabled(self._filter_supported and selected_mode)
        self.filter_clear_btn.setEnabled(self._filter_supported and selected_mode)
        for chk in self.filter_type_checks.values():
            chk.setEnabled(self._filter_supported and selected_mode)

    def _clear_filter_types(self):
        if self._updating_filter_widgets:
            return
        self._updating_filter_widgets = True
        for chk in self.filter_type_checks.values():
            chk.setChecked(False)
        self._updating_filter_widgets = False
        self._log("Cleared selected asyn filter object types")
        self._sync_filter_from_widgets()

    def _detect_filter_support(self):
        try:
            self._get_pv_text("MCU-RTLog-FilterMode-RB")
            self._get_pv_text("MCU-RTLog-FilterMask-RB")
            self._get_pv_text("MCU-RTLog-FilterIndex-RB")
            if not self._filter_supported:
                self._log("Asyn log filter PVs detected")
            self._filter_supported = True
        except Exception as ex:
            self._filter_supported = False
            if not self._filter_missing_logged:
                self._log(f"Asyn log filter PVs unavailable: {ex}")
                self._filter_missing_logged = True
        self._set_filter_controls_enabled()

    def _schedule_monitor_refresh(self):
        if not self._live_running or self._refresh_pending:
            return
        self._refresh_pending = True
        self._refresh_timer.start()

    def _run_scheduled_refresh(self):
        self._refresh_pending = False
        if self._live_running:
            self.refresh_status()

    def _clear_monitors(self):
        self._monitor_generation += 1
        for pv in self._monitor_pvs:
            try:
                if hasattr(pv, "clear_callbacks"):
                    pv.clear_callbacks()
            except Exception:
                pass
            try:
                pv.auto_monitor = False
            except Exception:
                pass
            try:
                if hasattr(pv, "disconnect"):
                    pv.disconnect()
            except Exception:
                pass
        self._monitor_pvs = []

    def _monitor_callback(self, **_kwargs):
        self.monitor_triggered.emit()

    def _setup_monitors(self):
        ep = getattr(self.client, "_epics", None)
        if getattr(self.client, "backend", None) != "pyepics" or ep is None:
            return False
        pv_names = [
            self._pv("MCU-RTLog-Cnt"),
            self._pv("MCU-RTLog-DropCnt"),
            self._pv("MCU-RTLog-Ctrl-RB"),
            self._pv("MCU-RTLog-InfoEna"),
            self._pv("MCU-RTLog-WarnEna"),
            self._pv("MCU-RTLog-ErrEna"),
            self._pv("MCU-RTLog-DbgEna"),
            self._pv("MCU-RTLog-FilterMode-RB"),
            self._pv("MCU-RTLog-FilterMask-RB"),
            self._pv("MCU-RTLog-FilterIndex-RB"),
            self._pv("MCU-RTLog-SrcType"),
            self._pv("MCU-RTLog-SrcIndex"),
        ]
        self._monitor_pvs = []
        generation=self._monitor_generation
        for name in pv_names:
            try:
                pv = ep.PV(name, auto_monitor=True)
                self._monitor_pvs.append(pv)
                if hasattr(pv, "wait_for_connection") and not pv.wait_for_connection(timeout=float(self.client.timeout)):
                    self._log(f"PV monitor failed to connect: {name}")
                    self._clear_monitors()
                    return False
                pv.add_callback(callback=lambda _generation=generation, **kw: self._monitor_callback(**kw) if _generation==self._monitor_generation else None)
            except Exception as ex:
                self._log(f"PV monitor setup failed for {name}: {ex}")
                self._clear_monitors()
                return False
        return True

    def _configure_live_updates(self):
        self._clear_monitors()
        self._refresh_timer.stop()
        self._refresh_pending = False
        self._poll_timer.stop()
        self._live_running = self.isVisible() or self.background_log.isChecked()
        if not self._live_running:
            self._monitor_mode=False
            return
        if self._setup_monitors():
            self._monitor_mode = True
            self._poll_timer.stop()
            self._log("Using pyepics monitors for log updates")
            return
        self._monitor_mode = False
        self._poll_timer.start()
        self._log("Using polling for log updates")

    def _pause_live_updates(self):
        self._live_running=False
        self._poll_timer.stop()
        self._refresh_timer.stop()
        self._refresh_pending=False
        self._clear_monitors()
        self._monitor_mode=False
        self.backend_edit.setText('Paused')

    def _sync_live_visibility(self,*_):
        if self.isVisible() or self.background_log.isChecked():
            if not self._live_running:
                self._configure_live_updates()
                self.refresh_status()
        else:
            self._pause_live_updates()

    def showEvent(self,event):
        super().showEvent(event)
        if hasattr(self,'_poll_timer'):
            QtCore.QTimer.singleShot(0,self._sync_live_visibility)

    def hideEvent(self,event):
        super().hideEvent(event)
        if hasattr(self,'_poll_timer') and not self.background_log.isChecked():
            self._pause_live_updates()

    def _reconnect_live_updates(self):
        self._last_count = None
        self._detect_filter_support()
        self._configure_live_updates()
        self._refresh_axis_pick_combo()
        self.refresh_status()

    def _set_history_limit(self, value):
        self._history_limit = max(10, int(value or 200))
        while self.history_list.count() > self._history_limit:
            self.history_list.takeItem(self.history_list.count() - 1)

    def _clear_history(self):
        self.history_list.clear()
        self._log("Cleared buffered logger message list")

    def _log(self, msg):
        t = datetime.now().strftime("%H:%M:%S")
        self.app_log.appendPlainText(f"[{t}] {msg}")

    def _get_pv_best_effort(self, pv_name, as_string=False):
        try:
            return self.client.get(pv_name, as_string=as_string)
        except Exception:
            return ""

    def _pv(self, suffix):
        return _join_prefix_pv(self.prefix_edit.text().strip() or self.default_prefix or "IOC:ECMC", suffix)

    def _axis_dbg_pv(self):
        axis_id = self._current_axis_id()
        motor_record = self._resolve_motor_record_name(axis_id)
        if motor_record:
            pv_name = f"{motor_record}-DbgPrntEna"

        else:
            pv_name = self._pv(f"Axis{axis_id}-DbgPrntEna")

        return pv_name

    def _resolve_motor_record_name(self, axis_id):
        prefix = self.prefix_edit.text().strip() or self.default_prefix
        if not prefix:
            return ""
        a = str(axis_id or "").strip() or "1"
        axis_pfx = str(
            self._get_pv_best_effort(_join_prefix_pv(prefix, f"MCU-Cfg-AX{a}-Pfx"), as_string=True) or ""
        ).strip().strip('"')
        motor_name = str(
            self._get_pv_best_effort(_join_prefix_pv(prefix, f"MCU-Cfg-AX{a}-Nam"), as_string=True) or ""
        ).strip().strip('"')
        return _combine_motor_record(axis_pfx, motor_name)

    def _sync_axis_combo_to_axis_id(self, axis_id):
        if not hasattr(self, "axis_pick_combo"):
            return
        want = str(axis_id or "").strip()
        if not want:
            return
        idx = self.axis_pick_combo.findData(want, role=QtCore.Qt.UserRole)
        if idx >= 0:
            self._axis_combo_updating = True
            self.axis_pick_combo.setCurrentIndex(idx)
            self._axis_combo_updating = False

    def _discover_axes_from_ioc(self):
        prefix = self.prefix_edit.text().strip() or self.default_prefix
        if not prefix:
            return []
        cur = _normalize_axis_object_id(
            self._get_pv_best_effort(_join_prefix_pv(prefix, "MCU-Cfg-AX-FrstObjId"), as_string=True) or ""
        )
        out = []
        seen = set()
        while cur and cur != "-1":
            axis_id = str(cur).strip()
            if not axis_id or axis_id in seen:
                break
            if not re.fullmatch(r"\d+", axis_id):
                break
            seen.add(axis_id)
            motor_name = str(
                self._get_pv_best_effort(_join_prefix_pv(prefix, f"MCU-Cfg-AX{axis_id}-Nam"), as_string=True) or ""
            ).strip().strip('"')
            out.append({"axis_id": axis_id, "motor_name": motor_name})
            cur = _normalize_axis_object_id(
                self._get_pv_best_effort(_join_prefix_pv(prefix, f"MCU-Cfg-AX{axis_id}-NxtObjId"), as_string=True) or ""
            )
        return out

    def _refresh_axis_pick_combo(self):
        if not hasattr(self, "axis_pick_combo"):
            return
        current_axis = self._current_axis_id()
        self._axis_combo_updating = True
        self.axis_pick_combo.clear()
        axes = self._discover_axes_from_ioc()
        if axes:
            for ax in axes:
                axis_id = str(ax.get("axis_id", "") or "").strip()
                motor_name = str(ax.get("motor_name", "") or "").strip()
                label = f"Axis {axis_id}"
                if motor_name:
                    label += f" | {motor_name}"
                self.axis_pick_combo.addItem(label, axis_id)
        elif current_axis:
            self.axis_pick_combo.addItem(f"Axis {current_axis}", current_axis)
        self._axis_combo_updating = False
        self._sync_axis_combo_to_axis_id(current_axis)

    def _on_axis_combo_activated(self, _index):
        if self._axis_combo_updating:
            return
        axis_id = str(self.axis_pick_combo.currentData(QtCore.Qt.UserRole) or "").strip()
        if not axis_id:
            return
        self.launch_axis_edit.setText(axis_id)
        self._refresh_axis_dbg_state()

    def _get_pv_text(self, suffix):
        return str(self.client.get(self._pv(suffix), as_string=True) or "").strip()

    def _set_level_color(self, level_text):
        level = str(level_text or "").strip().upper()
        color = LEVEL_COLORS.get(level, "#1f2937")
        self.level_edit.setStyleSheet(f"color: {color}; font-weight: 600;")
        self.level_text_edit.setStyleSheet(f"color: {color}; font-weight: 600;")

    def _sync_word_from_checks(self, _checked=False):
        if self._updating_ctrl_widgets:
            return
        word = 0
        if self.info_enable_chk.isChecked():
            word |= 0x1
        if self.warn_enable_chk.isChecked():
            word |= 0x2
        if self.err_enable_chk.isChecked():
            word |= 0x4
        if self.dbg_enable_chk.isChecked():
            word |= 0x8
        try:
            self.client.put(self._pv("MCU-RTLog-Ctrl"), word, wait=True)
            self._log(f"Applied log control word {word}")
            if self._monitor_mode:
                self._schedule_monitor_refresh()
            else:
                self.refresh_status()
        except Exception as ex:
            self._log(f"Failed to write log control word: {ex}")

    def _set_axis_dbg_controls_enabled(self):
        self.axis_dbg_chk.setEnabled(self._axis_dbg_supported)

    def _write_axis_dbg_enabled(self, checked):
        if self._updating_axis_dbg_widgets:
            return
        axis_id = self._current_axis_id()
        target_pv = self._axis_dbg_pv()
        try:
            self.client.put(target_pv, 1 if checked else 0, wait=False)
            if self._monitor_mode:
                self._schedule_monitor_refresh()
            else:
                self.refresh_status()
        except Exception as ex:
            self._axis_dbg_supported = False
            self._set_axis_dbg_controls_enabled()
            if not self._axis_dbg_missing_logged:
                self._log(f"Axis debug PV unavailable for Axis {axis_id}: {ex}")
                self._axis_dbg_missing_logged = True

    def _refresh_axis_dbg_state(self):
        axis_id = self._current_axis_id()
        self._axis_dbg_supported = True
        self._axis_dbg_missing_logged = False
        try:
            axis_dbg_text = self._get_pv_text(f"Axis{axis_id}-DbgPrntEna")
            self._axis_dbg_supported = True
            self._axis_dbg_missing_logged = False
            enabled = _truthy_pv(axis_dbg_text)
            self._updating_axis_dbg_widgets = True
            self.axis_dbg_chk.setChecked(enabled)
            self._updating_axis_dbg_widgets = False
            self._set_axis_dbg_controls_enabled()
            self._last_axis_dbg_state = (axis_id, enabled)
        except Exception as ex:
            self._axis_dbg_supported = False
            self._set_axis_dbg_controls_enabled()
            if not self._axis_dbg_missing_logged:
                self._log(f"Axis debug PV unavailable for Axis {axis_id}: {ex}")
                self._axis_dbg_missing_logged = True

    def _selected_filter_mask(self):
        mask = 0
        for type_value, chk in self.filter_type_checks.items():
            if chk.isChecked():
                mask |= (1 << int(type_value))
        return mask

    def _sync_filter_from_widgets(self, _value=None):
        if self._updating_filter_widgets:
            return
        mode_data = self.filter_mode_combo.currentData()
        mode = FILTER_MODE_NONE if mode_data is None else int(mode_data)
        mask = self._selected_filter_mask()
        index_value = int(self.filter_index_spin.value())
        self._set_filter_controls_enabled()
        if not self._filter_supported:
            self._log("Asyn filter change ignored: filter PVs unavailable")
            return
        selected_labels = _mask_labels(mask)
        mode_label = _filter_mode_label(mode)
        details = f"mode={mode_label}, index={'All' if index_value < 0 else index_value}"
        if mode == FILTER_MODE_SELECTED:
            details += f", types={', '.join(selected_labels) if selected_labels else 'none'}"
        self._log(f"Applying asyn log filter: {details}")
        try:
            self.client.put(self._pv("MCU-RTLog-FilterMode"), mode, wait=False)
            self.client.put(self._pv("MCU-RTLog-FilterMask"), mask, wait=False)
            self.client.put(self._pv("MCU-RTLog-FilterIndex"), index_value, wait=False)
            if self._monitor_mode:
                self._schedule_monitor_refresh()
            else:
                self.refresh_status()
        except Exception as ex:
            self._filter_supported = False
            self._set_filter_controls_enabled()
            if not self._filter_missing_logged:
                self._log(f"Asyn log filter PVs unavailable: {ex}")
                self._filter_missing_logged = True

    def _append_history_item(self, text, level_text="INFO", synthetic=False):
        stamp = datetime.now().strftime("%H:%M:%S")
        prefix = f"[{stamp}]"
        level = str(level_text or "INFO").strip().upper() or "INFO"
        compact_text = _compact_log_text(text, fallback_level=level)
        line = f"{prefix} {compact_text}" if not synthetic else f"{prefix} {text}"
        item = QtWidgets.QListWidgetItem(line)
        color = "#6b7280" if synthetic else LEVEL_COLORS.get(level, "#1f2937")
        item.setForeground(QtGui.QBrush(QtGui.QColor(color)))
        if level == "ERROR" and not synthetic:
            font = item.font()
            font.setBold(True)
            item.setFont(font)
        self.history_list.insertItem(0, item)
        while self.history_list.count() > self._history_limit:
            self.history_list.takeItem(self.history_list.count() - 1)

    def _refresh_control_state(self, ctrl_rb_text, info_text, warn_text, err_text, dbg_text):
        self._updating_ctrl_widgets = True
        ctrl_rb = _parse_int(ctrl_rb_text, default=0)
        self.ctrl_rb_edit.setText(str(ctrl_rb_text))
        self.info_enable_chk.setChecked(_truthy_pv(info_text))
        self.warn_enable_chk.setChecked(_truthy_pv(warn_text))
        self.err_enable_chk.setChecked(_truthy_pv(err_text))
        self.dbg_enable_chk.setChecked(_truthy_pv(dbg_text))
        self._updating_ctrl_widgets = False

    def _refresh_filter_state(self, mode_text, mask_text, index_text):
        if not self._filter_supported:
            self.filter_group.setEnabled(False)
            return
        self._updating_filter_widgets = True
        mode_value = _parse_int(mode_text, default=FILTER_MODE_NONE)
        mask_value = _parse_int(mask_text, default=0)
        index_value = _parse_int(index_text, default=-1)
        combo_index = self.filter_mode_combo.findData(mode_value)
        if combo_index >= 0:
            self.filter_mode_combo.setCurrentIndex(combo_index)
        self.filter_index_spin.setValue(index_value)
        for type_value, chk in self.filter_type_checks.items():
            chk.setChecked((mask_value & (1 << int(type_value))) != 0)
        self._updating_filter_widgets = False
        self._set_filter_controls_enabled()

        state = (mode_value, mask_value, index_value)
        if state != self._last_filter_rb_state:
            mode_label = _filter_mode_label(mode_value)
            selected_labels = _mask_labels(mask_value)
            details = f"mode={mode_label}, index={'All' if index_value < 0 else index_value}"
            if mode_value == FILTER_MODE_SELECTED:
                details += f", types={', '.join(selected_labels) if selected_labels else 'none'}"
            self._log(f"Asyn log filter readback: {details}")
            self._last_filter_rb_state = state

    def _read_optional_text(self, suffix, default=""):
        try:
            return self._get_pv_text(suffix)
        except Exception:
            return default

    def refresh_status(self):
        if not self.isVisible() and not self.background_log.isChecked():
            return
        try:
            level = self._get_pv_text("MCU-RTLog-Level")
            level_text = self._get_pv_text("MCU-RTLog-LevelTxt")
            msg = _decode_waveform_text(self.client.get(self._pv("MCU-RTLog-Msg"), as_string=True))
            count = _parse_int(self._get_pv_text("MCU-RTLog-Cnt"), default=0)
            drop_count = self._get_pv_text("MCU-RTLog-DropCnt")
            ctrl_rb = self._get_pv_text("MCU-RTLog-Ctrl-RB")
            info_ena = self._get_pv_text("MCU-RTLog-InfoEna")
            warn_ena = self._get_pv_text("MCU-RTLog-WarnEna")
            err_ena = self._get_pv_text("MCU-RTLog-ErrEna")
            dbg_ena = self._get_pv_text("MCU-RTLog-DbgEna")
        except Exception as ex:
            self._log(f"Failed to read log PVs: {ex}")
            return

        filter_mode_rb = self._read_optional_text("MCU-RTLog-FilterMode-RB", "0")
        filter_mask_rb = self._read_optional_text("MCU-RTLog-FilterMask-RB", "0")
        filter_index_rb = self._read_optional_text("MCU-RTLog-FilterIndex-RB", "-1")
        source_type_rb = self._read_optional_text("MCU-RTLog-SrcType", "")
        source_index_rb = self._read_optional_text("MCU-RTLog-SrcIndex", "")

        backend_label = str(self.client.backend or "")
        if backend_label:
            mode_text = "monitor" if self._monitor_mode else "poll"
            backend_label = f"{backend_label} ({mode_text})"
        self.backend_edit.setText(backend_label)
        self.level_edit.setText(level)
        self.level_text_edit.setText(level_text)
        self._set_level_color(level_text or level)
        self.count_edit.setText(str(count))
        self.drop_count_edit.setText(drop_count)
        self.last_msg_edit.setPlainText(msg)
        self.ctrl_rb_edit.setText(str(ctrl_rb))
        source_type_value = _parse_int(source_type_rb, default=-1)
        self.source_type_edit.setText(SOURCE_TYPE_LABELS.get(source_type_value, str(source_type_rb or "")))
        self.source_index_edit.setText(str(source_index_rb))
        self._refresh_control_state(ctrl_rb, info_ena, warn_ena, err_ena, dbg_ena)
        self._refresh_filter_state(filter_mode_rb, filter_mask_rb, filter_index_rb)
        self.setWindowTitle(f"{self._base_title} [{self.prefix_edit.text().strip() or self.default_prefix or 'IOC:ECMC'}]")

        if self._last_count is None:
            self._last_count = count
            if count > 0 and msg:
                self._append_history_item(msg, level_text or level)
            return
        if count == self._last_count:
            return
        delta = max(1, count - int(self._last_count))
        if delta > 1:
            self._append_history_item(
                f"{delta - 1} message(s) elapsed between updates; latest message shown below",
                synthetic=True,
            )
        if msg:
            self._append_history_item(msg, level_text or level)
        self._last_count = count

    def _reset_open_app_combo(self):
        self.open_app_combo.blockSignals(True)
        self.open_app_combo.setCurrentIndex(0)
        self.open_app_combo.blockSignals(False)

    def _on_open_app_selected(self, index):
        action = str(self.open_app_combo.itemData(index) or "")
        try:
            if action == "rtlog":
                self._open_rtlog_window()
            elif action == "stream":
                self._open_stream_window()
            elif action == "axis":
                self._open_axis_window()
            elif action == "controller":
                self._open_controller_window()
            elif action == "motion":
                self._open_motion_window()
            elif action == "iso230":
                self._open_iso230_window()
            elif action == "daq":
                self._open_daq_window()
            elif action == "caqtdm_main":
                self._open_caqtdm_main_panel()
        finally:
            self._reset_open_app_combo()

    def _current_prefix(self):
        return self.prefix_edit.text().strip() or self.default_prefix or "IOC:ECMC"

    def _current_axis_id(self):
        axis_id = self.launch_axis_edit.text().strip()
        if axis_id:
            return axis_id
        if hasattr(self, "axis_pick_combo"):
            axis_id = str(self.axis_pick_combo.currentData(QtCore.Qt.UserRole) or "").strip()
            if axis_id:
                return axis_id
        return "1"

    def _open_script(self, script_name, label, args=None):
        script = Path(__file__).resolve().parent.parent.joinpath(script_name)
        if not script.exists():
            self._log(f"Launcher not found: {script.name}")
            return False
        cmd = ["bash", str(script)] + [str(a) for a in (args or [])]
        try:
            subprocess.Popen(
                cmd,
                cwd=str(script.parent),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self._log(f"Started {label} window")
            return True
        except Exception as ex:
            self._log(f"Failed to start {label} window: {ex}")
            return False

    def _open_rtlog_window(self):
        self._open_script("start_rtlog.sh", "ecmc log", [self._current_prefix()])

    def _open_stream_window(self):
        self._open_script("start.sh", "stream", [self._current_prefix()])

    def _open_diagnostic_daq(self):
        from ecmc_diagnostic_presets import axis_diagnostic_pvs
        from ecmc_daq_qt import DaqWindow
        prefix = self._current_prefix()
        base = self._resolve_motor_record_name(self._current_axis_id())
        counters = [self._pv(suffix) for suffix in
                    ("MCU-RTLog-Cnt", "MCU-RTLog-DropCnt", "MCU-RTLog-Level")]
        pvs = axis_diagnostic_pvs(base, "controller", extra=counters)
        window = DaqWindow(default_prefix=prefix, initial_pvs=pvs)
        window.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
        self._daq_windows.append(window)
        window.destroyed.connect(lambda *_: self._daq_windows.remove(window) if window in self._daq_windows else None)
        window.show()

    def _open_daq_window(self):
        self._open_script("start_daq.sh", "DAQ", [self._current_prefix()])

    def _open_axis_window(self):
        self._open_script("start_axis.sh", "axis", [self._current_prefix(), self._current_axis_id()])

    def _open_controller_window(self):
        self._open_script("start_cntrl.sh", "controller", [self._current_prefix(), self._current_axis_id()])

    def _open_motion_window(self):
        self._open_script("start_mtn.sh", "motion", [self._current_prefix(), self._current_axis_id()])

    def _open_iso230_window(self):
        self._open_script("start_iso230.sh", "ISO230", [self._current_prefix(), self._current_axis_id()])

    def _open_caqtdm_main_panel(self):
        macro = f"IOC={self._current_prefix()}"
        try:
            launch_caqtdm('ecmcMain.ui', macro)
            self._log(f"Started caQtDM main panel ({macro})")
        except Exception as ex:
            self._log(f"Failed to start caQtDM main panel: {ex}")

    def closeEvent(self, event):
        self._live_running=False
        self.background_log.blockSignals(True)
        self.background_log.setChecked(False)
        self.background_log.blockSignals(False)
        if self._filter_supported:
            try:
                self.client.put(self._pv("MCU-RTLog-FilterMode"), FILTER_MODE_NONE, wait=False)
                self._log("Set asyn log filter to Send None on close")
            except Exception as ex:
                self._log(f"Failed to set asyn log filter to Send None on close: {ex}")
        try:
            self._poll_timer.stop()
        except Exception:
            pass
        try:
            self._refresh_timer.stop()
        except Exception:
            pass
        self._clear_monitors()
        super().closeEvent(event)


def main():
    ap = argparse.ArgumentParser(description="Qt app for ecmc log status and message history")
    ap.add_argument("--prefix", default="", help="IOC prefix (e.g. IOC:ECMC)")
    ap.add_argument("--timeout", type=float, default=2.0, help="EPICS timeout [s]")
    ap.add_argument("--poll-ms", type=int, default=250, help="Logger poll interval [ms]")
    ap.add_argument("--history-limit", type=int, default=200, help="Max number of buffered messages")
    ap.add_argument("--axis-id", default="1", help="Launch-axis helper for opening axis-based apps")
    args = ap.parse_args()

    app = QtWidgets.QApplication(sys.argv)
    w = RtLogWindow(
        prefix=args.prefix,
        timeout=args.timeout,
        poll_ms=args.poll_ms,
        history_limit=args.history_limit,
        launch_axis_id=args.axis_id,
    )
    w.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
