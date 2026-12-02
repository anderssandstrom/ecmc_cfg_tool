"""Live RT sampler and legacy capture panel; network operations stay off Qt."""
from threading import Event
from qt_compat import QtCore, QtGui, QtWidgets
from ecmc_fast_sampler import FastSampler, InvalidSamplerSource
from ecmc_epics import EpicsClient
from ecmc_tuning_qt import Trend
from ecmc_acquisition import export_event_csv

Signal = getattr(QtCore, 'Signal', None) or QtCore.pyqtSignal
DEFAULT_AXIS_FIELDS = ("enc.actpos", "traj.setpos", "enc.actvel", "traj.setvel")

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
            client.read("State")
            self.streaming=self.mode=="live"
            if self.streaming:
                try:
                    client.read("FrameMode")
                except Exception as ex:
                    raise RuntimeError("Live streaming unavailable: FrameMode PV not reachable. Check IOC versions or explicitly select Legacy capture.") from ex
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
    def __init__(self,parent=None):
        super().__init__(parent)
        self.worker=None
        self.series={}
        self.windows=[]
        layout=QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8,8,8,8)
        layout.setSpacing(6)
        form=QtWidgets.QGridLayout()
        form.setColumnStretch(1,1)
        form.setColumnStretch(3,1)
        self.prefix=QtWidgets.QLineEdit()
        self.sources=QtWidgets.QPlainTextEdit(self._default_sources(1))
        self.sources.setMaximumHeight(85)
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
        self.source_results.setMaximumHeight(4 * (self.source_results.fontMetrics().height() + 4))
        self.source_results.setToolTip(
            "Click a source to add it. EtherCAT suggestions come from ecmccfg "
            "hardware definitions. Edit the entry or optional zero-based bit to match your IOC."
        )
        self._update_source_results()
        self.prefix.textChanged.connect(self._update_source_results)
        self.source_filter.textChanged.connect(self._update_source_results)
        self.source_results.itemClicked.connect(self._add_source)
        self.source_results.itemActivated.connect(self._add_source)
        self.samples=QtWidgets.QSpinBox(); self.samples.setRange(1,65536); self.samples.setValue(1000)
        self.divisor=QtWidgets.QSpinBox(); self.divisor.setRange(1,65536)
        self.publish_rate=QtWidgets.QSpinBox(); self.publish_rate.setRange(1,100); self.publish_rate.setValue(20)
        self.history=QtWidgets.QSpinBox(); self.history.setRange(1,60); self.history.setValue(10)
        self.samples.setToolTip("Used only for older, finite-capture IOCs")
        self.divisor.setToolTip("1 = every RT cycle; 2 = every second cycle")
        self.mode=QtWidgets.QComboBox()
        self.mode.addItem("Live streaming","live")
        self.mode.addItem("Legacy capture","legacy")
        form.addWidget(QtWidgets.QLabel("IOC"),0,0)
        form.addWidget(self.prefix,0,1)
        form.addWidget(QtWidgets.QLabel("Mode"),0,2)
        form.addWidget(self.mode,0,3)
        form.addWidget(QtWidgets.QLabel("Sources"),1,0)
        form.addWidget(self.sources,1,1)
        source_picker = QtWidgets.QVBoxLayout()
        source_picker.addWidget(self.source_filter)
        source_picker.addWidget(self.source_results)
        form.addWidget(QtWidgets.QLabel("Add source"),1,2)
        form.addLayout(source_picker,1,3)
        settings=QtWidgets.QHBoxLayout()
        self.sample_label=QtWidgets.QLabel("Samples")
        self.rate_label=QtWidgets.QLabel("Publish Hz")
        self.history_label=QtWidgets.QLabel("History s")
        for widget in (QtWidgets.QLabel("Cycle divisor"),self.divisor,self.rate_label,self.publish_rate,self.history_label,self.history,self.sample_label,self.samples):
            settings.addWidget(widget)
        settings.addStretch(1)
        form.addLayout(settings,2,0,1,4)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self._mode_changed()
        layout.addLayout(form)
        row=QtWidgets.QHBoxLayout()
        self.start=QtWidgets.QPushButton("Start")
        self.stop=QtWidgets.QPushButton("Stop"); self.stop.setEnabled(False)
        self.export=QtWidgets.QPushButton("Export CSV"); self.export.setEnabled(False)
        self.analyze=QtWidgets.QPushButton("Analyze in DAQ"); self.analyze.setEnabled(False)
        self.freeze=QtWidgets.QPushButton("Freeze"); self.freeze.setCheckable(True)
        self.clear=QtWidgets.QPushButton("Clear")
        for button in (self.start,self.stop,self.freeze,self.clear,self.export,self.analyze): row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        self.plot=Trend([]); self.plot.include_zero=False; self.plot.sample_hold=False
        layout.addWidget(self.plot,1)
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

    def _mode_changed(self,*args):
        live=self.mode.currentData()=="live"
        for w in (self.rate_label,self.publish_rate,self.history_label,self.history): w.setVisible(live)
        for w in (self.sample_label,self.samples): w.setVisible(not live)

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
            self.status.setText("Enter the IOC prefix"); return
        sources=[s.strip() for s in self.sources.toPlainText().splitlines() if s.strip()]
        self.series={}
        self._clear_after=None
        self.freeze.setChecked(False)
        self.plot.frozen=None
        self.plot.reset_zoom()
        self.export.setEnabled(False); self.analyze.setEnabled(False)
        self.worker=CaptureThread(prefix,sources,self.samples.value(),self.divisor.value(),self,
            self.publish_rate.value(),self.history.value(),self.mode.currentData())
        self.worker.progress.connect(self.status.setText)
        self.worker.live.connect(self._live_result)
        self.worker.result.connect(self._result)
        self.worker.failure.connect(self.status.setText)
        self.worker.source_failure.connect(self._show_source_failure)
        self.worker.finished.connect(self._finished)
        self.start.setEnabled(False); self.stop.setEnabled(True)
        for widget in (self.prefix,self.sources,self.source_results,self.source_filter,self.samples,self.divisor,self.publish_rate,self.history,self.mode):
            widget.setEnabled(False)
        self.status.setText("Connecting…")
        self.worker.start()

    def _show_source_failure(self, message, source):
        self.status.setText(message)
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
        self.start.setEnabled(True); self.stop.setEnabled(False)
        for widget in (self.prefix,self.sources,self.source_results,self.source_filter,self.samples,self.divisor,self.publish_rate,self.history,self.mode):
            widget.setEnabled(True)
    def _live_result(self,series,info):
        self._display(series,live=True)
        self.status.setText(f"Live · {info['rate']:g} Hz · block {info['sequence']} · IOC dropped {info['dropped']} · missing {info['missing']}")
    def _result(self,series):
        self._display(series,live=bool(self.worker and self.worker.streaming))
    def _display(self,series,live=False):
        if self._clear_after is not None:
            series={key:[(t,v) for t,v in rows if t>self._clear_after] for key,rows in series.items()}
        self.series=series
        count=max((len(rows) for rows in series.values()),default=0)
        self.export.setEnabled(count>0); self.analyze.setEnabled(count>0)
        if self.freeze.isChecked(): return
        palette=("#287bc0","#d06d22","#26804b","#a64070","#7258bb")
        self.plot.series=[(key,key,palette[i%len(palette)]) for i,key in enumerate(series)]
        end=max((rows[-1][0] for rows in series.values() if rows),default=0)
        self.plot.history=float(self.history.value()) if live else max(.001,end)
        self.plot.frozen=(end,series)
        if not live: self.plot.reset_zoom()
        self.plot.update()
        count=max((len(rows) for rows in series.values()),default=0)
        self.status.setText(f"{count} samples/channel · {len(series)} channels")
        self.export.setEnabled(count>0); self.analyze.setEnabled(count>0)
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
