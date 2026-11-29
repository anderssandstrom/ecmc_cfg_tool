"""Finite capture panel; all network operations run outside the GUI thread."""
from threading import Event
from qt_compat import QtCore, QtWidgets
from ecmc_fast_sampler import FastSampler
from ecmc_epics import EpicsClient
from ecmc_tuning_qt import Trend
from ecmc_acquisition import export_event_csv

Signal = getattr(QtCore, 'Signal', None) or QtCore.pyqtSignal

class CaptureThread(QtCore.QThread):
    result=Signal(object)
    failure=Signal(str)
    def __init__(self,prefix,sources,samples,divisor,parent):
        super().__init__(parent)
        self.args=prefix,sources,samples,divisor
        self.cancel=Event()
    def run(self):
        try:
            prefix,sources,samples,divisor=self.args
            client=FastSampler(EpicsClient(),prefix)
            if not client.available(): raise RuntimeError("Fast sampler unavailable on this IOC")
            self.result.emit(client.capture(sources,samples,divisor,self.cancel))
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
        self.sources=QtWidgets.QPlainTextEdit("ax1.enc.actpos\nax1.traj.setpos\nax1.enc.actvel\nax1.traj.setvel")
        self.sources.setMaximumHeight(100)
        self.samples=QtWidgets.QSpinBox(); self.samples.setRange(1,65536); self.samples.setValue(1000)
        self.divisor=QtWidgets.QSpinBox(); self.divisor.setRange(1,65536)
        form.addRow("IOC prefix",self.prefix)
        form.addRow("Native sources (one per line)",self.sources)
        form.addRow("Samples/channel",self.samples)
        form.addRow("Cycle divisor",self.divisor)
        layout.addLayout(form)
        row=QtWidgets.QHBoxLayout()
        self.start=QtWidgets.QPushButton("Start capture")
        self.stop=QtWidgets.QPushButton("Stop"); self.stop.setEnabled(False)
        self.export=QtWidgets.QPushButton("Export CSV"); self.export.setEnabled(False)
        self.analyze=QtWidgets.QPushButton("Analyze in DAQ"); self.analyze.setEnabled(False)
        for button in (self.start,self.stop,self.export,self.analyze): row.addWidget(button)
        layout.addLayout(row)
        self.plot=Trend([]); self.plot.include_zero=False; self.plot.sample_hold=False
        layout.addWidget(self.plot,1)
        self.status=QtWidgets.QLabel("Finite synchronous capture — no motion commands")
        layout.addWidget(self.status)
        self.start.clicked.connect(self._start)
        self.stop.clicked.connect(self._stop)
        self.export.clicked.connect(self._export)
        self.analyze.clicked.connect(self._analyze)
    def _start(self):
        if self.worker is not None: return
        prefix=self.prefix.text().strip()
        if not prefix:
            self.status.setText("Enter the IOC prefix"); return
        sources=[s.strip() for s in self.sources.toPlainText().splitlines() if s.strip()]
        self.worker=CaptureThread(prefix,sources,self.samples.value(),self.divisor.value(),self)
        self.worker.result.connect(self._result)
        self.worker.failure.connect(self.status.setText)
        self.worker.finished.connect(self._finished)
        self.start.setEnabled(False); self.stop.setEnabled(True)
        self.status.setText("Acquiring…")
        self.worker.start()
    def _stop(self):
        if self.worker: self.worker.cancel.set()
    def _finished(self):
        worker=self.worker; self.worker=None
        worker.deleteLater()
        self.start.setEnabled(True); self.stop.setEnabled(False)
    def _result(self,series):
        self.series=series
        palette=("#287bc0","#d06d22","#26804b","#a64070","#7258bb")
        self.plot.series=[(key,key,palette[i%len(palette)]) for i,key in enumerate(series)]
        end=max((rows[-1][0] for rows in series.values() if rows),default=0)
        self.plot.history=max(.001,end)
        self.plot.frozen=(end,series)
        self.plot.reset_zoom(); self.plot.update()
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
