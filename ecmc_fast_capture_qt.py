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
    failure=Signal(str)
    source_failure=Signal(str, str)
    def __init__(self,prefix,sources,samples,divisor,parent,publish_rate=20,history=10):
        super().__init__(parent)
        self.args=prefix,sources,samples,divisor
        self.cancel=Event()
        self.publish_rate=publish_rate
        self.history=history
        self.streaming=False
    def run(self):
        try:
            prefix,sources,samples,divisor=self.args
            client=FastSampler(EpicsClient(),prefix)
            if not client.available(): raise RuntimeError("Fast sampler unavailable on this IOC")
            self.streaming=client.streaming_available()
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
        form=QtWidgets.QFormLayout()
        self.prefix=QtWidgets.QLineEdit()
        self.sources=QtWidgets.QPlainTextEdit(self._default_sources(1))
        self.sources.setMaximumHeight(100)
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
        form.addRow("IOC prefix",self.prefix)
        form.addRow("Native sources (one per line)",self.sources)
        source_picker = QtWidgets.QVBoxLayout()
        source_picker.addWidget(self.source_filter)
        source_picker.addWidget(self.source_results)
        form.addRow("Add source", source_picker)
        form.addRow("Publication (Hz)",self.publish_rate)
        form.addRow("History (s)",self.history)
        form.addRow("Legacy capture samples",self.samples)
        form.addRow("Cycle divisor",self.divisor)
        layout.addLayout(form)
        row=QtWidgets.QHBoxLayout()
        self.start=QtWidgets.QPushButton("Start")
        self.stop=QtWidgets.QPushButton("Stop"); self.stop.setEnabled(False)
        self.export=QtWidgets.QPushButton("Export CSV"); self.export.setEnabled(False)
        self.analyze=QtWidgets.QPushButton("Analyze in DAQ"); self.analyze.setEnabled(False)
        for button in (self.start,self.stop,self.export,self.analyze): row.addWidget(button)
        layout.addLayout(row)
        self.plot=Trend([]); self.plot.include_zero=False; self.plot.sample_hold=False
        layout.addWidget(self.plot,1)
        self.status=QtWidgets.QLabel("Select sources and start. Live streaming on supported IOCs; finite capture on older IOCs.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.start.clicked.connect(self._start)
        self.stop.clicked.connect(self._stop)
        self.export.clicked.connect(self._export)
        self.analyze.clicked.connect(self._analyze)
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
        self.plot.frozen=None
        self.plot.reset_zoom()
        self.export.setEnabled(False); self.analyze.setEnabled(False)
        self.worker=CaptureThread(prefix,sources,self.samples.value(),self.divisor.value(),self,
            self.publish_rate.value(),self.history.value())
        self.worker.live.connect(self._live_result)
        self.worker.result.connect(self._result)
        self.worker.failure.connect(self.status.setText)
        self.worker.source_failure.connect(self._show_source_failure)
        self.worker.finished.connect(self._finished)
        self.start.setEnabled(False); self.stop.setEnabled(True)
        for widget in (self.prefix,self.sources,self.source_results,self.source_filter,self.samples,self.divisor,self.publish_rate,self.history):
            widget.setEnabled(False)
        self.status.setText("Acquiring…")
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
        for widget in (self.prefix,self.sources,self.source_results,self.source_filter,self.samples,self.divisor,self.publish_rate,self.history):
            widget.setEnabled(True)
    def _live_result(self,series,info):
        self._display(series,live=True)
        self.status.setText(f"Live · {info['rate']:g} Hz · block {info['sequence']} · IOC dropped {info['dropped']} · missing {info['missing']}")
    def _result(self,series):
        self._display(series,live=bool(self.worker and self.worker.streaming))
    def _display(self,series,live=False):
        self.series=series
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
