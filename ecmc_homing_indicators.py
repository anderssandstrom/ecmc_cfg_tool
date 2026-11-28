"""Live homing indications, without inferring undocumented sequence phases."""
from qt_compat import QtCore, QtWidgets

class HomingIndicators(QtWidgets.QGroupBox):
    def __init__(self):
        super().__init__("Homing status")
        layout=QtWidgets.QGridLayout(self)
        layout.setContentsMargins(4,2,4,2)
        layout.setSpacing(2)
        self.items={}
        for i,(key,title) in enumerate((("back","◀ Limit"),("home","⌂ Home switch"),("forward","Limit ▶"),
                                       ("active","↔ Homing"),("homed","✓ Homed"),("error","! Error"))):
            w=QtWidgets.QLabel(title)
            w.setAlignment(QtCore.Qt.AlignCenter)
            layout.addWidget(w,i//3,i%3)
            self.items[key]=(title,w)
        self.state=QtWidgets.QLabel("Sequence: —")
        layout.addWidget(self.state,2,0,1,3)
        self.update_samples({})

    def update_samples(self,s):
        def bit(key,invert=False):
            v=s.get(key)
            return (v==0 if invert else v==1) if v in (0,1) else None
        cmd,busy=s.get("-MtnCmd"),s.get("-Busy")
        active=(cmd==10 and busy==1) if cmd is not None and busy in (0,1) else None
        error=s.get("-ErrId")
        values={"back":bit("-LimBwd",True),"home":bit("-HomeSwitch"),"forward":bit("-LimFwd",True),
                "active":active,"homed":bit("-Homed"),"error":error!=0 if error is not None else None}
        for key,(title,w) in self.items.items():
            v=values[key]
            color=("#c43c3c" if key in ("error","back","forward") else "#b7791f" if key=="home" else "#26804b") if v else ""
            text=title+(" · ON" if v is True else " · OFF" if v is False else " · ?")
            if w.text()!=text: w.setText(text)
            style="padding: 2px; border: 1px solid #89939e; border-radius: 3px;"+(f"background: {color}; color: white;" if color else "")
            if w.styleSheet()!=style: w.setStyleSheet(style)
        seq=s.get("-SeqState")
        self.state.setText("Sequence: "+("—" if seq is None else str(seq))+" · "+("Homing active" if active is True else "Homed" if values["homed"] is True else "Not homed" if values["homed"] is False else "Status unavailable"))
