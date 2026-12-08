"""Live RT sampler and legacy capture panel; network operations stay off Qt."""
from threading import Event
import math
from qt_compat import QtCore, QtGui, QtWidgets
from ecmc_compact_layout import (configure_compact_signal_table, compact_signal_axis_selector,
                                 resize_compact_signal_table)
from ecmc_fast_sampler import FastSampler, InvalidSamplerSource
from ecmc_epics import EpicsClient
from ecmc_tuning_qt import Trend
from ecmc_acquisition import export_event_csv

Signal = getattr(QtCore, 'Signal', None) or QtCore.pyqtSignal
DEFAULT_AXIS_FIELDS = ("enc.actpos", "traj.setpos", "enc.actvel", "traj.setvel", "cntrl.error")

class CaptureThread(QtCore.QThread):
    result=Signal(object)
    live=Signal(object,object)
    progress=Signal(str)
    failure=Signal(str)
    source_failure=Signal(str, str)
    def __init__(self,prefix,sources,samples,divisor,parent,publish_rate=20,history=10,mode="live"):
        super().__init__(parent)
        self.args=prefix,sources,samples,divisor
        self.cancel=Event()
        self.publish_rate=publish_rate
        self.history=history
        self.streaming=False
        self.mode=mode
    def run(self):
        try:
            prefix,sources,samples,divisor=self.args
            client=FastSampler(EpicsClient(),prefix)
            self.progress.emit("Connecting to IOC…")
            if not client.available():
                raise RuntimeError("RT Trend unavailable: sampler State PV not reachable on this IOC")
            self.streaming=self.mode=="live"
            if self.streaming and not client.streaming_available():
                raise RuntimeError("RT Trend unavailable: live sampler FrameMode PV not reachable on this IOC")
            access = client.client.optional_write_access(client.pv("Cmd"))
            if access is False:
                raise RuntimeError("RT Trend unavailable: sampler command PV is read-only")
            if self.cancel.is_set(): return
            self.progress.emit("Live: configuring sources…" if self.streaming else "Legacy capture: acquiring finite buffer…")
            if self.streaming:
                self.result.emit(client.stream(sources,divisor,self.publish_rate,self.cancel,
                    self.live.emit,self.history))
            else:
                self.result.emit(client.capture(sources,samples,divisor,self.cancel))
        except InvalidSamplerSource as ex:
            self.source_failure.emit(str(ex), ex.source)
        except Exception as ex: self.failure.emit(str(ex))

