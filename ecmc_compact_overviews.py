"""Dense, visibility-scoped native IOC overview cards."""
from qt_compat import QtCore, QtWidgets
from ecmc_pv_subscriptions import shared_subscriptions
from ecmc_axis_diagnostics import axis_status_value, format_axis_value
from ecmc_axis_write import AxisWriteTask
from ecmc_axis_position import PositionTask, TweakTask, HomeTask, KillTask
from ecmc_hardware_catalog import hardware_views, GENERIC
from collections import deque
from qt_compat import QtGui
import math

class MiniTrend(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.history=deque(maxlen=100)
        self.setFixedHeight(76)
    def append(self,value):
        try:
            value=float(value)
            if not math.isfinite(value): value=None
        except (ValueError,TypeError): value=None
        self.history.append(value)
        self.update()
    def paintEvent(self,event):
        p=QtGui.QPainter(self)
        p.fillRect(self.rect(),self.palette().base())
        values=[v for v in self.history if v is not None]
        if not values:
            p.drawText(self.rect(),QtCore.Qt.AlignCenter,"No data")
            return
        lo,hi=min(values),max(values)
        pad=max((hi-lo)*.1,abs(hi)*1e-8,1e-9)
        lo,hi=lo-pad,hi+pad
        p.setPen(self.palette().text().color())
        p.drawText(2,11,format(hi,'.5g'))
        p.drawText(2,self.height()-2,format(lo,'.5g'))
        p.setPen(QtGui.QPen(QtGui.QColor("#26804b"),1.4))
        prev=None
        for i,v in enumerate(self.history):
            point=None if v is None else QtCore.QPointF(45+(self.width()-48)*(i+100-len(self.history))/99,(self.height()-4)*(hi-v)/(hi-lo)+2)
            if point is not None and prev is not None: p.drawLine(prev,point)
            prev=point

class Card(QtWidgets.QFrame):
    def __init__(self,title,width,expert):
        super().__init__()
        self.setFrameShape(QtWidgets.QFrame.StyledPanel)
        self.setFixedWidth(width)
        self.setSizePolicy(QtWidgets.QSizePolicy.Fixed,QtWidgets.QSizePolicy.Fixed)
        self.layout_=QtWidgets.QVBoxLayout(self)
        self.layout_.setContentsMargins(3,3,3,3)
        self.layout_.setSpacing(2)
        self.labels={}
        self.flags={}
        self.values={}
        head=QtWidgets.QPushButton(title)
        head.setToolTip(title+" — open expert")
        head.clicked.connect(lambda checked=False:expert())
        self.layout_.addWidget(head)
    def field(self,key,caption,flag=False):
        row=QtWidgets.QHBoxLayout()
        row.setSpacing(2)
        label=QtWidgets.QLabel(caption)
        label.setToolTip(key)
        value=QtWidgets.QLabel("—")
        value.setAlignment(QtCore.Qt.AlignRight|QtCore.Qt.AlignVCenter)
        row.addWidget(label,1)
        row.addWidget(value)
        self.layout_.addLayout(row)
        self.labels[key]=value
        if flag: self.flags[key]=flag
    def refresh(self,values):
        self.values=values
        for key,label in self.labels.items():
            value=values.get(key)
            if key in self.flags:
                value=axis_status_value(key,value)
                color="#89939e" if value not in (0,1) else ("#c43c3c" if self.flags[key]=="bad" else "#26804b") if value else "#89939e"
                label.setText("?" if value not in (0,1) else "●" if value else "○")
                label.setStyleSheet("color:"+color)
            else:
                label.setText(format_axis_value(value))
            label.setToolTip(key+": "+str(value))

class AxisCard(Card):
    def __init__(self,axis,expert,demo):
        self.base=axis["motor"]
        super().__init__(axis.get("name") or self.base,260,expert)
        self.demo=demo
        self.protected=True
        self.tasks=set()
        self.pending=None
        self.controls=[]
        self.stop_pool=QtCore.QThreadPool(self)
        self.stop_pool.setMaxThreadCount(1)
        self.selector=QtWidgets.QComboBox()
        for caption,key in (("Position","-PosAct"),("Error","-PosErr"),("Velocity","-VelAct")): self.selector.addItem(caption,key)
        self.plot=MiniTrend()
        self.selector.currentIndexChanged.connect(lambda *_:self.plot.history.clear())
        self.layout_.addWidget(self.selector)
        self.layout_.addWidget(self.plot)
        for key,caption in (("-PosAct","Actual pos"),("-TgtPosCmd","Target pos"),("-VelAct","Actual vel"),("-TgtVelCmd","Target vel")): self.field(key,caption)
        self.target=QtWidgets.QLineEdit()
        self.target.setPlaceholderText("Target")
        self.speed=QtWidgets.QLineEdit()
        self.speed.setPlaceholderText("Velocity")
        self.tweak=QtWidgets.QLineEdit()
        self.tweak.setPlaceholderText("Tweak")
        self.row(self.target,self.speed,self.button("Move",self.move))
        self.row(self.button("−",lambda:self.do_tweak(-1)),self.tweak,self.button("+",lambda:self.do_tweak(1)))
        self.row(self.button("Enable",lambda:self.write("-EnaCmd",(1,))),self.button("Disable",lambda:self.write("-EnaCmd",(0,))),self.button("Home",lambda:self.launch(HomeTask(self.base))))
        for key,caption,flag in (("-EnaAct","Enabled",True),("-Busy","Busy",True),("-Moving","Moving",True),("-AtTarget","At target",True),("-Homed","Homed",True),("-LimFwd","Fwd limit","bad"),("-LimBwd","Bwd limit","bad"),("-SumIlockFwd","Fwd interlock","bad"),("-SumIlockBwd","Bwd interlock","bad")): self.field(key,caption,flag)
        self.field("-ErrId","Error ID")
        self.message=QtWidgets.QLabel("")
        self.message.setWordWrap(True)
        self.message.setFixedHeight(26)
        self.layout_.addWidget(self.message)
        self.row(self.button("Reset",lambda:self.write("-ErrRst",(1,0))),self.button("STOP",self.stop,True),self.button("KILL",self.kill,True))
        self.keys=set(self.labels)|{"-PosErr","-MsgTxt","-TwkDstCmd"}
    def row(self,*widgets):
        row=QtWidgets.QHBoxLayout()
        row.setSpacing(2)
        for w in widgets: row.addWidget(w)
        self.layout_.addLayout(row)
    def button(self,text,fn,stop=False):
        b=QtWidgets.QPushButton(text)
        b.clicked.connect(lambda checked=False:fn())
        if stop: b.setStyleSheet("color:#c43c3c;font-weight:bold")
        else: self.controls.append(b)
        return b
    def update_controls(self):
        allowed=not self.protected and not self.tasks and self.values.get("-ErrId") is not None and self.isVisible() and not self.demo
        for b in self.controls: b.setEnabled(allowed)
    def refresh(self,values):
        super().refresh(values)
        self.plot.append(values.get(self.selector.currentData()))
        err=values.get("-ErrId")
        if err is not None:
            try: self.labels["-ErrId"].setText(hex(int(err)))
            except (ValueError,TypeError,OverflowError): pass
        if not self.tasks:
            self.message.setText(str(values.get("-MsgTxt") or ""))
        self.update_controls()
    def cancel(self):
        if self.pending is not None: self.pending.cancelled.set()
    def launch(self,task,stop=False):
        if self.demo or not self.isVisible() or (not stop and (self.protected or self.tasks or self.values.get("-ErrId") is None)): return
        self.tasks.add(task)
        if not stop and hasattr(task,"cancelled"): self.pending=task
        def done(error):
            self.tasks.discard(task)
            if self.pending is task: self.pending=None
            if error:
                self.message.setText(error)
                self.message.setToolTip(error)
                if stop: QtWidgets.QMessageBox.warning(self,"Stop not confirmed",error)
            self.update_controls()
        task.signals.finished.connect(done)
        self.update_controls()
        (self.stop_pool if stop else QtCore.QThreadPool.globalInstance()).start(task)
    def write(self,key,values):
        self.launch(AxisWriteTask(self.base+key,values))
    def move(self):
        try: self.launch(PositionTask(self.base,True,False,float(self.target.text()),float(self.speed.text())))
        except ValueError: self.message.setText("Enter target and velocity")
    def do_tweak(self,direction):
        try: self.launch(TweakTask(self.base,direction,float(self.tweak.text())))
        except ValueError: self.message.setText("Enter tweak distance")
    def stop(self):
        self.cancel()
        self.launch(AxisWriteTask(self.base+"-StpCmd",(1,)),True)
    def kill(self):
        self.cancel()
        self.launch(KillTask(self.base,True),True)

class CompactOverview(QtWidgets.QWidget):
    def __init__(self,objects,prefix,master,expert,axis=False,demo=False):
        super().__init__()
        self.demo=demo
        self.axis=axis
        self.cards=[]
        self.leases={}
        self.setStyleSheet("QLabel,QPushButton,QLineEdit,QComboBox {font-size:10px;} QPushButton,QLineEdit,QComboBox {padding:1px;min-width:0px;min-height:15px;}")
        outer=QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(2,2,2,2)
        self.scroll=QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        outer.addWidget(self.scroll)
        body=QtWidgets.QWidget()
        self.grid=QtWidgets.QGridLayout(body)
        self.grid.setContentsMargins(2,2,2,2)
        self.grid.setSpacing(3)
        self.grid.setAlignment(QtCore.Qt.AlignTop|QtCore.Qt.AlignLeft)
        self.scroll.setWidget(body)
        for obj in objects:
            if axis:
                if not obj.get("motor"): continue
                card=AxisCard(obj,lambda o=obj:expert(o),demo)
                pairs={key:card.base+key for key in card.keys}
            else:
                m=obj.get("master",master)
                candidates=[obj.get("panel"),obj.get("name")]
                overview,_=hardware_views(prefix,m,obj["id"],candidates)
                card=Card("s"+str(obj["id"])+" "+str(obj.get("name","")),126,lambda o=obj:expert(o))
                pairs={}
                for key,pv in overview:
                    if key in GENERIC and key not in ("Online","Operational"): continue
                    card.field(key,key.replace("Operational","OP"),False)
                    pairs[key]=pv
            self.cards.append((obj,card,pairs,None))
        self.timer=QtCore.QTimer(self)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self.tick)
        self.columns=0
        self.scroll.viewport().installEventFilter(self)
        self.reflow()
    def reflow(self):
        columns=max(1,self.scroll.viewport().width()//(263 if self.axis else 129))
        if columns==self.columns:return
        self.columns=columns
        for i,(_,card,_,_) in enumerate(self.cards): self.grid.addWidget(card,i//columns,i%columns,QtCore.Qt.AlignTop)
    def eventFilter(self,obj,event):
        if obj is self.scroll.viewport() and event.type()==QtCore.QEvent.Resize: self.reflow()
        return super().eventFilter(obj,event)
    def showEvent(self,event):
        super().showEvent(event)
        if not self.demo:
            for _,_,pairs,_ in self.cards:
                for pv in pairs.values():
                    if pv not in self.leases:
                        try:self.leases[pv]=shared_subscriptions.acquire(pv)
                        except Exception:pass
        self.timer.start()
        self.tick()
    def tick(self):
        for _,card,pairs,_ in self.cards:
            values={}
            for key,pv in pairs.items():
                lease=self.leases.get(pv)
                snap=lease.snapshot() if lease else {}
                values[key]=snap.get("value") if snap.get("connected") and snap.get("received") is not None and snap.get("severity")!=3 else None
            card.refresh(values)
    def set_write_protected(self,protected):
        if self.axis:
            for _,card,_,_ in self.cards:
                card.protected=bool(protected)
                if protected:card.cancel()
                card.update_controls()
    def cancel_pending_motion(self):
        if self.axis:
            for _,card,_,_ in self.cards:card.cancel()
    def pause(self):
        self.timer.stop()
        self.cancel_pending_motion()
        for lease in self.leases.values():lease.close()
        self.leases.clear()
        for _,card,_,_ in self.cards:card.refresh({})
    def hideEvent(self,event):
        self.pause()
        super().hideEvent(event)
    def closeEvent(self,event):
        self.pause()
        super().closeEvent(event)
