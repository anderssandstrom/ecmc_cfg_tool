"""Read-only simultaneous native encoder diagnostics."""
import math
from qt_compat import QtCore, QtGui, QtWidgets
from ecmc_axis_diagnostics import format_axis_value, format_engineering_value, display_decimal_places
from ecmc_pv_menu import pv_menu

FIELDS=("PosAct","VelAct","Homed","Absolute","Ready","ErrId")
def encoder_delta(position,primary):
    try:
        a,b=float(position),float(primary)
        return a-b if math.isfinite(a) and math.isfinite(b) else None
    except (TypeError,ValueError,OverflowError):
        return None

class EncoderOverview(QtWidgets.QWidget):
    def __init__(self,base,demo=False,on_plot=None,on_select=None):
        super().__init__()
        self.base,self.demo,self.on_plot=base,demo,on_plot
        self.on_select=on_select
        self.count=0
        self.primary=None
        self.pvs={}
        self.auto_precision=True
        self.decimal_places=3
        layout=QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(2,2,2,2)
        layout.setSpacing(3)
        row=QtWidgets.QHBoxLayout()
        row.setSpacing(4)
        self.mode_label=QtWidgets.QLabel("Primary: — · Mode: —")
        row.addWidget(self.mode_label)
        self.mode_select=QtWidgets.QComboBox()
        self.mode_select.addItem("Auto power",0)
        row.addWidget(self.mode_select,1)
        self.apply=QtWidgets.QPushButton("Apply")
        self.apply.setEnabled(False)
        self.apply.clicked.connect(lambda checked=False:self.on_select(self.mode_select.currentData()) if self.on_select else None)
        row.addWidget(self.apply)
        layout.addLayout(row)
        self.table=QtWidgets.QTableWidget(0,9)
        self.table.setHorizontalHeaderLabels(("Enc.","Position","Δ primary","Velocity","Home","Abs.","Ready","Error","Trend"))
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.verticalHeader().setDefaultSectionSize(max(24,self.fontMetrics().height()+8))
        self.table.setSizePolicy(QtWidgets.QSizePolicy.Expanding,QtWidgets.QSizePolicy.Fixed)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._cell_menu)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setAlternatingRowColors(True)
        for col,width in enumerate((65,100,95,85,55,50,55,75,60)):
            self.table.setColumnWidth(col,width)
        layout.addWidget(self.table)
        self._resize_table()
        self.health=QtWidgets.QLabel("Encoder status unavailable")
        self.health.setWordWrap(True)
        layout.addWidget(self.health)
        trends = QtWidgets.QHBoxLayout()
        self.trend_positions = QtWidgets.QPushButton("Trend all positions")
        self.trend_velocities = QtWidgets.QPushButton("Trend all velocities")
        for button, field in ((self.trend_positions, "PosAct"), (self.trend_velocities, "VelAct")):
            button.setEnabled(False)
            button.clicked.connect(lambda checked=False, field=field: self._trend_all(field))
            trends.addWidget(button)
        trends.addStretch()
        layout.addLayout(trends)
        note=QtWidgets.QLabel("Δ: matching units and reference only. Disable drive before changing mode.")
        note.setToolTip("Δ is a direct numerical difference; compare only encoders with matching units and coordinate references. Disable the drive before changing encoder selection mode.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.timer=QtCore.QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self._tick)

    def set_axis_state(self,count,primary,mode=None,can_select=False):
        try:
            n=int(count)
            if float(count)!=n or not 1<=n<=8: n=0
        except (TypeError,ValueError,OverflowError): n=0
        try:
            i=int(primary)
            self.primary=i if float(primary)==i and 1<=i<=n else None
        except (TypeError,ValueError,OverflowError): self.primary=None
        self.mode_label.setText(f'Primary: {self.primary if self.primary is not None else "—"} · Mode: '+('Auto power' if mode==0 else f'Enc. {int(mode)}' if mode in range(1,9) else '—'))
        self.apply.setEnabled(bool(can_select and mode is not None and n and self.on_select))
        for button in (self.trend_positions, self.trend_velocities):
            button.setEnabled(bool(self.on_plot and n))
        if n==self.count: return
        self.count=n
        self.mode_select.clear()
        self.mode_select.addItem('Auto power',0)
        for i in range(1,n+1): self.mode_select.addItem(f'Encoder {i}',i)
        if mode in range(n+1): self.mode_select.setCurrentIndex(int(mode))
        self._disconnect()
        self.table.setRowCount(n)
        self._resize_table()
        for row in range(n):
            for col in range(8):
                self.table.setItem(row,col,QtWidgets.QTableWidgetItem("—"))
            button=QtWidgets.QPushButton("Trend")
            button.setEnabled(self.on_plot is not None)
            button.clicked.connect(lambda checked=False,i=row+1:self._trend(i))
            button.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            button.customContextMenuRequested.connect(lambda pos, i=row+1, b=button: self._trend_menu(i, b, pos))
            self.table.setCellWidget(row,8,button)
        if self.isVisible(): self._connect()
        self._tick()

    def _resize_table(self):
        rows=max(1,min(8,self.table.rowCount()))
        self.table.setFixedHeight(self.table.horizontalHeader().sizeHint().height()+rows*self.table.verticalHeader().defaultSectionSize()+self.table.horizontalScrollBar().sizeHint().height()+4)

    def _cell_menu(self,pos):
        item=self.table.itemAt(pos)
        if item is None:
            return
        i=item.row()+1
        col=item.column()
        fields={1:'PosAct',3:'VelAct',4:'Homed',5:'Absolute',6:'Ready',7:'ErrId'}
        if col in fields:
            names=[self._name(i,fields[col])]
        elif col==2 and self.primary is not None:
            names=[self._name(i,'PosAct'),self._name(self.primary,'PosAct')]
        else:
            names=[self._name(i,'PosAct'),self._name(i,'VelAct')]
        pv_menu(self,self.table.viewport().mapToGlobal(pos),names,self.on_plot,self._demo_value if self.demo else None,item.text())

    def _name(self,i,field):
        return f"{self.base}-Enc0{i}-{field}"

    def _trend_all(self, field):
        if self.on_plot and self.count:
            self.on_plot([self._name(i, field) for i in range(1, self.count+1)],
                         demo_value=self._demo_value if self.demo else None)

    def _trend_menu(self, i, button, pos):
        menu = QtWidgets.QMenu(self)
        for label, fields in (("Add position to existing trend", ("PosAct",)),
                              ("Add velocity to existing trend", ("VelAct",)),
                              ("Add position and velocity", ("PosAct", "VelAct"))):
            action = menu.addAction(label)
            action.triggered.connect(lambda checked=False, fields=fields: self.on_plot(
                [self._name(i, f) for f in fields], add=True,
                demo_value=self._demo_value if self.demo else None))
        execute = getattr(menu, "exec", None) or menu.exec_
        execute(button.mapToGlobal(pos))

    def _trend(self,i):
        if self.on_plot:
            names=[self._name(i,f) for f in ("PosAct","VelAct")]
            self.on_plot(names,demo_value=self._demo_value if self.demo else None)

    def _demo_value(self,name):
        for i in range(1,self.count+1):
            for field in FIELDS:
                if name==self._name(i,field):
                    return {"PosAct":10+(i-1)*.001,"VelAct":0,"Homed":1,"Absolute":int(i>1),"Ready":1,"ErrId":0}[field]
        return None

    def set_precision(self, auto, places):
        changed = self.auto_precision != bool(auto)
        self.auto_precision, self.decimal_places = bool(auto), places
        if changed:
            self._disconnect()
            if self.isVisible(): self._connect()
        self._tick()

    def _places(self, i, field):
        value = self._read(i, field+".PREC") if self.auto_precision else None
        return display_decimal_places(value, self.decimal_places)

    def _connect(self):
        if self.demo or self.pvs: return
        try:
            from ecmc_pv_subscriptions import shared_subscriptions
            for i in range(1,self.count+1):
                for field in FIELDS + (("PosAct.PREC","VelAct.PREC") if self.auto_precision else ()):
                    name=self._name(i,field)
                    self.pvs[name]=shared_subscriptions.acquire(name)
        except Exception: pass

    def _disconnect(self):
        for pv in self.pvs.values():
            try: pv.disconnect()
            except Exception: pass
        self.pvs.clear()

    def _read(self,i,field):
        name=self._name(i,field)
        if self.demo: return 3 if field.endswith(".PREC") else self._demo_value(name)
        try:
            pv=self.pvs.get(name)
            if pv is not None:
                snap=pv.snapshot()
                if snap.get('connected') and snap.get('received') is not None and snap.get('severity')!=3:
                    return snap.get('value')
        except Exception: pass
        return None

    def _tick(self):
        if not self.isVisible(): return
        samples={i:{f:self._read(i,f) for f in FIELDS} for i in range(1,self.count+1)}
        reference=samples.get(self.primary,{}).get("PosAct")
        ready=sum(v["Ready"]==1 for v in samples.values())
        homed=sum(v["Homed"]==1 for v in samples.values())
        faults=sum(v["ErrId"] is not None and v["ErrId"]!=0 for v in samples.values())
        unknown=sum(any(v[f] is None for f in ("Ready","Homed","ErrId")) for v in samples.values())
        self.health.setText(f"Ready {ready}/{self.count} · Homed {homed}/{self.count} · Errors {faults} · Unknown {unknown}" if self.count else "Encoder status unavailable")
        for i,v in samples.items():
            values=[str(i)+(" ★" if i==self.primary else ""),v["PosAct"],
                    encoder_delta(v["PosAct"],reference),v["VelAct"]]
            values += ["Yes" if v[f]==1 else "No" if v[f]==0 else "—" for f in ("Homed","Absolute","Ready")]
            error=v["ErrId"]
            try: values.append(f"0x{int(error):X}" if error is not None else "—")
            except (ValueError,TypeError,OverflowError): values.append("—")
            for col,value in enumerate(values):
                item=self.table.item(i-1,col)
                if col in (1,2,3):
                    places = self._places(i, "VelAct" if col == 3 else "PosAct")
                    if col == 2 and self.primary is not None:
                        places = max(places, self._places(self.primary, "PosAct"))
                    text = format_engineering_value(value, places)
                else:
                    text = format_axis_value(value)
                if item.text() != text:
                    item.setText(text)
                font=item.font()
                bold = (col == 0 and i==self.primary) or col in (1,7)
                if font.bold() != bold:
                    font.setBold(bold)
                    item.setFont(font)
                if col in (1,2,3):
                    item.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                color = None
                if col == 1:
                    color = '#287bc0'
                elif col == 7:
                    color = '#89939e' if text == '—' else '#26804b' if text == '0x0' else '#c43c3c'
                elif col in (4,6):
                    color = '#26804b' if text == 'Yes' else '#b7791f' if text == 'No' else '#89939e'
                if col==0:
                    item.setToolTip("Active primary encoder" if i==self.primary else "Secondary encoder")
                if col==7 or col==6:
                    tint=QtGui.QColor("#c43c3c" if col==7 and text not in ("—","0x0") else "#d6a324" if col==6 and text=="No" else "#26804b" if (col==7 and text=="0x0") or (col==6 and text=="Yes") else "#89939e")
                    tint.setAlpha(30)
                    item.setBackground(QtGui.QBrush(tint))
                if color and item.foreground().color() != QtGui.QColor(color):
                    item.setForeground(QtGui.QColor(color))

    def showEvent(self,event):
        super().showEvent(event)
        self._connect()
        self.timer.start()
        self._tick()

    def hideEvent(self,event):
        self.timer.stop()
        self._disconnect()
        super().hideEvent(event)
