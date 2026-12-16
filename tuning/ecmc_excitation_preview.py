"""Offline excitation preview for the Motion Analysis workspace."""
from qt_compat import QtCore, QtWidgets
from ecmc_tuning_qt import Trend


class ExcitationPreview(QtWidgets.QWidget):
    def __init__(self,parent=None):
        super().__init__(parent)
        layout=QtWidgets.QVBoxLayout(self)
        self.notice=QtWidgets.QLabel('Under construction — not in use. Offline preview only; no motion execution.')
        self.notice.setWordWrap(True)
        self.notice.setStyleSheet('font-weight: bold;')
        layout.addWidget(self.notice)
        self.mode=QtWidgets.QComboBox()
        for label,key in (("Step response","step"),("Single sine","sine"),
                          ("Stepped sine","stepped"),("Chirp","chirp"),("PRBS","prbs")):
            self.mode.addItem(label,key)
        row=QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Excitation"))
        row.addWidget(self.mode)
        row.addStretch()
        layout.addLayout(row)
        grid=QtWidgets.QGridLayout()
        self.fields={}
        self.labels={}
        for i,(key,label,default) in enumerate((
                ("fs","Sample rate [Hz]","1000"),("amplitude","Amplitude [EGU]","0.05"),
                ("duration","Duration [s]","10"),("frequency","Start frequency / bit rate [Hz]","1"),
                ("end","End frequency [Hz]","40"),("count","Frequency count","10"),
                ("settle","Settle cycles","5"),("measure","Measurement cycles","10"),
                ("gap","Gap [s]","1"))):
            field=QtWidgets.QLineEdit(default)
            caption=QtWidgets.QLabel(label)
            grid.addWidget(caption,i//3*2,i%3)
            grid.addWidget(field,i//3*2+1,i%3)
            self.fields[key]=field
            self.labels[key]=caption
        layout.addLayout(grid)
        self.plot=Trend([("command","Relative command","#287bc0")])
        self.plot.setMinimumHeight(250)
        layout.addWidget(self.plot,1)
        self.info=QtWidgets.QLabel("Offline preview only. No motion commands are sent.")
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        btn=QtWidgets.QPushButton("Preview waveform")
        btn.clicked.connect(self.preview)
        layout.addWidget(btn)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self._mode_changed()

    def _mode_changed(self,*_):
        mode=self.mode.currentData()
        shown={"fs","amplitude"}
        if mode!="stepped": shown.add("duration")
        if mode!="step": shown.add("frequency")
        if mode in ("stepped","chirp"): shown.add("end")
        if mode=="stepped": shown.update(("count","settle","measure","gap"))
        for key,field in self.fields.items():
            field.setVisible(key in shown)
            self.labels[key].setVisible(key in shown)

    def preview(self):
        try:
            import numpy as np
            from autotune.excitation import stepped_sine,waveform
            def val(key): return float(self.fields[key].text())
            mode=self.mode.currentData()
            if mode=="stepped":
                count=int(self.fields["count"].text())
                start,end=val("frequency"),val("end")
                if not 1<=count<=1000 or not 0<start<=end:
                    raise ValueError("Invalid frequency range or count")
                t,u,_=stepped_sine(val("fs"),np.geomspace(start,end,count),val("amplitude"),
                                   val("settle"),val("measure"),val("gap"))
            else:
                frequency=val("frequency") if mode!="step" else 1.
                end=val("end") if mode=="chirp" else frequency
                t,u=waveform(mode,val("fs"),val("amplitude"),val("duration"),frequency,end)
            self.plot.clear()
            self.plot.history=max(.001,float(t[-1]))
            # Retain peaks within time buckets for display only; analysis data untouched.
            stride=max(1,int(np.ceil(len(t)/15000)))
            for start in range(0,len(t),stride):
                block=u[start:start+stride]
                for i in sorted(set((start+int(np.argmin(block)),start+int(np.argmax(block))))):
                    self.plot.append("command",float(t[i]),float(u[i]))
            self.plot.freeze(True)
            self.plot.update()
            self.info.setText(f"Offline preview · {len(t)} samples · {len(t)/val('fs'):.3g} s · "
                              f"range {min(u):.5g} to {max(u):.5g} EGU. Execution backend not connected.")
        except Exception as ex:
            self.info.setText("Preview failed: "+str(ex))
