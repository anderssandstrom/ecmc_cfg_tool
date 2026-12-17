"""Optional PVT profile editor, separate from motion execution."""
import json
from pathlib import Path
from qt_compat import QtCore, QtWidgets
from .ecmc_pvt_model import encode, load_json, startup_commands, preview, expanded_points
from .ecmc_sequence_io import SequenceIO

class PVTEditor(QtWidgets.QDialog):
    def __init__(self, prefix, axes, protected, parent=None):
        super().__init__(parent)
        self.setWindowTitle("PVT profiles")
        self.resize(850, 600)
        self.prefix, self.protected = prefix, protected
        layout = QtWidgets.QVBoxLayout(self)
        header = QtWidgets.QHBoxLayout()
        header.addWidget(QtWidgets.QLabel("Profile ID"))
        self.ident = QtWidgets.QSpinBox()
        self.ident.setRange(0,31)
        header.addWidget(self.ident)
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem("Positions + time (automatic ramps)", "scan")
        self.mode.addItem("Explicit PVT", "pvt")
        header.addWidget(self.mode)
        header.addWidget(QtWidgets.QLabel("Ramp (ms)"))
        self.ramp = QtWidgets.QDoubleSpinBox()
        self.ramp.setRange(.001, 1000000)
        self.ramp.setDecimals(3)
        self.ramp.setValue(500)
        header.addWidget(self.ramp)
        header.addStretch()
        layout.addLayout(header)
        self.table = QtWidgets.QTableWidget(0,6)
        self.table.setHorizontalHeaderLabels(["Axis ID","Relative (0/1)","DAQ samples","Time (ms)","Position","Velocity"])
        layout.addWidget(self.table)
        self.mode.currentIndexChanged.connect(self.update_mode)
        self.update_mode()
        buttons = QtWidgets.QHBoxLayout()
        for title, cb in [("Add point",self.add_point),("Remove point",self.remove_point),
                          ("Load file",self.open_file),("Save JSON",self.save_file),
                          ("Export IOC commands",self.export),("Preview",self.show_preview),
                          ("Load to IOC",self.load_ioc),("Read acquisition",self.read_acquisition)]:
            b=QtWidgets.QPushButton(title)
            b.clicked.connect(cb)
            if title in ("Load to IOC","Read acquisition"):
                b.setEnabled(bool(prefix) and not protected)
            buttons.addWidget(b)
        layout.addLayout(buttons)
        self.status=QtWidgets.QLabel("Load does not initiate motion. Scan ramps extend travel beyond the entered positions.")
        layout.addWidget(self.status)
        axis=next(iter(axes), "0")
        self.append_row([axis,1,0,0,0,0])
        self.append_row([axis,1,0,1000,0,0])

    def update_mode(self):
        scan = self.mode.currentData() == "scan"
        self.table.setColumnHidden(5, scan)
        self.ramp.setEnabled(scan)

    def append_row(self, values):
        r=self.table.rowCount()
        self.table.insertRow(r)
        for c,v in enumerate(values):
            self.table.setItem(r,c,QtWidgets.QTableWidgetItem(str(v)))

    def add_point(self):
        r=self.table.currentRow()
        if r<0: r=self.table.rowCount()-1
        vals=[self.table.item(r,c).text() for c in range(6)] if r>=0 else [0,1,0,0,0,0]
        try: vals[3]=float(vals[3])+1000
        except ValueError: vals[3]=0
        self.append_row(vals)

    def remove_point(self):
        if self.table.currentRow()>=0: self.table.removeRow(self.table.currentRow())

    def document(self):
        axes={}
        scan=self.mode.currentData()=="scan"
        for r in range(self.table.rowCount()):
            vals=[self.table.item(r,c).text() for c in range(6)]
            i,rel,samples=map(int,vals[:3])
            a=axes.setdefault(i,dict(axis=i,relative=rel,samples=samples,points=[]))
            if (a["relative"],a["samples"])!=(rel,samples):
                raise ValueError("Inconsistent axis header")
            if scan:
                a.update(mode="scan",ramp_ms=self.ramp.value())
            a["points"].append(list(map(float,vals[3:5] if scan else vals[3:])))
        doc=dict(version=1,id=self.ident.value(),axes=list(axes.values()))
        encode(doc)
        return doc

    def guarded(self, fn):
        try: fn()
        except Exception as ex: self.status.setText(str(ex))

    def open_file(self):
        def work():
            name,_=QtWidgets.QFileDialog.getOpenFileName(self,"Open PVT profile","","JSON (*.json)")
            if not name: return
            d=load_json(Path(name).read_text())
            modes={a.get("mode","pvt") for a in d["axes"]}
            ramps={a.get("ramp_ms") for a in d["axes"] if a.get("mode")=="scan"}
            if len(modes)!=1 or len(ramps)>1:
                raise ValueError("Editor requires a common input mode and ramp duration")
            if ramps and not self.ramp.minimum() <= next(iter(ramps)) <= self.ramp.maximum():
                raise ValueError("Ramp duration outside editor range")
            self.mode.setCurrentIndex(self.mode.findData(next(iter(modes))))
            if ramps: self.ramp.setValue(next(iter(ramps)))
            self.ident.setValue(d["id"])
            self.table.setRowCount(0)
            for a in d["axes"]:
                for p in a["points"]: self.append_row([a["axis"],a["relative"],a["samples"],*p,*([0] if len(p)==2 else [])])
        self.guarded(work)

    def save_file(self):
        def work():
            d=self.document()
            name,_=QtWidgets.QFileDialog.getSaveFileName(self,"Save PVT profile","","JSON (*.json)")
            if name: Path(name).write_text(json.dumps(d,indent=2,allow_nan=False))
        self.guarded(work)

    def export(self):
        def work():
            text=startup_commands(self.document())
            name,_=QtWidgets.QFileDialog.getSaveFileName(self,"Export IOC commands","","Commands (*.cmd)")
            if name: Path(name).write_text(text)
        self.guarded(work)

    def show_preview(self):
        def work():
            import pyqtgraph as pg
            d=self.document()
            dialog=QtWidgets.QDialog(self)
            dialog.setWindowTitle("PVT cubic interpolation preview")
            dialog.resize(700,650)
            layout=QtWidgets.QVBoxLayout(dialog)
            plots=[pg.PlotWidget(title=t) for t in ("Position","Velocity","Acceleration")]
            for plot in plots:
                layout.addWidget(plot)
                plot.addLegend()
                plot.setLabel("bottom","Time","s")
            for i,a in enumerate(d["axes"]):
                rows=preview(expanded_points(a))
                for col,plot in enumerate(plots,1):
                    plot.plot([r[0] for r in rows],[r[col] for r in rows],pen=pg.intColor(i),name=str(a["axis"]))
            (getattr(dialog,"exec",None) or dialog.exec_)()
        self.guarded(work)

    def load_ioc(self):
        def work():
            if self.protected or not self.prefix: raise ValueError("Writes are protected")
            payload=encode(self.document())
            if QtWidgets.QMessageBox.question(self,"Load to IOC","Replace or create this profile? No motion is started.")!=QtWidgets.QMessageBox.Yes: return
            io=SequenceIO(self.prefix,timeout=10)
            try:
                if len(payload)>int(io.get("PVT-Load.NELM")): raise ValueError("Profile exceeds IOC waveform capacity")
                io.put("PVT-Load",payload)
                status=int(io.fresh("PVT-LoadStatus"))
                if status: raise RuntimeError(f"IOC rejected profile: {status}")
                self.status.setText("Profile loaded successfully")
            finally: io.close()
        self.guarded(work)

    def read_acquisition(self):
        def work():
            if self.protected or not self.prefix:
                raise ValueError("Writes are protected")
            import pyqtgraph as pg
            io=SequenceIO(self.prefix,timeout=10)
            try:
                io.put("PVT-DAQ-Profile", self.ident.value())
                io.put("PVT-DAQ-Read", 1)
                run=int(io.fresh("PVT-DAQ-Run"))
                count=int(io.fresh("PVT-DAQ-Count"))
                axes_count=int(io.fresh("PVT-DAQ-AxisCount"))
                valid=int(io.fresh("PVT-DAQ-Valid"))
                times=list(io.fresh("PVT-DAQ-Time"))
                axes=list(io.fresh("PVT-DAQ-Axes"))
                pos=list(io.fresh("PVT-DAQ-PosAct"))
                err=list(io.fresh("PVT-DAQ-PosErr"))
                if run!=int(io.fresh("PVT-DAQ-Run")):
                    raise RuntimeError("Snapshot changed during read")
            finally:
                io.close()
            if not run or count<=0 or axes_count<=0:
                raise ValueError("No acquisition samples")
            if len(times)!=count or len(axes)!=axes_count or len(pos)!=count*axes_count or len(err)!=count*axes_count:
                raise ValueError("Incomplete acquisition: check waveform capacities")
            dialog=QtWidgets.QDialog(self)
            dialog.setWindowTitle(f"PVT acquisition — run {run}" + ("" if valid else " (invalid/partial)"))
            dialog.resize(800,600)
            layout=QtWidgets.QVBoxLayout(dialog)
            for title,values in (("Actual position",pos),("Following error",err)):
                plot=pg.PlotWidget(title=title)
                layout.addWidget(plot)
                plot.addLegend()
                plot.setLabel("bottom","Trajectory time","s")
                for i,axis in enumerate(axes):
                    plot.plot(times,values[i*count:(i+1)*count],pen=pg.intColor(i),name=f"Axis {axis}")
            self.status.setText(f"Run {run}: {count} samples per axis, " + ("valid" if valid else "invalid/partial"))
            (getattr(dialog,"exec",None) or dialog.exec_)()
        self.guarded(work)
