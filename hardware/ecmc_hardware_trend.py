"""Modeless, read-only CA trend using the controller tuning plot widget."""
import time
import math
from collections import deque
from bisect import bisect_right
from threading import Lock
from ecmc_acquisition import bounded_series, export_event_csv
from qt_compat import QtCore, QtGui, QtWidgets
from ecmc_compact_layout import (configure_compact_signal_table, compact_signal_axis_selector,
                                 resize_compact_signal_table)
from ecmc_tuning_qt import Trend
from ecmc_trend_hold import held_points
from ecmc_native_motion import numeric_readback


class HardwareTrendWindow(QtWidgets.QDialog):
    def __init__(self, pvs, parent=None, demo_value=None):
        super().__init__(parent)
        self.setWindowTitle("PV trend — " + (pvs[0] if len(pvs) == 1 else "Hardware"))
        self._demo_value = demo_value
        self._tuning = None
        self._axis_key = None
        if demo_value is not None:
            self.setWindowTitle(self.windowTitle() + ' [DEMO]')
        self.setModal(False)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.resize(760, 340)
        self._subscriptions = {}
        self._tokens = {}
        self._providers = {}
        self._colors = {}
        self._visible = {}
        self._axes = {}
        self._plot_numbers = {}
        self._color_index = 0
        self._independent = {}
        self._initial_pvs = list(dict.fromkeys(pvs))
        self._closed = False
        self._latest = {}
        self._lock = Lock()
        self._pending = deque(maxlen=200000)
        self._dropped = 0
        self._counts = {}
        self._rate_at = time.monotonic()
        self._rate = {}
        self._pvs = []
        self._rt_keys=set()
        self._rt_session={}
        self._rt_origin=None
        self._rt_last={}
        self._rt_rate=0.
        self._rt_active=False
        self._rt_status=''
        self._rt_error=''
        self._rt_clear_after=-math.inf
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(5)
        self._trend_page = QtWidgets.QWidget(self)
        outer = layout
        self._pages = QtWidgets.QTabWidget(self)
        outer.addWidget(self._pages)
        self._pages.addTab(self._trend_page, "Trend")
        self._pages.tabBar().hide()
        self._fast_capture = None
        if demo_value is None:
            from ecmc_fast_capture_qt import FastCapturePanel
            self._fast_capture = FastCapturePanel(self)
            self._fast_capture.mixed_live=True
            self._fast_capture.capture_started.connect(self._rt_started)
            self._fast_capture.capture_data.connect(self._rt_data)
            self._fast_capture.capture_finished.connect(self._rt_finished)
            self._fast_capture.capture_failed.connect(self._rt_failed)
            self._fast_capture.add_to_trend.connect(self._add_rt_to_trend)
            if pvs and ":" in pvs[0]:
                self._fast_capture.prefix.setText(pvs[0].split(":",1)[0])
            self._pages.addTab(self._fast_capture, "RT trend")
            self._pages.tabBar().show()
        layout = QtWidgets.QVBoxLayout(self._trend_page)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(3)
        note = QtWidgets.QLabel('EPICS PV-based trend · RT signals can be added from RT trend.')
        note.setWordWrap(True)
        layout.addWidget(note)
        controls = QtWidgets.QHBoxLayout()
        controls.setSpacing(3)
        controls.addWidget(QtWidgets.QLabel("History [s]"))
        history = QtWidgets.QSpinBox()
        history.setRange(1, 120)
        history.setValue(15)
        controls.addWidget(history)
        freeze = QtWidgets.QCheckBox("Freeze")
        controls.addWidget(freeze)
        reset_zoom = QtWidgets.QPushButton("Reset zoom")
        reset_zoom.setToolTip("Restore history window and configured Y-axis scaling for all plots")
        reset_zoom.clicked.connect(self._reset_zoom)
        controls.addWidget(reset_zoom)
        clear = QtWidgets.QPushButton("Clear")
        controls.addWidget(clear)
        export = QtWidgets.QPushButton("Export CSV")
        export.clicked.connect(self._export)
        controls.addWidget(export)
        analyze=QtWidgets.QPushButton("Analyze in DAQ")
        analyze.setToolTip("Analyze buffered numeric PV samples without acquiring again")
        analyze.clicked.connect(self._analyze_daq)
        controls.addWidget(analyze)
        self._daq_windows=[]
        self.motion_button = QtWidgets.QToolButton(self)
        self.motion_button.setText('Motion…')
        self.motion_button.setToolTip('Open compact axis motion controls')
        self.motion_button.clicked.connect(self.show_motion)
        self.motion_button.hide()
        controls.addWidget(self.motion_button)
        controls.addStretch(1)
        layout.addLayout(controls)
        self.trend = Trend([])
        self.trend.samples = {}
        self.trend.sample_hold = True
        self.trend.include_zero = False
        self.trend.axis_precision = 12
        self.trend.show_legend = False
        self.trend2 = Trend([])
        self.trend2.samples = self.trend.samples
        self.trend2.sampled_keys = self.trend.sampled_keys
        self.trend2.sample_hold = True
        self.trend2.include_zero = False
        self.trend2.axis_precision = 12
        self.trend2.show_legend = False
        self.second_plot = QtWidgets.QCheckBox('Plot 2')
        controls.insertWidget(controls.count()-1, self.second_plot)
        self.second_plot.toggled.connect(self._rebuild_plots)
        scale_row = QtWidgets.QHBoxLayout()
        scale_row.setSpacing(3)
        scale_row.addWidget(QtWidgets.QLabel("P1 left"))
        self.scale_mode = QtWidgets.QComboBox()
        self.scale_mode.addItems(["Auto", "Include zero", "Manual"])
        scale_row.addWidget(self.scale_mode)
        self.y_min = QtWidgets.QLineEdit("0")
        self.y_max = QtWidgets.QLineEdit("1")
        for label, edit in (("Min", self.y_min), ("Max", self.y_max)):
            scale_row.addWidget(QtWidgets.QLabel(label))
            edit.setMaximumWidth(78)
            edit.setEnabled(False)
            scale_row.addWidget(edit)
        self.apply_scale = QtWidgets.QPushButton("Apply")
        self.apply_scale.setEnabled(False)
        scale_row.addWidget(self.apply_scale)
        layout.addLayout(scale_row)
        self.scale_mode.currentIndexChanged.connect(self._scale_changed)
        self.apply_scale.clicked.connect(self._apply_manual)
        self.y_min.returnPressed.connect(self._apply_manual)
        self.y_max.returnPressed.connect(self._apply_manual)
        self.independent_check = QtWidgets.QCheckBox("Independent axes")
        self.independent_check.toggled.connect(self._rebuild_plots)
        controls.insertWidget(controls.count()-1, self.independent_check)
        self.right_controls = QtWidgets.QWidget()
        right_row = QtWidgets.QHBoxLayout(self.right_controls)
        right_row.setContentsMargins(0, 0, 0, 0)
        right_row.setSpacing(3)
        right_row.addWidget(QtWidgets.QLabel("P1 right"))
        self.right_mode = QtWidgets.QComboBox()
        self.right_mode.addItems(["Auto", "Include zero", "Manual"])
        right_row.addWidget(self.right_mode)
        self.right_min = QtWidgets.QLineEdit("0")
        self.right_max = QtWidgets.QLineEdit("1")
        for label, edit in (("Min", self.right_min), ("Max", self.right_max)):
            right_row.addWidget(QtWidgets.QLabel(label))
            edit.setMaximumWidth(78)
            edit.setEnabled(False)
            right_row.addWidget(edit)
        self.right_apply = QtWidgets.QPushButton("Apply")
        self.right_apply.setEnabled(False)
        right_row.addWidget(self.right_apply)
        self.right_mode.currentIndexChanged.connect(self._right_scale)
        self.right_apply.clicked.connect(self._apply_right)
        self.right_min.returnPressed.connect(self._apply_right)
        self.right_max.returnPressed.connect(self._apply_right)
        self.right_controls.hide()
        scale_row.addWidget(self.right_controls)
        scale_row.addStretch(1)
        self.plot2_controls = QtWidgets.QWidget()
        plot2_row = QtWidgets.QHBoxLayout(self.plot2_controls)
        plot2_row.setContentsMargins(0,0,0,0)
        plot2_row.setSpacing(3)
        self._plot2_scale = {}
        for side in ("Left","Right"):
            plot2_row.addWidget(QtWidgets.QLabel("P2 " + side.lower()))
            mode = QtWidgets.QComboBox()
            mode.addItems(["Auto","Include zero","Manual"])
            lo, hi = QtWidgets.QLineEdit("0"), QtWidgets.QLineEdit("1")
            apply = QtWidgets.QPushButton("Apply")
            plot2_row.addWidget(mode)
            for label, edit in (("Min",lo),("Max",hi)):
                plot2_row.addWidget(QtWidgets.QLabel(label))
                edit.setMaximumWidth(78)
                edit.setEnabled(False)
                plot2_row.addWidget(edit)
            apply.setEnabled(False)
            plot2_row.addWidget(apply)
            self._plot2_scale[side]=(mode,lo,hi,apply)
            mode.currentIndexChanged.connect(lambda _,side=side:self._scale_plot2(side,True))
            apply.clicked.connect(lambda _,side=side:self._scale_plot2(side))
            lo.returnPressed.connect(lambda side=side:self._scale_plot2(side))
            hi.returnPressed.connect(lambda side=side:self._scale_plot2(side))
        plot2_row.addStretch(1)
        self.plot2_controls.hide()
        layout.addWidget(self.plot2_controls)
        self.plot_area = QtWidgets.QScrollArea()
        self.plot_area.setWidgetResizable(True)
        self.plot_root = QtWidgets.QWidget()
        self.plot_layout = QtWidgets.QVBoxLayout(self.plot_root)
        self.plot_layout.setContentsMargins(0, 0, 0, 0)
        self.plot_layout.setSpacing(4)
        self.trend.setMinimumHeight(230)
        self.plot_area.setMinimumHeight(250)
        self.plot_area.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self.plot_layout.addWidget(self.trend, 1)
        self.plot_layout.addWidget(self.trend2, 1)
        self.trend2.hide()
        self.plot_area.setWidget(self.plot_root)
        layout.addWidget(self.plot_area, 1)
        self.curves = QtWidgets.QTableWidget(0, 5)
        configure_compact_signal_table(self.curves)
        self.curves.setHorizontalHeaderLabels(["Signal (RT = sampler)", "Color", "Value", "Samples/s", "Plot / axis"])
        self.curves.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.curves.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.curves.horizontalHeader().setStretchLastSection(False)
        self.curves.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.curves.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.curves.itemChanged.connect(self._visibility_changed)
        self.curves.cellDoubleClicked.connect(self._color_clicked)
        layout.addWidget(self.curves)
        manage = QtWidgets.QHBoxLayout()
        add = QtWidgets.QPushButton("Add PV")
        add.clicked.connect(self._add_dialog)
        remove = QtWidgets.QPushButton("Remove selected")
        remove.clicked.connect(self._remove_selected)
        manage.addWidget(add)
        manage.addWidget(remove)
        if self._fast_capture is not None:
            rt_settings=QtWidgets.QPushButton('RT signals…')
            rt_settings.setToolTip('Configure RT sources and acquisition settings')
            rt_settings.clicked.connect(lambda: self._pages.setCurrentWidget(self._fast_capture))
            manage.addWidget(rt_settings)
            self.rt_start=QtWidgets.QPushButton('Start RT')
            self.rt_stop=QtWidgets.QPushButton('Stop RT')
            self.rt_stop.setEnabled(False)
            self.rt_start.clicked.connect(self._fast_capture._start)
            self.rt_stop.clicked.connect(self._fast_capture._stop)
            manage.addWidget(self.rt_start)
            manage.addWidget(self.rt_stop)
            self._fast_capture.mode.currentIndexChanged.connect(self._rt_controls)
            self._rt_controls()
        manage.addStretch(1)
        layout.addLayout(manage)
        self.status = QtWidgets.QLabel("Connecting…")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        history.valueChanged.connect(self._history)
        freeze.toggled.connect(self._freeze)
        clear.clicked.connect(self._clear)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._tick)
        self.resize(900, 660)
        for name in self._initial_pvs:
            self.add_pv(name, demo_value)
        self.timer.start()

    def attach_tuning(self, factory, expanded=False):
        """One modeless window; reuse the established tuning widget and engine."""
        if self._tuning is None:
            self._tuning = factory(self)
            self.motion_button.show()
            if self._fast_capture is not None:
                panel=self._fast_capture
                panel.motion_button.setToolTip('Open motion controls for '+self._tuning.base)
                panel.motion_button.clicked.connect(self.show_motion)
                # Keep the target fixed to the originating axis. Do not allow
                # this shortcut to imply motion on a different capture IOC.
                bound_prefix=panel.prefix.text().strip().rstrip(':')
                def update_motion_shortcut(*_):
                    panel.motion_button.setVisible(bool(bound_prefix) and
                        panel.prefix.text().strip().rstrip(':')==bound_prefix)
                panel.prefix.textChanged.connect(update_motion_shortcut)
                update_motion_shortcut()
            from ecmc_excitation_preview import ExcitationPreview
            self._excitation = ExcitationPreview(self,
                prefix=bound_prefix if self._fast_capture is not None else '',
                axis=panel._source_axis if self._fast_capture is not None else 1,
                base=self._tuning.base,
                writes_allowed=lambda: not self._tuning.demo and self._tuning.writes_allowed(),
                read_config=self._tuning.read_config, read_lag=self._tuning.read_lag)
            self._pages.addTab(self._excitation, "Excitation")
            from ecmc_excitation_analysis import ExcitationAnalysis
            self._analysis = ExcitationAnalysis(self)
            self._analysis.controller_button.show()
            self._analysis.controller_button.clicked.connect(self._open_excitation_controller)
            prepare=QtWidgets.QPushButton('Prepare notch filter…')
            prepare.setToolTip('Review and stage a filter without applying or enabling it.')
            prepare.clicked.connect(self._prepare_excitation_notch)
            self._analysis.layout().addWidget(prepare)
            self._excitation.session_started.connect(self._analysis.begin_session)
            self._excitation.session_finished.connect(self._analysis.end_session)
            self._excitation.session_finished.connect(self._show_completed_analysis)
            self._excitation.analysis_result.connect(self._analysis.add_result)
            self._pages.addTab(self._analysis, "Analysis")
            self._pages.tabBar().show()
        if expanded:
            self.show_motion()
        self.setWindowTitle("Motion Analysis & Tuning — " + self._tuning.base)

    def _show_completed_analysis(self, metadata):
        if metadata.get("status")=="complete" and self._analysis.rows:
            self._pages.setCurrentWidget(self._analysis)

    def _prepare_excitation_notch(self):
        from autotune.notch import notch_candidate, response_features
        session=self._analysis.session
        if str(session.get('axis'))!=str(self._excitation.axis) or str(session.get('prefix','')).rstrip(':')!=self._excitation.prefix.rstrip(':'):
            QtWidgets.QMessageBox.warning(self,'Prepare notch','Measurement IOC/axis is unknown or differs from the live axis. Review and enter parameters manually.')
            return
        candidate=notch_candidate(self._analysis.rows,min_quality=.95)
        features=response_features(self._analysis.rows)
        peak=candidate['frequency'] if candidate else (features or {}).get('peak')
        if peak is None:
            QtWidgets.QMessageBox.information(self,'Prepare notch','No resolved response peak. Enter filter parameters manually in controller tuning.')
            return
        dialog=QtWidgets.QDialog(self)
        dialog.setWindowTitle('Prepare notch filter')
        form=QtWidgets.QFormLayout(dialog)
        note=QtWidgets.QLabel('Candidate from fit; verify before applying.' if candidate else 'Preliminary peak only; fit quality insufficient for automatic recommendation. Choose filter Q manually.')
        note.setWordWrap(True)
        form.addRow(note)
        frequency=QtWidgets.QDoubleSpinBox(); frequency.setRange(.001,100000); frequency.setDecimals(3); frequency.setValue(peak)
        q=QtWidgets.QDoubleSpinBox(); q.setRange(.01,1000); q.setDecimals(3); q.setValue(candidate['q'] if candidate else 5)
        form.addRow('Center frequency [Hz]',frequency)
        form.addRow('Filter Q (trial value)' if not candidate else 'Filter Q',q)
        stage=QtWidgets.QPushButton('Stage in controller (no write)')
        stage.clicked.connect(dialog.accept)
        form.addRow(stage)
        if not dialog.exec(): return
        window=self._open_excitation_controller()
        if window is None: return
        if window.axis_all_edit.text().strip()!=str(self._excitation.axis) or window.cmd_pv.text().strip()!=self._excitation.prefix.strip().rstrip(':')+':MCU-Cmd.AOUT':
            QtWidgets.QMessageBox.warning(self,'Prepare notch','Controller axis or IOC differs from excitation context. Select the original axis first.')
            return
        window.stage_notch(frequency.value(),q.value())

    def _open_excitation_controller(self):
        prefix=self._excitation.prefix.strip().rstrip(":")
        if not prefix or self._tuning.demo:
            QtWidgets.QMessageBox.information(self,"Controller","Live IOC context required.")
            return
        window=getattr(self,"_excitation_controller",None)
        if window is None:
            from pathlib import Path
            from ecmc_cntrl_qt import CntrlWindow
            root=Path(__file__).resolve().parent.parent
            try:
                window=CntrlWindow(catalog_path=str(root/"ecmc_commands_cntrl.json"),
                    default_cmd_pv=prefix+":MCU-Cmd.AOUT",default_qry_pv=prefix+":MCU-Cmd.AINP",
                    timeout=2.0,default_axis_id=str(self._excitation.axis),title_prefix=prefix,
                    error_db_path=str(root/"ecmc_error_codes.json"),axis_id_was_provided=True)
            except Exception as ex:
                QtWidgets.QMessageBox.warning(self,"Controller",str(ex))
                return
            self._excitation_controller=window
        window.show()
        window.raise_()
        window.activateWindow()
        return window

    def show_motion(self):
        if self._tuning is not None and not self._closed:
            self._tuning.show()
            self._tuning.raise_()
            self._tuning.activateWindow()

    def add_pv(self, name, demo_value=None, rt=False):
        name = str(name).strip()
        if not name or name in self._pvs or self._closed:
            return False
        if rt and self._demo_value is not None:
            return False
        if self._demo_value is not None and demo_value is None:
            demo_value = self._demo_value
        if self._demo_value is None and demo_value is not None:
            return False
        token = object()
        with self._lock:
            self._tokens[name] = token
        self._pvs.append(name)
        self.trend.samples[name] = deque(maxlen=200000)
        if self.trend.frozen is not None:
            self.trend.frozen[1][name] = []
        palette = ("#287bc0", "#d06d22", "#a64070", "#26804b", "#7258bb", "#95732b")
        self._colors[name] = palette[self._color_index % len(palette)]
        self._color_index += 1
        self._visible[name] = True
        self._axes[name] = 'Right' if rt and name.endswith(('.actvel','.setvel')) else 'Left'
        self._plot_numbers[name] = 1
        if rt:
            self._rt_keys.add(name)
            self.trend.sampled_keys.add(name)
        elif demo_value is not None:
            self._providers[name] = demo_value
        else:
            try:
                from ecmc_pv_subscriptions import shared_subscriptions
                def callback(pvname=None, value=None, severity=None, **kw):
                    self._enqueue(name, numeric_readback(value, severity), token)
                def connection(pvname=None, conn=None, **kw):
                    if not conn:
                        self._enqueue(name, None, token)
                self._subscriptions[name] = shared_subscriptions.acquire(name, callback=callback,
                                                     connection_callback=connection)
            except Exception as ex:
                self.status.setText(f"{name}: CA monitor unavailable: {ex}")
        self._refresh_table()
        self._rebuild_plots()
        return True

    def _rt_controls(self,*_):
        if self._fast_capture is None:
            return
        self.rt_start.setEnabled(not self._rt_active and self._fast_capture.mode.currentData()=='live')
        self.rt_stop.setEnabled(self._rt_active)

    def _rt_started(self,prefix,sources,mode):
        self._rt_active=True
        self._rt_error=''
        self._rt_session={}
        self._rt_origin=None
        self._rt_last={}
        self._rt_rate=0.
        self._rt_clear_after=-math.inf
        self._rt_controls()
        if mode!='live':
            self._rt_status='Legacy capture running in RT trend'
            return
        self._rt_status='RT: connecting'
        for source in sources:
            key='RT '+prefix.rstrip(':')+':'+source
            self._rt_session[source]=key

    def _add_rt_to_trend(self,source):
        # Session mapping is immutable even if the user edits the IOC field later.
        key=self._rt_session.get(source)
        if key is None:
            return False
        if key in self._rt_keys:
            return True
        if not self.add_pv(key,rt=True):
            return False
        self._rt_last.pop(source,None)
        # Backfill the existing RT capture history using the same time origin.
        if self._rt_origin is not None and self._fast_capture is not None:
            self._rt_data({source:self._fast_capture.series.get(source,())},{},backfill=True)
        return True

    def _rt_data(self,series,info,backfill=False):
        if not self._rt_session or (not self._rt_active and not backfill):
            return
        end=max((rows[-1][0] for rows in series.values() if rows),default=None)
        if end is None:
            return
        if self._rt_origin is None:
            # Anchor once per session, not on each block. Delivery latency
            # is unknown; spacing and cross-channel phase remain exact.
            self._rt_origin=time.monotonic()-end
            # Prevent a restarted session from overlapping retained history.
            # The offset is common to every RT signal.
            latest=max((self.trend.samples[k][-1][0] for k in self._rt_session.values()
                        if k in self.trend.samples and self.trend.samples[k]),default=-math.inf)
            first=min(rows[0][0] for rows in series.values() if rows)
            self._rt_origin=max(self._rt_origin,latest-first+1e-6)
        rate=info.get('rate',self._rt_rate)
        if rate>0:
            self._rt_rate=rate
        for source,key in self._rt_session.items():
            if key not in self._rt_keys or source not in series:
                continue
            previous=self._rt_last.get(source)
            rows=series.get(source,())
            offset=bisect_right(rows,(previous,math.inf)) if previous is not None else 0
            for stamp,value in rows[offset:]:
                absolute=self._rt_origin+stamp
                if absolute<=self._rt_clear_after:
                    previous=stamp
                    continue
                if self.trend.samples[key]:
                    last=self.trend.samples[key][-1][0]
                    if previous is None or (self._rt_rate>0 and stamp-previous>1.5/self._rt_rate):
                        self.trend.append(key,(last+absolute)/2,None)
                self.trend.append(key,absolute,value)
                previous=stamp
                self._latest[key]=value
                self._counts[key]=self._counts.get(key,0)+1
            if previous is not None:
                self._rt_last[source]=previous
        if info:
            self._rt_status=f"RT {self._rt_rate:g} Hz | dropped {info.get('dropped',0)} | missing {info.get('missing',0)} | approximate EPICS/RT alignment"

    def _rt_failed(self,message):
        self._rt_error=message
        self._rt_status='RT error: '+message

    def _rt_finished(self):
        self._rt_active=False
        self._rt_controls()
        if self._rt_error:
            self._rt_status='RT error: '+self._rt_error
        elif self._rt_session:
            self._rt_status='RT stopped | '+self._rt_status
        else:
            self._rt_status='Legacy capture finished'

    def _add_dialog(self):
        name, ok = QtWidgets.QInputDialog.getText(self, "Add PV", "Full PV name:")
        if ok and name.strip():
            self.add_pv(name.strip())

    def _remove_selected(self):
        names = [self._pvs[i.row()] for i in self.curves.selectionModel().selectedRows()]
        for name in names:
            with self._lock:
                self._tokens.pop(name, None)
            pv = self._subscriptions.pop(name, None)
            if pv is not None:
                try:
                    pv.clear_callbacks()
                    pv.disconnect()
                except Exception:
                    pass
            self._pvs.remove(name)
            self._rt_keys.discard(name)
            for source,key in self._rt_session.items():
                if key==name:
                    self._rt_last.pop(source,None)
            self.trend.sampled_keys.discard(name)
            self.trend.samples.pop(name, None)
            if self.trend.frozen is not None:
                self.trend.frozen[1].pop(name, None)
            for mapping in (self._providers, self._colors, self._visible, self._axes, self._plot_numbers, self._latest, self._counts, self._rate):
                mapping.pop(name, None)
        self._refresh_table()
        self._rebuild_plots()

    def _refresh_table(self):
        self.curves.blockSignals(True)
        self.curves.setRowCount(len(self._pvs))
        for i, name in enumerate(self._pvs):
            item = QtWidgets.QTableWidgetItem(name)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Checked if self._visible[name] else QtCore.Qt.Unchecked)
            self.curves.setItem(i, 0, item)
            color = QtWidgets.QTableWidgetItem(self._colors[name])
            color.setForeground(QtGui.QColor(self._colors[name]))
            self.curves.setItem(i, 1, color)
            self.curves.setItem(i, 2, QtWidgets.QTableWidgetItem("—"))
            self.curves.setItem(i, 3, QtWidgets.QTableWidgetItem("—"))
            axis = QtWidgets.QComboBox()
            compact_signal_axis_selector(axis, self.curves)
            axis.addItems(["Plot 1 Left", "Plot 1 Right", "Plot 2 Left", "Plot 2 Right"])
            axis.setCurrentText(f"Plot {self._plot_numbers.get(name,1)} {self._axes[name]}")
            axis.currentTextChanged.connect(lambda side, key=name: self._assign_axis(key, side))
            axis.setEnabled(not self.independent_check.isChecked())
            self.curves.setCellWidget(i, 4, axis)
        self.curves.blockSignals(False)
        resize_compact_signal_table(self.curves)

    def _visibility_changed(self, item):
        if item.column() == 0 and item.row() < len(self._pvs):
            self._visible[self._pvs[item.row()]] = item.checkState() == QtCore.Qt.Checked
            self._rebuild_plots()

    def _color_clicked(self, row, column):
        if column != 1 or row >= len(self._pvs):
            return
        name = self._pvs[row]
        color = QtWidgets.QColorDialog.getColor(QtGui.QColor(self._colors[name]), self)
        if color.isValid():
            self._colors[name] = color.name()
            self._refresh_table()
            self._rebuild_plots()

    def _assign_axis(self, key, side):
        if side.startswith('Plot '):
            _, number, side = side.split()
            self._plot_numbers[key] = int(number)
        self._axes[key] = side
        if self._plot_numbers.get(key,1)==2 and not self.second_plot.isChecked():
            self.second_plot.setChecked(True)
        else:
            self._rebuild_plots()

    def _right_scale(self, index):
        self.trend.reset_zoom()
        manual = index == 2
        for widget in (self.right_min, self.right_max, self.right_apply):
            widget.setEnabled(manual)
        self.trend.right_include_zero = index == 1
        if manual:
            now, source = self.trend.frozen if self.trend.frozen is not None else (time.monotonic(), self.trend.samples)
            values = [v for key, q in source.items() if self._visible.get(key) and (not self.second_plot.isChecked() or self._plot_numbers.get(key,1)==1) and self._axes.get(key) == "Right"
                      for t, v in held_points(q, now-self.trend.history, now) if v is not None]
            if values:
                lo, hi = min(values), max(values)
                pad = (hi-lo)*.05 or max(abs(hi)*1e-6, 1e-9)
                self.right_min.setText(format(lo-pad, ".15g"))
                self.right_max.setText(format(hi+pad, ".15g"))
            self._apply_right()
        else:
            self.trend.right_fixed_range = None
            self.trend.update()

    def _apply_right(self):
        if self.right_mode.currentIndex() != 2:
            return
        try:
            lo, hi = float(self.right_min.text()), float(self.right_max.text())
            if not math.isfinite(lo) or not math.isfinite(hi) or not math.isfinite(hi-lo) or lo >= hi:
                raise ValueError()
        except ValueError:
            QtWidgets.QMessageBox.warning(self, "Invalid right Y-axis range", "Enter finite values with Min < Max.")
            return
        self.trend.reset_zoom()
        self.trend.right_fixed_range = (lo, hi)
        self.trend.update()

    def _scale_plot2(self, side, initialize=False):
        mode, lo, hi, apply = self._plot2_scale[side]
        manual = mode.currentIndex()==2
        for widget in (lo,hi,apply):
            widget.setEnabled(manual)
        limits=None
        if manual:
            if initialize:
                now, source = self.trend.frozen if self.trend.frozen is not None else (time.monotonic(),self.trend.samples)
                values=[v for key,q in source.items() if self._visible.get(key) and self._plot_numbers.get(key,1)==2 and self._axes.get(key)==side
                        for _,v in held_points(q,now-self.trend.history,now) if v is not None and math.isfinite(v)]
                if values:
                    a,b=min(values),max(values)
                    pad=(b-a)*.05 or max(abs(b)*1e-6,1e-9)
                    lo.setText(format(a-pad,'.15g')); hi.setText(format(b+pad,'.15g'))
            try:
                limits=(float(lo.text()),float(hi.text()))
                if not all(math.isfinite(v) for v in limits) or limits[0]>=limits[1] or not math.isfinite(limits[1]-limits[0]):
                    raise ValueError()
            except ValueError:
                QtWidgets.QMessageBox.warning(self,"Invalid Y-axis range","Enter finite values with Min < Max.")
                return
        if side=="Left":
            self.trend2.fixed_range=limits
            self.trend2.include_zero=mode.currentIndex()==1
        else:
            self.trend2.right_fixed_range=limits
            self.trend2.right_include_zero=mode.currentIndex()==1
        self._reset_zoom()

    def _rebuild_plots(self, *_):
        for plot in self._independent.values():
            self.plot_layout.removeWidget(plot)
            plot.deleteLater()
        self._independent.clear()
        visible = [(name, name.rsplit(":", 1)[-1], self._colors[name])
                   for name in self._pvs if self._visible[name]]
        separate = self.independent_check.isChecked()
        two = self.second_plot.isChecked() and not separate
        self.trend.series = [entry for entry in visible if not two or self._plot_numbers.get(entry[0],1)==1]
        self.trend2.series = [entry for entry in visible if two and self._plot_numbers.get(entry[0],1)==2]
        for plot in (self.trend,self.trend2):
            plot.right_keys={key for key,_,_ in plot.series if self._axes.get(key)=="Right"}
            plot.dual_axis=not separate and bool(plot.right_keys)
        self.right_controls.setVisible(self.trend.dual_axis)
        self.trend2.setVisible(two)
        self.plot2_controls.setVisible(two)
        self.second_plot.setEnabled(not separate)
        self.trend.setMinimumHeight(145 if two else 230)
        self._reset_zoom()
        for i in range(self.curves.rowCount()):
            axis = self.curves.cellWidget(i, 4)
            if axis is not None:
                axis.setEnabled(not separate)
        self.trend.setVisible(not separate)
        self.scale_mode.setEnabled(not separate)
        manual = not separate and self.scale_mode.currentIndex() == 2
        for widget in (self.y_min, self.y_max, self.apply_scale):
            widget.setEnabled(manual)
        if separate:
            for entry in visible:
                name = entry[0]
                plot = Trend([entry])
                plot.include_zero = False
                plot.sample_hold = self.trend.sample_hold
                plot.sampled_keys = self.trend.sampled_keys
                plot.axis_precision = 12
                plot.history = self.trend.history
                plot.samples = {name: self.trend.samples[name]}
                self._independent[name] = plot
                self.plot_layout.addWidget(plot)
        self._sync_plots()

    def _sync_plots(self):
        self.trend.update()
        self.trend2.history=self.trend.history
        self.trend2.frozen=self.trend.frozen
        if self.second_plot.isChecked() and not self.independent_check.isChecked():
            self.trend2.update()
        for name, plot in self._independent.items():
            plot.history = self.trend.history
            plot.frozen = None if self.trend.frozen is None else (
                self.trend.frozen[0], {name: self.trend.frozen[1].get(name, [])})
            plot.update()

    def _reset_zoom(self):
        self.trend.reset_zoom()
        self.trend2.reset_zoom()
        for plot in self._independent.values():
            plot.reset_zoom()

    def _freeze(self, checked):
        self.trend.freeze(checked)
        if not checked:
            self._reset_zoom()
        self._sync_plots()

    def _analyze_daq(self):
        from ecmc_acquisition import sanitize_samples
        from ecmc_daq_qt import DaqWindow
        source=self.trend.frozen[1] if self.trend.frozen is not None else self.trend.samples
        series={name:sanitize_samples(source.get(name,())) for name in self._pvs if self._visible.get(name)}
        series={name:rows for name,rows in series.items() if rows}
        if not series:
            self.status.setText("No visible numeric samples to analyze")
            return
        origin=min(rows[0][0] for rows in series.values())
        window=DaqWindow()
        window._apply_session_payload({"version":1,"pvs":list(series),"samples_by_pv":series,
            "capture_start_ts":origin,"analysis":{"range_auto":True}})
        window.setWindowTitle("Hardware trend analysis"+(" [DEMO]" if self._demo_value is not None else ""))
        window.setAttribute(QtCore.Qt.WA_DeleteOnClose,True)
        self._daq_windows.append(window)
        window.destroyed.connect(lambda *_: self._daq_windows.remove(window) if window in self._daq_windows else None)
        window.show()
        window.analysis_tabs.setCurrentIndex(1)

    def _export(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export acquired samples",
                                                       "hardware_trend.csv", "CSV (*.csv)")
        if path:
            try:
                export_event_csv(path, self.trend.samples)
            except Exception as ex:
                QtWidgets.QMessageBox.warning(self, "Export failed", str(ex))

    def _scale_changed(self, index):
        self.trend.reset_zoom()
        manual = index == 2
        self.y_min.setEnabled(manual)
        self.y_max.setEnabled(manual)
        self.apply_scale.setEnabled(manual)
        if manual:
            now, source = self.trend.frozen if self.trend.frozen is not None else (time.monotonic(), self.trend.samples)
            values = [v for key, q in source.items() if self._visible.get(key) and (not self.second_plot.isChecked() or self._plot_numbers.get(key,1)==1) and (not self.trend.dual_axis or self._axes.get(key) == 'Left') for t, v in held_points(q, now-self.trend.history, now) if v is not None]
            if values:
                lo, hi = min(values), max(values)
                pad = (hi - lo) * .05 or max(abs(hi) * 1e-6, 1e-9)
                self.y_min.setText(format(lo - pad, ".15g"))
                self.y_max.setText(format(hi + pad, ".15g"))
            self._apply_manual()
        else:
            self.trend.fixed_range = None
            self.trend.include_zero = index == 1
            self.trend.update()

    def _apply_manual(self):
        if self.scale_mode.currentIndex() != 2:
            return
        try:
            lo, hi = float(self.y_min.text()), float(self.y_max.text())
            if not math.isfinite(lo) or not math.isfinite(hi) or not math.isfinite(hi-lo) or lo >= hi:
                raise ValueError()
        except ValueError:
            QtWidgets.QMessageBox.warning(self, "Invalid Y-axis range", "Enter finite values with Min < Max.")
            return
        self.trend.reset_zoom()
        self.trend.fixed_range = (lo, hi)
        self.trend.update()

    def _history(self, value):
        self._reset_zoom()
        self.trend.history = value
        self._sync_plots()

    def _enqueue(self, key, value, token):
        with self._lock:
            if self._closed or self._tokens.get(key) is not token:
                return
            if len(self._pending) == self._pending.maxlen:
                self._dropped += 1
            self._pending.append((key, token, time.monotonic(), value))

    def _clear(self):
        with self._lock:
            self._pending.clear()
            self._dropped = 0
        self._rt_clear_after=time.monotonic()
        self.trend.clear()
        self._reset_zoom()
        self._sync_plots()

    def _tick(self):
        for pv, provider in self._providers.items():
            self._enqueue(pv, numeric_readback(provider(pv)), self._tokens[pv])
        with self._lock:
            events = self._pending
            self._pending = deque(maxlen=200000)
        for key, token, stamp, value in events:
            if self._tokens.get(key) is not token:
                continue
            self._latest[key] = value
            self._counts[key] = self._counts.get(key, 0) + 1
            self.trend.append(key, stamp, value)
        now = time.monotonic()
        elapsed = now - self._rate_at
        if elapsed >= 1.0:
            self._rate = {key: self._counts.get(key, 0) / elapsed for key in self._pvs}
            self._counts.clear()
            self._rate_at = now
        # Keep the explicitly opened trend recording, but do not redraw hidden views.
        if not self.isVisible() or not self._trend_page.isVisible():
            return
        self._sync_plots()
        self.curves.blockSignals(True)
        for i, key in enumerate(self._pvs):
            value = self._latest.get(key)
            self.curves.item(i, 2).setText("—" if value is None else f"{value:.12g}")
            self.curves.item(i, 3).setText(f"{self._rate.get(key, 0):.0f}")
            if key in self._subscriptions:
                snapshot=self._subscriptions[key].snapshot()
                self.curves.item(i, 2).setToolTip('EPICS connected' if snapshot.get('connected') else 'EPICS disconnected')
        self.curves.blockSignals(False)
        self.status.setText(f"{len(self._pvs)-len(self._rt_keys)} EPICS · {len(self._rt_keys)} RT" +
            (" | "+self._rt_status if self._rt_status else "") +
            (f" | Dropped events: {self._dropped}" if self._dropped else ""))

    def closeEvent(self, event):
        excitation = getattr(self, '_excitation', None)
        if excitation is not None and any(getattr(excitation,key,None) is not None for key in ('worker','validator','recovery')):
            excitation.stop_live()
            event.ignore()
            return
        if self._fast_capture is not None and self._fast_capture.worker is not None:
            self._fast_capture._stop()
            event.ignore()
            return
        if self._tuning is not None and not self._tuning.close():
            self.show_motion()
            event.ignore()
            return
        with self._lock:
            self._closed = True
            self._pending.clear()
        self.timer.stop()
        for pv in self._subscriptions.values():
            try:
                pv.clear_callbacks()
                pv.disconnect()
            except Exception:
                pass
        self._subscriptions.clear()
        super().closeEvent(event)
