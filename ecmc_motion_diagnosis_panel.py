"""Non-modal, read-only axis diagnosis, scoped to the popup lifetime."""
from collections import deque
import time
from qt_compat import QtCore, QtGui, QtWidgets
from ecmc_pv_subscriptions import shared_subscriptions
from ecmc_motion_diagnosis import NATIVE_KEYS, MOTOR_KEYS, diagnose_motion

class ContextSignals(QtCore.QObject):
    finished=QtCore.Signal(object,object) if hasattr(QtCore,"Signal") else QtCore.pyqtSignal(object,object)

class ContextTask(QtCore.QRunnable):
    def __init__(self,loader):
        super().__init__()
        self.loader=loader
        self.signals=ContextSignals()
    def run(self):
        try:
            names,notes=self.loader()
        except Exception as ex:
            names,notes={},["Cross-object discovery failed: "+str(ex)]
        self.signals.finished.emit(names,notes)

class MotionDiagnosis(QtWidgets.QDialog):
    def __init__(self,base,motor=False,context=None,demo_value=None,on_plot=None,parent=None,context_loader=None):
        super().__init__(parent)
        self.setWindowTitle("Motion diagnosis — "+base)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose,True)
        self.resize(790,460)
        self.base,self.motor,self.demo_value,self.on_plot=base,motor,demo_value,on_plot
        self.names={k:base+k for k in NATIVE_KEYS+(MOTOR_KEYS if motor else ())}
        self.names.update(context or {})
        self.leases={}
        self.history=deque(maxlen=120)
        self.events=deque(maxlen=100)
        self.last={}
        self.findings=[]
        self._signature=None
        self.frozen=False
        self.context_loader=context_loader
        self._context_task=None
        self._pending_context=None
        self._context_started=False
        self._closed=False
        layout=QtWidgets.QVBoxLayout(self)
        self.summary=QtWidgets.QLabel("Waiting for PV samples")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.freeze_status=QtWidgets.QLabel("Live — updating every 400 ms")
        layout.addWidget(self.freeze_status)
        self.context_status=QtWidgets.QLabel("Cross-object discovery pending" if context_loader else "Axis-local diagnosis")
        self.context_status.setWordWrap(True)
        layout.addWidget(self.context_status)
        self.tabs=QtWidgets.QTabWidget()
        layout.addWidget(self.tabs,1)
        self.table=QtWidgets.QTableWidget(0,4)
        self.table.setHorizontalHeaderLabels(("Priority","Finding","Explanation","Evidence"))
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.verticalHeader().hide()
        for col in (0,1):self.table.horizontalHeader().setSectionResizeMode(col,QtWidgets.QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2,QtWidgets.QHeaderView.Stretch)
        self.table.setColumnWidth(3,180)
        self.tabs.addTab(self.table,"Diagnosis")
        self.log=QtWidgets.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.tabs.addTab(self.log,"Observed transitions")
        self.values=QtWidgets.QPlainTextEdit()
        self.values.setReadOnly(True)
        self.tabs.addTab(self.values,"PV evidence")
        self.tabs.currentChanged.connect(self._refresh_evidence)
        buttons=QtWidgets.QHBoxLayout()
        self.freeze_button=QtWidgets.QPushButton("Freeze")
        self.freeze_button.setCheckable(True)
        self.freeze_button.toggled.connect(self._set_frozen)
        buttons.addWidget(self.freeze_button)
        if on_plot:
            trend=QtWidgets.QPushButton("Trend selected evidence")
            trend.clicked.connect(self.trend)
            buttons.addWidget(trend)
        buttons.addStretch()
        close=QtWidgets.QPushButton("Close")
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        note=QtWidgets.QLabel("Read-only • Asynchronous CA samples • Not a motion permission or safety check")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.timer=QtCore.QTimer(self)
        self.timer.setInterval(400)
        self.timer.timeout.connect(self.tick)

    def showEvent(self,event):
        super().showEvent(event)
        self._subscribe()
        if self.context_loader and not self._context_started:
            self._context_started=True
            self._context_task=ContextTask(self.context_loader)
            self._context_task.signals.finished.connect(self._context_ready,QtCore.Qt.QueuedConnection)
            QtCore.QThreadPool.globalInstance().start(self._context_task)
        if not self.frozen:
            self.timer.start()
            self.tick()

    def _subscribe(self):
        if self.demo_value is None:
            for name in set(self.names.values()):
                if name not in self.leases:
                    try:self.leases[name]=shared_subscriptions.acquire(name)
                    except Exception:pass
    def _context_ready(self,names,notes):
        self._context_task=None
        if self._closed:return
        if self.frozen:
            self._pending_context=(names,notes)
            return
        self._apply_context(names,notes)

    def _apply_context(self,names,notes):
        self.names.update(names)
        self.context_status.setText(f"Cross-object PVs: {len(names)}"+(" · "+"; ".join(notes) if notes else ""))
        if self.isVisible():
            self._subscribe()
            self.tick()

    def pause(self):
        self.timer.stop()
        for lease in self.leases.values():lease.close()
        self.leases.clear()
        self.history.clear()
        if not self.frozen:
            self.last.clear()

    def hideEvent(self,event):
        self.pause()
        super().hideEvent(event)

    def closeEvent(self,event):
        self._closed=True
        self.pause()
        super().closeEvent(event)

    def _set_frozen(self,frozen):
        self.frozen=bool(frozen)
        self.freeze_button.setText("Resume live" if frozen else "Freeze")
        if frozen:
            self.timer.stop()
            self.freeze_status.setText("FROZEN — "+time.strftime("%Y-%m-%d %H:%M:%S")+" (display held)")
            self.freeze_status.setStyleSheet("font-weight:bold;color:#b7791f")
            self._refresh_evidence()
        else:
            # Never infer motion or transitions across an unobserved interval.
            self.history.clear()
            self.last.clear()
            self.events.append(time.strftime("%H:%M:%S")+"  Live updates resumed (observation gap)")
            self.log.setPlainText("\n".join(self.events))
            self.freeze_status.setText("Live — updating every 400 ms")
            self.freeze_status.setStyleSheet("")
            if self._pending_context is not None:
                names,notes=self._pending_context
                self._pending_context=None
                self._apply_context(names,notes)
            if self.isVisible():
                self.timer.start()
                self.tick()

    def _refresh_evidence(self,*_):
        if self.tabs.currentWidget() is self.values:
            self.values.setPlainText("\n".join(pv+" = "+str(self.last.get(k)) for k,pv in self.names.items()))

    def read(self,k,pv):
        if self.demo_value is not None:
            return self.demo_value(pv) if not k.startswith("@") else None
        lease=self.leases.get(pv)
        snap=lease.snapshot() if lease else {}
        return snap.get("value") if snap.get("connected") and snap.get("received") is not None and snap.get("severity")!=3 else None

    def tick(self):
        if self.frozen or not self.isVisible():return
        samples={k:self.read(k,pv) for k,pv in self.names.items()}
        self.history.append((time.monotonic(),samples))
        watched=("-ErrId","-WrnId","-InRT","-Blocked","-EnaAct","-EnaCmd-RB","-Busy","-Moving","-AtTarget","-Homed","-TrjSrcTyp-RB","-SeqState","-SumIlockFwd","-SumIlockBwd",".SPMG",".DMOV","@master_ok","@domain_complete")
        changed=False
        for k in tuple(watched)+tuple(k for k in samples if k.startswith(("@sm:","@master:","@slave:","@ds402:")) or (k.startswith("@terminal:") and k.endswith("Alrm"))):
            if k in samples and k in self.last and samples[k]!=self.last[k]:
                self.events.append(time.strftime("%H:%M:%S")+"  "+self.names[k]+": "+str(self.last[k])+" → "+str(samples[k]))
                changed=True
        self.last=samples
        if changed:self.log.setPlainText("\n".join(self.events))
        rows=diagnose_motion(samples,self.history,self.motor)
        self.findings=rows
        count=sum(v is not None for v in samples.values())
        first=rows[0] if rows else ("Info","Waiting","",())
        self.summary.setText(("DEMO · " if self.demo_value is not None else "")+first[1]+" — "+first[2]+f" ({count}/{len(samples)} PVs available)")
        colors={"Fault":"#c43c3c","Blocked":"#c43c3c","Possible":"#b7791f","Warning":"#b7791f","Unknown":"#89939e","Info":"#287bc0"}
        self.summary.setStyleSheet("font-weight:bold;color:"+colors[first[0]])
        signature=tuple((level,title,detail,tuple((k,str(samples.get(k))) for k in keys)) for level,title,detail,keys in rows)
        if signature!=self._signature:
            self._signature=signature
            self.table.setRowCount(len(rows))
            for i,(level,title,detail,keys) in enumerate(rows):
                evidence="\n".join(k+" = "+str(samples.get(k)) for k in keys)
                for j,text in enumerate((level,title,detail,evidence)):
                    item=QtWidgets.QTableWidgetItem(text)
                    item.setToolTip(text if j!=3 else "\n".join(self.names.get(k,k)+" = "+str(samples.get(k)) for k in keys))
                    if j==0:item.setForeground(QtGui.QColor(colors[level]))
                    self.table.setItem(i,j,item)
            self.table.resizeRowsToContents()
        self._refresh_evidence()

    def trend(self):
        i=self.table.currentRow()
        if self.on_plot and 0<=i<len(self.findings):
            names=[self.names[k] for k in self.findings[i][3] if k in self.names and isinstance(self.last.get(k),(int,float))]
            if names:self.on_plot(names)
