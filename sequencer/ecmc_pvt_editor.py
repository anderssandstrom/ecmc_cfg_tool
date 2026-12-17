"""Optional PVT profile editor, separate from motion execution."""
import json
from pathlib import Path
from qt_compat import QtCore, QtWidgets
from .ecmc_pvt_model import encode, load_json, startup_commands, preview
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
        header.addStretch()
        layout.addLayout(header)
        self.table = QtWidgets.QTableWidget(0,6)
        self.table.setHorizontalHeaderLabels(["Axis ID","Relative (0/1)","DAQ samples","Time (ms)","Position","Velocity"])
        layout.addWidget(self.table)
        buttons = QtWidgets.QHBoxLayout()
        for title, cb in [("Add point",self.add_point),("Remove point",self.remove_point),
                          ("Load file",self.open_file),("Save JSON",self.save_file),
                          ("Export IOC commands",self.export),("Preview",self.show_preview),
                          ("Load to IOC",self.load_ioc)]:
            b=QtWidgets.QPushButton(title)
            b.clicked.connect(cb)
            if title=="Load to IOC":
                b.setEnabled(bool(prefix) and not protected)
            buttons.addWidget(b)
        layout.addLayout(buttons)
        self.status=QtWidgets.QLabel("Load does not initiate motion.")
        layout.addWidget(self.status)
        axis=next(iter(axes), "0")
        self.append_row([axis,1,0,0,0,0])
        self.append_row([axis,1,0,1000,0,0])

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
        for r in range(self.table.rowCount()):
            vals=[self.table.item(r,c).text() for c in range(6)]
            i,rel,samples=map(int,vals[:3])
            a=axes.setdefault(i,dict(axis=i,relative=rel,samples=samples,points=[]))
            if (a["relative"],a["samples"])!=(rel,samples):
                raise ValueError("Inconsistent axis header")
            a["points"].append(list(map(float,vals[3:])))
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
            self.ident.setValue(d["id"])
            self.table.setRowCount(0)
            for a in d["axes"]:
                for p in a["points"]: self.append_row([a["axis"],a["relative"],a["samples"],*p])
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
                rows=preview(a["points"])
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