class FastCapturePanel(QtWidgets.QWidget):
    capture_started=Signal(str,object,str)
    capture_data=Signal(object,object)
    capture_finished=Signal()
    capture_failed=Signal(str)
    add_to_trend=Signal(str)
    def __init__(self,parent=None):
        super().__init__(parent)
        self.worker=None
        self.mixed_live=False
        self.series={}
        self.windows=[]
        layout=QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4,4,4,4)
        layout.setSpacing(2)
        note=QtWidgets.QLabel('ECMC internal parameters · synchronous sampling at the RT cycle rate or a selected divisor.')
        note.setWordWrap(True)
        # Show IOC context in the existing information line.
        info=QtWidgets.QHBoxLayout()
        info.setSpacing(3)
        info.addWidget(note,1)
        self.ioc_button=QtWidgets.QToolButton()
        self.ioc_button.setText('IOC…')
        self.ioc_button.setToolTip('Select the IOC when no context is available')
        self.ioc_button.clicked.connect(self._select_ioc)
        info.addWidget(self.ioc_button)
        layout.addLayout(info)
        self._context_note=note
        form=QtWidgets.QGridLayout()
        form.setVerticalSpacing(1)
        form.setColumnStretch(1,1)
        form.setColumnStretch(3,1)
        self.prefix=QtWidgets.QLineEdit(self)
        self.prefix.hide()
        self.prefix.textChanged.connect(self._update_ioc_label)
        self.sources=QtWidgets.QPlainTextEdit(self._default_sources(1))
        self.sources.setFixedHeight(2 * self.sources.fontMetrics().lineSpacing() + 8)
        self._source_axis = 1
        self._discovery_prefix = ""
        self._discovered_sources = ()
        self.source_filter = QtWidgets.QLineEdit()
        self.source_filter.setPlaceholderText("Search parameters")
        self.source_filter.setAccessibleName("Filter capture sources")
        self.source_filter.setClearButtonEnabled(True)
        self.source_results = QtWidgets.QListWidget()
        self.source_results.setAccessibleName("Matching capture sources")
        self.source_results.setUniformItemSizes(True)
        self.source_results.setFixedHeight(2 * (self.source_results.fontMetrics().height() + 2) + 2)
        self.source_results.setToolTip(
            "Click a source to add it. EtherCAT suggestions come from ecmccfg "
            "hardware definitions. Edit the entry or optional zero-based bit to match your IOC."
        )
        self._update_source_results()
        self.prefix.textChanged.connect(self._update_source_results)
        self.source_filter.textChanged.connect(self._update_source_results)
        self.source_results.itemClicked.connect(self._add_source)
        self.source_results.itemActivated.connect(self._add_source)
        self.samples=QtWidgets.QSpinBox(self); self.samples.setRange(1,65536); self.samples.setValue(1000)
        self.divisor=QtWidgets.QSpinBox(); self.divisor.setRange(1,65536)
        self.publish_rate=QtWidgets.QSpinBox(); self.publish_rate.setRange(1,100); self.publish_rate.setValue(20)
        self.history=QtWidgets.QSpinBox(); self.history.setRange(1,60); self.history.setValue(10)
        self.samples.hide()
        self.divisor.setToolTip("1 = every RT cycle; 2 = every second cycle")
        self.mode=QtWidgets.QComboBox(self)
        self.mode.hide()
        self.mode.addItem("Live streaming","live")
        form.addWidget(QtWidgets.QLabel("Sources"),1,0)
        form.addWidget(self.sources,1,1)
        source_picker = QtWidgets.QVBoxLayout()
        source_picker.setSpacing(1)
        source_picker.addWidget(self.source_filter)
        source_picker.addWidget(self.source_results)
        form.addWidget(QtWidgets.QLabel("Add source"),1,2)
        form.addLayout(source_picker,1,3)
        settings=QtWidgets.QHBoxLayout()
        settings.setSpacing(3)
        self.sample_label=QtWidgets.QLabel("Samples",self)
        self.sample_label.hide()
        self.rate_label=QtWidgets.QLabel("Publish Hz")
        self.history_label=QtWidgets.QLabel("History s")
        for widget in (QtWidgets.QLabel("Cycle divisor"),self.divisor,self.rate_label,self.publish_rate,self.history_label,self.history):
            settings.addWidget(widget)
        settings.addStretch(1)
        form.addLayout(settings,2,0,1,4)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self._mode_changed()
        layout.addLayout(form)
        row=QtWidgets.QHBoxLayout()
        row.setSpacing(3)
        self.start=QtWidgets.QPushButton("Start")
        self.stop=QtWidgets.QPushButton("Stop"); self.stop.setEnabled(False)
        self.export=QtWidgets.QPushButton("Export CSV"); self.export.setEnabled(False)
        self.analyze=QtWidgets.QPushButton("Analyze in DAQ"); self.analyze.setEnabled(False)
        self.freeze=QtWidgets.QPushButton("Freeze"); self.freeze.setCheckable(True)
        self.clear=QtWidgets.QPushButton("Clear")
        for button in (self.start,self.stop,self.freeze,self.clear,self.export,self.analyze): row.addWidget(button)
        self.motion_button=QtWidgets.QToolButton(self)
        self.motion_button.setText('Motion…')
        self.motion_button.hide()
        row.addWidget(self.motion_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.plot=Trend([]); self.plot.include_zero=False; self.plot.sample_hold=False
        self.plot.show_legend=False
        self.plot2=Trend([]); self.plot2.include_zero=False; self.plot2.sample_hold=False
        self.plot2.show_legend=False
        self._curve_options={}
        self._plot_numbers={}
        self.second_plot=QtWidgets.QCheckBox('Plot 2')
        row.insertWidget(row.count()-1,self.second_plot)
        self.second_plot.toggled.connect(self._toggle_plot2)
        self._displayed={}
        self._display_live=False
        self._independent={}
        self.independent=QtWidgets.QCheckBox("Independent axes")
        self.independent.toggled.connect(self._redraw)
        row.insertWidget(row.count()-1,self.independent)
        reset=QtWidgets.QPushButton("Reset zoom")
        reset.clicked.connect(self._reset_zoom)
        row.insertWidget(row.count()-1,reset)
        self._scale_controls={}
        scale_row=QtWidgets.QHBoxLayout()
        scale_row.setSpacing(8)
        for side in ("Left","Right"):
            widget=QtWidgets.QWidget()
            scale=QtWidgets.QHBoxLayout(widget)
            scale.setContentsMargins(0,0,0,0)
            scale.setSpacing(3)
            scale.addWidget(QtWidgets.QLabel("P1 "+side.lower()))
            mode=QtWidgets.QComboBox()
            mode.addItems(["Auto","Include zero","Manual"])
            scale.addWidget(mode)
            lo,hi=QtWidgets.QLineEdit("0"),QtWidgets.QLineEdit("1")
            apply=QtWidgets.QPushButton("Apply")
            for caption,edit in (("Min",lo),("Max",hi)):
                scale.addWidget(QtWidgets.QLabel(caption))
                edit.setMaximumWidth(75)
                edit.setMinimumWidth(45)
                scale.addWidget(edit)
            scale.addWidget(apply)
            # Prevent native style margins and size policies from stretching scale rows.
            widget.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
            for control in (mode,lo,hi,apply):
                control.setFixedHeight(max(20, control.fontMetrics().height()+7))
            self._scale_controls[side]=(widget,mode,lo,hi,apply)
            mode.currentIndexChanged.connect(lambda _,side=side:self._scale(side,True))
            apply.clicked.connect(lambda _,side=side:self._scale(side))
            lo.returnPressed.connect(lambda side=side:self._scale(side))
            hi.returnPressed.connect(lambda side=side:self._scale(side))
            scale_row.addWidget(widget)
            self._scale(side)
        scale_row.addStretch(1)
        scales=QtWidgets.QVBoxLayout()
        scales.setContentsMargins(0,0,0,0)
        scales.setSpacing(0)
        scales.addLayout(scale_row)
        self._scale_controls["Right"][0].hide()
        self.plot2_controls=QtWidgets.QWidget()
        scale2_row=QtWidgets.QHBoxLayout(self.plot2_controls)
        scale2_row.setContentsMargins(0,0,0,0)
        scale2_row.setSpacing(8)
        for side in ("Left","Right"):
            widget=QtWidgets.QWidget()
            scale=QtWidgets.QHBoxLayout(widget)
            scale.setContentsMargins(0,0,0,0)
            scale.setSpacing(3)
            scale.addWidget(QtWidgets.QLabel("P2 "+side.lower()))
            mode=QtWidgets.QComboBox()
            mode.addItems(["Auto","Include zero","Manual"])
            scale.addWidget(mode)
            lo,hi=QtWidgets.QLineEdit("0"),QtWidgets.QLineEdit("1")
            apply=QtWidgets.QPushButton("Apply")
            for caption,edit in (("Min",lo),("Max",hi)):
                scale.addWidget(QtWidgets.QLabel(caption))
                edit.setMaximumWidth(75)
                edit.setMinimumWidth(45)
                scale.addWidget(edit)
            scale.addWidget(apply)
            # Prevent native style margins and size policies from stretching scale rows.
            widget.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
            for control in (mode,lo,hi,apply):
                control.setFixedHeight(max(20, control.fontMetrics().height()+7))
            key="P2 "+side
            self._scale_controls[key]=(widget,mode,lo,hi,apply)
            mode.currentIndexChanged.connect(lambda _,key=key:self._scale(key,True))
            apply.clicked.connect(lambda _,key=key:self._scale(key))
            lo.returnPressed.connect(lambda key=key:self._scale(key))
            hi.returnPressed.connect(lambda key=key:self._scale(key))
            scale2_row.addWidget(widget)
            self._scale(key)
        scale2_row.addStretch(1)
        scales.addWidget(self.plot2_controls)
        layout.addLayout(scales)
        self.plot2_controls.hide()
        self.plot_area=QtWidgets.QScrollArea()
        self.plot_area.setWidgetResizable(True)
        self.plot_area.setAlignment(QtCore.Qt.AlignTop)
        self.plot_area.setFrameShape(QtWidgets.QFrame.NoFrame)
        root=QtWidgets.QWidget()
        self._plots=QtWidgets.QVBoxLayout(root)
        self._plots.setContentsMargins(0,0,0,0)
        self._plots.setSpacing(2)
        self._plot_splitter=QtWidgets.QSplitter(QtCore.Qt.Vertical)
        self._plot_splitter.setChildrenCollapsible(False)
        self._plot_splitter.setHandleWidth(4)
        self._plot_splitter.addWidget(self.plot)
        self._plot_splitter.addWidget(self.plot2)
        self._plot_splitter.setStretchFactor(0,1)
        self._plot_splitter.setStretchFactor(1,1)
        self._plots.addWidget(self._plot_splitter,1)
        self.plot2.hide()
        self.plot_area.setWidget(root)
        layout.addWidget(self.plot_area,1)
        self.curves=QtWidgets.QTableWidget(0,4)
        configure_compact_signal_table(self.curves)
        self.curves.setHorizontalHeaderLabels(["Show / Source","Color","Value","Plot / axis"])
        self.curves.horizontalHeader().setSectionResizeMode(0,QtWidgets.QHeaderView.Stretch)
        self.curves.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.curves.itemChanged.connect(self._visibility)
        self.curves.cellDoubleClicked.connect(self._color)
        self.curves.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.curves.customContextMenuRequested.connect(self._curve_menu)
        layout.addWidget(self.curves)
        self._refresh_curves()
        self.status=QtWidgets.QLabel("Ready — select sources and Start")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.start.clicked.connect(self._start)
        self.stop.clicked.connect(self._stop)
        self.export.clicked.connect(self._export)
        self.analyze.clicked.connect(self._analyze)
        self.freeze.toggled.connect(self._freeze_changed)
        self.clear.clicked.connect(self._clear_plot)
        self._clear_after=None
        self._update_ioc_label()

    def showEvent(self,event):
        super().showEvent(event)
        self._redraw()

    def _mode_changed(self,*args):
        # The GUI supports live streaming only; retain the legacy worker API.
        self.samples.hide()
        self.sample_label.hide()

    def _update_ioc_label(self,*_):
        prefix=self.prefix.text().strip().rstrip(":")
        self._context_note.setText(f"ECMC RT parameters · {prefix or 'No IOC selected'} · synchronous sampling")
        self.ioc_button.setVisible(not bool(prefix))

    def _select_ioc(self):
        prefix,ok=QtWidgets.QInputDialog.getText(self,"Select IOC","IOC prefix:",text=self.prefix.text())
        if ok and prefix.strip():
            self.prefix.setText(prefix.strip().rstrip(":"))

    def _freeze_changed(self,checked):
        self.freeze.setText("Resume" if checked else "Freeze")
        if not checked:
            self.plot.reset_zoom()
            self._display(self.series,live=self.mode.currentData()=="live")

    def _clear_plot(self):
        self._clear_after=max((rows[-1][0] for rows in self.series.values() if rows),default=None)
        self.series={key:[] for key in self.series}
        self.freeze.setChecked(False)
        self.plot.reset_zoom()
        self._display(self.series,live=self.mode.currentData()=="live")
    @staticmethod
    def _default_sources(axis_id):
        return "\n".join(f"ax{axis_id}.{field}" for field in DEFAULT_AXIS_FIELDS)

    def _update_source_results(self):
        axis_id = self._source_axis
        query = self.source_filter.text().casefold().split()
        self.source_results.clear()
        discovered = self._discovered_sources if self.prefix.text().strip().rstrip(":") == self._discovery_prefix else ()
        examples = (
            (f"ax{axis_id}.enc.actpos", "Encoder position"),
            (f"ax{axis_id}.traj.setpos", "Position setpoint"),
            (f"ax{axis_id}.enc.actvel", "Encoder velocity"),
            (f"ax{axis_id}.traj.setvel", "Velocity setpoint"),
            (f"ax{axis_id}.cntrl.error", "Controller position error"),
            (f"ax{axis_id}.traj.targetpos", "Trajectory target"),
            ("ec0.s2.status", "EtherCAT entry"),
            ("ec0.s2.status.3", "EtherCAT entry bit"),
            (f"plcs.ax{axis_id}.mon.lowsoftlim", "PLC monitor"),
            ("plcs.plc1.static.value", "PLC static variable"),
        )
        seen = set()
        for group, suffix in ((discovered, ""), (examples, " (example)")):
            for source, label in group:
                display = f"{source}  —  {label}{suffix}"
                if source not in seen and all(term in display.casefold() for term in query):
                    item = QtWidgets.QListWidgetItem(display)
                    item.setData(QtCore.Qt.UserRole, source)
                    self.source_results.addItem(item)
                    seen.add(source)
        if not seen:
            item = QtWidgets.QListWidgetItem("No matching sources")
            item.setFlags(QtCore.Qt.NoItemFlags)
            self.source_results.addItem(item)

    def set_discovered_sources(self, prefix, sources):
        self._discovery_prefix = prefix.rstrip(":")
        self._discovered_sources = tuple(sources)
        self._update_source_results()

    def _add_source(self, item):
        source = item.data(QtCore.Qt.UserRole)
        if not source:
            return
        existing = self.sources.toPlainText()
        if source in {line.strip() for line in existing.splitlines()}:
            return
        if existing.strip():
            self.sources.appendPlainText(source)
        else:
            self.sources.setPlainText(source)

    def set_axis(self,prefix,axis_id):
        self._source_axis = axis_id
        self.prefix.setText(prefix)
        self.sources.setPlainText(self._default_sources(axis_id))
        self._update_source_results()

    def _start(self):
        if self.worker is not None: return
        prefix=self.prefix.text().strip()
        if not prefix:
            self._select_ioc()
            prefix=self.prefix.text().strip()
            if not prefix:
                self.status.setText("Select an IOC before starting"); return
        sources=[s.strip() for s in self.sources.toPlainText().splitlines() if s.strip()]
        self.series={}
        self._displayed={}
        self._clear_after=None
        self._refresh_curves(sources)
        self._redraw()
        self.freeze.setChecked(False)
        self.plot.frozen=None
        self.plot.reset_zoom()
        self.export.setEnabled(False); self.analyze.setEnabled(False)
        self.worker=CaptureThread(prefix,sources,self.samples.value(),self.divisor.value(),self,
            self.publish_rate.value(),self.history.value(),"live")
        self.worker.progress.connect(self.status.setText)
        self.worker.live.connect(self._live_result)
        self.worker.result.connect(self._result)
        self.worker.failure.connect(self.status.setText)
        self.worker.failure.connect(self.capture_failed.emit)
        self.worker.source_failure.connect(self._show_source_failure)
        self.worker.finished.connect(self._finished)
        self.start.setEnabled(False); self.stop.setEnabled(True)
        for widget in (self.prefix,self.sources,self.source_results,self.source_filter,self.samples,self.divisor,self.publish_rate,self.history,self.mode):
            widget.setEnabled(False)
        self.status.setText("Connecting…")
        self.capture_started.emit(prefix,tuple(sources),"live")
        self.worker.start()

    def _show_source_failure(self, message, source):
        self.status.setText(message)
        self.capture_failed.emit(message)
        block = self.sources.document().firstBlock()
        while block.isValid():
            if block.text().strip() == source:
                cursor = QtGui.QTextCursor(block)
                cursor.select(QtGui.QTextCursor.LineUnderCursor)
                self.sources.setTextCursor(cursor)
                self.sources.ensureCursorVisible()
                self.sources.setFocus()
                return
            block = block.next()

    def _stop(self):
        if self.worker and not self.worker.cancel.is_set():
            self.worker.cancel.set()
            self.stop.setEnabled(False)
            self.status.setText("Stopping…")
    def _finished(self):
        worker=self.worker; self.worker=None
        worker.deleteLater()
        self.capture_finished.emit()
        self.start.setEnabled(True); self.stop.setEnabled(False)
        for widget in (self.prefix,self.sources,self.source_results,self.source_filter,self.samples,self.divisor,self.publish_rate,self.history,self.mode):
            widget.setEnabled(True)
    def _live_result(self,series,info):
        self.capture_data.emit(series,info)
        self._display(series,live=True)
        self.status.setText(f"Live · {info['rate']:g} Hz · block {info['sequence']} · IOC dropped {info['dropped']} · missing {info['missing']}")
    def _result(self,series):
        if self.worker and self.worker.streaming:
            self.capture_data.emit(series,{})
        self._display(series,live=bool(self.worker and self.worker.streaming))
    def _display(self,series,live=False):
        if self._clear_after is not None:
            series={key:[(t,v) for t,v in rows if t>self._clear_after] for key,rows in series.items()}
        self.series=series
        count=max((len(rows) for rows in series.values()),default=0)
        self.export.setEnabled(count>0); self.analyze.setEnabled(count>0)
        if self.freeze.isChecked(): return
        self._displayed=series
        self._display_live=live
        if set(series)!=set(self._curve_options):
            self._refresh_curves(series)
        if self.isVisible() or not live:
            self._redraw()
        if not live: self._reset_zoom()
        self.status.setText(f"{count} samples/channel · {len(series)} channels")

    def _refresh_curves(self,keys=()):
        palette=("#287bc0","#d06d22","#26804b","#a64070","#7258bb")
        self._curve_options={key:self._curve_options.get(key,[True,palette[i%len(palette)],"Right" if key.endswith(("actvel","setvel")) else "Left"]) for i,key in enumerate(dict.fromkeys(keys))}
        self._plot_numbers={key:self._plot_numbers.get(key,1) for key in self._curve_options}
        self.curves.blockSignals(True)
        self.curves.setRowCount(len(self._curve_options))
        for i,(key,(visible,color,side)) in enumerate(self._curve_options.items()):
            item=QtWidgets.QTableWidgetItem(key)
            item.setFlags(item.flags()|QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Checked if visible else QtCore.Qt.Unchecked)
            self.curves.setItem(i,0,item)
            item=QtWidgets.QTableWidgetItem(color)
            item.setForeground(QtGui.QColor(color))
            self.curves.setItem(i,1,item)
            self.curves.setItem(i,2,QtWidgets.QTableWidgetItem("—"))
            combo=QtWidgets.QComboBox()
            compact_signal_axis_selector(combo, self.curves)
            combo.addItems(["Left","Right","Auto","P2 Left","P2 Right","P2 Auto"])
            combo.setToolTip("Auto: individual Y range; shared axis tick labels do not apply.")
            combo.setCurrentText(side if self._plot_numbers[key]==1 else 'P2 '+side)
            combo.currentTextChanged.connect(lambda value,key=key:self._axis(key,value))
            self.curves.setCellWidget(i,3,combo)
        self.curves.blockSignals(False)
        resize_compact_signal_table(self.curves)

    def _curve_menu(self,pos):
        item=self.curves.itemAt(pos)
        if item is None or not self.mixed_live or not self._display_live:
            return
        source=self.curves.item(item.row(),0).text()
        menu=QtWidgets.QMenu(self.curves)
        action=menu.addAction('Add to Trend')
        action.triggered.connect(lambda checked=False:self.add_to_trend.emit(source))
        if hasattr(menu,'exec'):
            menu.exec(self.curves.viewport().mapToGlobal(pos))
        else:
            menu.exec_(self.curves.viewport().mapToGlobal(pos))

    def _visibility(self,item):
        if item.column()==0 and item.text() in self._curve_options:
            self._curve_options[item.text()][0]=item.checkState()==QtCore.Qt.Checked
            self._reset_zoom()
            self._redraw()

    def _toggle_plot2(self,*_):
        self._reset_zoom()
        self._redraw()

    def _axis(self,key,side):
        self._plot_numbers[key]=2 if side.startswith("P2 ") else 1
        self._curve_options[key][2]=side.removeprefix("P2 ")
        if self._plot_numbers[key]==2 and not self.second_plot.isChecked():
            self.second_plot.setChecked(True)
        else:
            self._reset_zoom()
            self._redraw()

    def _color(self,row,column):
        if column!=1: return
        key=self.curves.item(row,0).text()
        color=QtWidgets.QColorDialog.getColor(QtGui.QColor(self._curve_options[key][1]),self)
        if color.isValid():
            self._curve_options[key][1]=color.name()
            self._refresh_curves(self._curve_options)
            self._redraw()

    def _scale(self,side,initialize=False):
        _,mode,lo,hi,apply=self._scale_controls[side]
        number=2 if side.startswith('P2 ') else 1
        side=side.removeprefix('P2 ')
        plot=self.plot2 if number==2 else self.plot
        manual=mode.currentIndex()==2
        for widget in (lo,hi,apply): widget.setEnabled(manual)
        limits=None
        if manual:
            if initialize:
                values=[v for key,rows in self._displayed.items() if self._curve_options.get(key,[False,None,None])[0] and self._curve_options[key][2]==side and (self._plot_numbers.get(key,1)==number or (number==1 and not self.second_plot.isChecked())) for _,v in rows if v is not None and math.isfinite(v)]
                if values:
                    low,high=min(values),max(values)
                    pad=(high-low)*.05 or max(abs(high)*1e-6,1e-9)
                    lo.setText(format(low-pad,".12g")); hi.setText(format(high+pad,".12g"))
            try:
                limits=(float(lo.text()),float(hi.text()))
                if not all(math.isfinite(x) for x in limits) or limits[0]>=limits[1] or not math.isfinite(limits[1]-limits[0]): raise ValueError()
            except ValueError:
                QtWidgets.QMessageBox.warning(self,"Invalid range","Enter finite Min < Max.")
                return
        if side=="Left":
            plot.fixed_range=limits
            plot.include_zero=mode.currentIndex()==1
        else:
            plot.right_fixed_range=limits
            plot.right_include_zero=mode.currentIndex()==1
        plot.reset_zoom()

    def _reset_zoom(self):
        self.plot.reset_zoom()
        self.plot2.reset_zoom()
        for plot in self._independent.values(): plot.reset_zoom()

    def _redraw(self,*_):
        series=self._displayed
        visible=[(key,key,options[1]) for key,options in self._curve_options.items() if options[0]]
        separate=self.independent.isChecked()
        two=self.second_plot.isChecked() and not separate
        self.second_plot.setEnabled(not separate)
        self.plot2_controls.setVisible(two)
        self._plot_splitter.setVisible(not separate)
        self.plot.setVisible(not separate)
        self.plot2.setVisible(two)
        # Fit both plots into the viewport instead of clipping the top/bottom.
        self.plot.setMinimumHeight(105 if two else 145)
        self.plot2.setMinimumHeight(105)
        end=max((rows[-1][0] for rows in series.values() if rows),default=0)
        history=float(self.history.value()) if self._display_live else max(.001,end)
        for number,plot in ((1,self.plot),(2,self.plot2)):
            entries=[entry for entry in visible if (not two and number==1) or (two and self._plot_numbers.get(entry[0],1)==number)]
            right={key for key,_,_ in entries if self._curve_options[key][2]=="Right"}
            auto={key for key,_,_ in entries if self._curve_options[key][2]=="Auto"}
            if plot.auto_keys!=auto or plot.right_keys!=right:
                plot.reset_zoom()
            plot.series=entries
            plot.right_keys=right
            plot.auto_keys=auto
            plot.dual_axis=bool(right) and not separate
            prefix="" if number==1 else "P2 "
            self._scale_controls[prefix+"Right"][0].setVisible(plot.dual_axis)
            self._scale_controls[prefix+"Left"][0].setEnabled(not separate and (not auto or any(key not in auto and key not in right for key,_,_ in entries)))
            plot.history=history
            plot.frozen=(end,series)
            if number==1 or two:
                plot.update()
        desired={key:(key,label,color) for key,label,color in visible} if separate else {}
        for key in list(self._independent):
            if key not in desired:
                plot=self._independent.pop(key)
                self._plots.removeWidget(plot); plot.deleteLater()
        for key,entry in desired.items():
            if key not in self._independent:
                self._independent[key]=Trend([entry])
                self._plots.addWidget(self._independent[key])
            plot=self._independent[key]
            plot.series=[entry]; plot.include_zero=False
            plot.history=history; plot.frozen=(end,{key:series.get(key,[])})
            plot.update()
        for i,key in enumerate(self._curve_options):
            rows=series.get(key,[])
            value=rows[-1][1] if rows else None
            self.curves.item(i,2).setText("—" if value is None else format(value,".8g"))
            combo=self.curves.cellWidget(i,3)
            combo.setEnabled(not separate)
            if self._curve_options[key][2]=="Auto":
                values=[v for _,v in rows if v is not None and math.isfinite(v)]
                if values:
                    combo.setToolTip(f"Individual scaling; sample min: {min(values):.8g}, max: {max(values):.8g}. Shared axis labels do not apply.")
            else:
                combo.setToolTip("Left/Right: shared Y axis; Auto: individual scaling.")

    def _export(self):
        path,_=QtWidgets.QFileDialog.getSaveFileName(self,"Export capture","fast_capture.csv","CSV (*.csv)")
        if path:
            try: export_event_csv(path,self.series)
            except Exception as ex: self.status.setText(str(ex))
    def _analyze(self):
        from ecmc_daq_qt import DaqWindow
        window=DaqWindow()
        window._apply_session_payload({"version":1,"pvs":list(self.series),"samples_by_pv":self.series,
            "capture_start_ts":0.,"analysis":{"range_auto":True}})
        window.setWindowTitle("Synchronous RT capture")
        self.windows.append(window)
        window.show(); window.analysis_tabs.setCurrentIndex(1)
