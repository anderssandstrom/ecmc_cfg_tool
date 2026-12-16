"""Dense, visibility-scoped native IOC overview cards."""
from qt_compat import QtCore, QtWidgets
from ecmc_pv_subscriptions import shared_subscriptions
from ecmc_axis_diagnostics import axis_status_value, format_axis_value
from ecmc_axis_write import AxisWriteTask
from ecmc_axis_position import KillTask
from ecmc_hardware_catalog import hardware_pvs
from collections import deque
from qt_compat import QtGui
import math
import re

class MiniTrend(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.history=deque(maxlen=100)
        self.setFixedHeight(64)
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
        self.layout_.setContentsMargins(2,2,2,2)
        self.layout_.setSpacing(1)
        self.labels={}
        self.flags={}
        self.values={}
        head=QtWidgets.QLabel(title)
        head.setToolTip(title)
        head.setAlignment(QtCore.Qt.AlignCenter)
        head.setStyleSheet("font-weight:bold")
        head.setSizePolicy(QtWidgets.QSizePolicy.Ignored,QtWidgets.QSizePolicy.Preferred)
        self.layout_.addWidget(head)
        self.expert=QtWidgets.QPushButton("Expert")
        self.expert.clicked.connect(lambda checked=False:expert())
    def field(self,key,caption,flag=False):
        row=QtWidgets.QHBoxLayout()
        row.setSpacing(1)
        label=QtWidgets.QLabel(caption)
        label.setToolTip(key)
        label.setSizePolicy(QtWidgets.QSizePolicy.Ignored,QtWidgets.QSizePolicy.Preferred)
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
                label.setText(str(value) if isinstance(value,int) else format_axis_value(value,6))
            label.setToolTip(key+": "+str(value))

class AxisCard(Card):
    def __init__(self,axis,expert,demo):
        self.base=axis["motor"]
        super().__init__(axis.get("name") or self.base,116,expert)
        self.demo=demo
        self.protected=True
        self.tasks=set()
        self.pending=None
        self.controls=[]
        self.stop_pool=QtCore.QThreadPool(self)
        self.stop_pool.setMaxThreadCount(1)
        self.actual=QtWidgets.QLabel("—")
        self.actual.setAlignment(QtCore.Qt.AlignCenter)
        self.actual.setStyleSheet("font-size:13px;font-weight:bold;color:#215bb5")
        self.layout_.addWidget(self.actual)
        self.state=QtWidgets.QLabel("UNKNOWN")
        self.state.setAlignment(QtCore.Qt.AlignCenter)
        self.layout_.addWidget(self.state)
        self.field("-TgtPosCmd","Target")
        self.field("-VelAct","Velocity")
        self.message=QtWidgets.QLabel("")
        self.message.setWordWrap(True)
        self.message.hide()
        self.layout_.addWidget(self.message)
        self.expert.setToolTip("Open full axis expert")
        self.row(self.button("KILL",self.kill,True),self.button("STOP",self.stop,True),self.expert)
        self.keys=set(self.labels)|{"-PosAct","-TgtPosCmd.EGU","-ErrId","-MsgTxt","-Blocked","-EnaAct","-Busy","-Homed","-AtTarget","-LimFwd","-LimBwd","-SumIlockFwd","-SumIlockBwd"}
    def row(self,*widgets):
        row=QtWidgets.QHBoxLayout()
        row.setSpacing(1)
        for w in widgets:
            w.setMinimumWidth(0)
            w.setSizePolicy(QtWidgets.QSizePolicy.Ignored,QtWidgets.QSizePolicy.Fixed)
            row.addWidget(w,1)
        self.layout_.addLayout(row)
    def button(self,text,fn,stop=False):
        b=QtWidgets.QPushButton(text)
        b.clicked.connect(lambda checked=False:fn())
        if stop: b.setStyleSheet("background:"+("#ac2222" if text=="KILL" else "#a95c10")+";color:white;font-weight:bold")
        else: self.controls.append(b)
        return b
    def update_controls(self):
        allowed=not self.protected and not self.tasks and self.values.get("-ErrId") is not None and self.isVisible() and not self.demo
        for b in self.controls: b.setEnabled(allowed)
    def refresh(self,values):
        super().refresh(values)
        pos=values.get("-PosAct")
        unit=values.get("-TgtPosCmd.EGU") or ""
        text=f"{pos:.4f}" if isinstance(pos,(int,float)) and math.isfinite(pos) else format_axis_value(pos,7)
        self.actual.setText(text+(" "+str(unit) if unit and pos is not None else ""))
        self.actual.setToolTip(str(pos)+" "+str(unit))
        err=values.get("-ErrId")
        blocked=values.get("-Blocked")
        limits=any(axis_status_value(k,values.get(k))==1 for k in ("-LimFwd","-LimBwd","-SumIlockFwd","-SumIlockBwd"))
        if err is not None and err!=0: state,color="ERROR","#a92323"
        elif blocked==1: state,color="BLOCKED","#a92323"
        elif limits: state,color="LIMIT / ILK","#a92323"
        elif err is None or blocked is None or values.get("-EnaAct") is None: state,color="UNKNOWN","#626b75"
        elif values.get("-EnaAct")==0: state,color="DISABLED","#626b75"
        elif values.get("-Busy")==1: state,color="BUSY","#b37612"
        elif values.get("-Homed")==0: state,color="NOT HOMED","#b37612"
        elif values.get("-AtTarget")==1: state,color="AT TARGET","#287544"
        else: state,color="ENABLED","#626b75"
        self.state.setText(state)
        self.state.setStyleSheet("background:"+color+";color:white;font-weight:bold;padding:1px")
        self.state.setToolTip("\\n".join(k+": "+str(values.get(k)) for k in sorted(self.keys)))
        if not self.tasks:
            self.message.setText(str(values.get("-MsgTxt") or "") if err else "")
            self.message.setVisible(bool(self.message.text()))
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
                self.message.show()
                if stop: QtWidgets.QMessageBox.warning(self,"Stop not confirmed",error)
            self.update_controls()
        task.signals.finished.connect(done)
        self.update_controls()
        (self.stop_pool if stop else QtCore.QThreadPool.globalInstance()).start(task)
    def stop(self):
        self.cancel()
        self.launch(AxisWriteTask(self.base+"-StpCmd",(1,)),True)
    def kill(self):
        self.cancel()
        self.launch(KillTask(self.base,True),True)

def compact_hardware_signals(pairs):
    """Select process values and explicit alarms from catalog, never raw command words."""
    names=dict(pairs)
    selected=[]
    for key,pv in pairs:
        if key in ("Online","Operational"):
            selected.append((key,pv,"OP" if key=="Operational" else key,"health"))
            continue
        if re.fullmatch(r"(?:BI|BO)\d+(?:-RB)?",key):
            if key.startswith("BO") and not key.endswith("-RB") and key+"-RB" in names: continue
            selected.append((key,pv,key.replace("-RB",""),"bit"))
            continue
        if re.fullmatch(r"(?:AI|AO)\d+(?:-RB)?",key):
            if key.startswith("AO") and not key.endswith("-RB") and key+"-RB" in names: continue
            selected.append((key,pv,key.replace("-RB",""),False))
            continue
        channel,sep,signal=key.partition("-")
        if not sep: signal=channel
        elif not re.fullmatch(r"(?:Drv|Enc|AI|AO|BO|BI|Ch|Chan)\d+",channel,re.I): continue
        if signal.endswith("Alrm") or signal in ("Overrange","Underrange","NotValid"):
            selected.append((key,pv,key,"alarm"))
            continue
        captions={"PosAct":"Pos","VelAct":"Vel","Spd-RB":"Vel","TrqAct":"Trq","CurAct":"I","VltAct":"U","VoltAct":"U","TmpAct":"Temp","Value":"Val","RB":"RB","RdyStat":"Rdy","Rdy":"Rdy","DS402State":"State","Load":"Load"}
        if signal not in captions: continue
        if signal=="Spd-RB" and channel+"-VelAct" in names: continue
        if signal=="Rdy" and channel+"-RdyStat" in names: continue
        short=channel.replace("Drv","D").replace("Enc","E") if sep else ""
        selected.append((key,pv,(short+" "+captions[signal]).strip(),"ready" if signal in ("Rdy","RdyStat") else False))
    return selected

class HardwareCard(Card):
    def __init__(self,title,signals,expert):
        super().__init__(title,116,expert)
        self.setFixedHeight(200)
        self.signals=signals
        self.tiles={}
        self.health=QtWidgets.QLabel("UNKNOWN")
        self.health.setAlignment(QtCore.Qt.AlignCenter)
        self.layout_.addWidget(self.health)
        # Keep the header and Expert button fixed; unusually rich terminals
        # can scroll their process values within the standard card size.
        card_layout=self.layout_
        content=QtWidgets.QWidget()
        self.layout_=QtWidgets.QVBoxLayout(content)
        self.layout_.setContentsMargins(0,0,0,0)
        self.layout_.setSpacing(1)
        self.layout_.setAlignment(QtCore.Qt.AlignTop)
        bits=[(k,c) for k,_,c,f in signals if f=="bit"]
        if bits:
            grid=QtWidgets.QGridLayout()
            grid.setSpacing(1)
            for i,(key,caption) in enumerate(bits):
                tile=QtWidgets.QLabel(caption[-2:])
                tile.setMinimumHeight(18)
                tile.setSizePolicy(QtWidgets.QSizePolicy.Expanding,QtWidgets.QSizePolicy.Fixed)
                tile.setAlignment(QtCore.Qt.AlignCenter)
                tile.setToolTip(key)
                grid.addWidget(tile,i//4,i%4)
                self.tiles[key]=tile
            self.layout_.addLayout(grid)
            io=QtWidgets.QLabel(" / ".join(sorted({c[:2] for _,c in bits})))
            io.setAlignment(QtCore.Qt.AlignCenter)
            self.layout_.insertWidget(0,io)
        order={"PosAct":0,"DS402State":1,"Rdy":2,"RdyStat":2,"VelAct":3,"Spd-RB":3,"CurAct":4,"TrqAct":5,"VltAct":6,"VoltAct":6,"TmpAct":7}
        fields=[(k,c,f) for k,_,c,f in signals if not f or f=="ready"]
        fields.sort(key=lambda item:(order.get(item[0].partition("-")[2],3),item[0]))
        for key,caption,flag in fields:
            self.field(key,caption,flag)
            if key.endswith("-PosAct"):
                self.labels[key].setStyleSheet("font-weight:bold;color:#215bb5")
        self.channel_status={}
        for channel in sorted({k.partition("-")[0] for k,_,_,f in signals if f=="alarm" and re.fullmatch(r"(Drv|Enc)\d+",k.partition("-")[0])}):
            label=QtWidgets.QLabel(channel.replace("Drv","D").replace("Enc","E")+" ?")
            label.setAlignment(QtCore.Qt.AlignCenter)
            self.layout_.insertWidget(0,label)
            self.channel_status[channel]=label
        self.layout_=card_layout
        process=QtWidgets.QScrollArea()
        process.setFrameShape(QtWidgets.QFrame.NoFrame)
        process.setWidgetResizable(True)
        process.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        process.setWidget(content)
        self.layout_.addWidget(process,1)
        self.layout_.addWidget(self.expert)
    def refresh(self,values):
        super().refresh(values)
        faults=[k for k,_,_,f in self.signals if f=="alarm" and values.get(k)==1]
        missing=[k for k,_,_,f in self.signals if f=="alarm" and values.get(k) is None]
        if faults: state,color="ALARM","#a92323"
        elif values.get("Online")==0: state,color="OFFLINE","#a92323"
        elif values.get("Operational")==0: state,color="NOT OP","#a92323"
        elif values.get("Online")!=1 or values.get("Operational")!=1: state,color="UNKNOWN","#626b75"
        elif missing: state,color="OP / ?","#8b691e"
        else: state,color="OP","#287544"
        self.health.setText(state)
        self.health.setStyleSheet("background:"+color+";color:white;font-weight:bold;padding:1px")
        self.health.setToolTip("\\n".join(faults or (["Unavailable: "+k for k in missing] if missing else [state])))
        for channel,label in self.channel_status.items():
            keys=[k for k,_,_,f in self.signals if f=="alarm" and k.startswith(channel+"-")]
            active=[k for k in keys if k in faults]
            unknown=any(k in missing for k in keys)
            state,color=("ALARM","#a92323") if active else ("?","#626b75") if unknown else ("OK","#287544")
            label.setText(channel.replace("Drv","D").replace("Enc","E")+" "+state)
            label.setStyleSheet("background:"+color+";color:white;padding:1px")
            label.setToolTip("\n".join(active or keys))
        for key,tile in self.tiles.items():
            v=values.get(key)
            prefix=key.removesuffix("-RB")+"-"
            alarm=any(k.startswith(prefix) for k in faults)
            color="#a92323" if alarm else "#287544" if v==1 else "#777777" if v==0 else "#454d58"
            tile.setStyleSheet("background:"+color+";color:white;padding:1px")
            tile.setToolTip(key+": "+str(v)+"\\n"+"\\n".join(k for k in faults if k.startswith(prefix)))

class CompactOverview(QtWidgets.QWidget):
    def __init__(self,objects,prefix,master,expert,axis=False,demo=False):
        super().__init__()
        self.demo=demo
        self.axis=axis
        self.cards=[]
        self.leases={}
        self.setStyleSheet("QLabel,QPushButton,QLineEdit,QComboBox {font-size:10px;} QPushButton,QLineEdit,QComboBox {padding:1px;min-height:14px;min-width:0px;}")
        outer=QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(2,2,2,2)
        self.scroll=QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        outer.addWidget(self.scroll)
        body=QtWidgets.QWidget()
        self.grid=QtWidgets.QGridLayout(body)
        self.grid.setContentsMargins(2,2,2,2)
        self.grid.setSpacing(2)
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
                signals=compact_hardware_signals(hardware_pvs(prefix,m,obj["id"],candidates))
                card=HardwareCard("s"+str(obj["id"])+" "+str(obj.get("name","")),signals,lambda o=obj:expert(o))
                pairs={key:pv for key,pv,_,_ in signals}
            self.cards.append((obj,card,pairs,None))
        self.timer=QtCore.QTimer(self)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self.tick)
        self.columns=0
        self.scroll.viewport().installEventFilter(self)
        self.reflow()
    def fit_window(self,screen=None):
        """Initial standalone geometry only; subsequent resizing is manual."""
        self.ensurePolished()
        self.layout().activate()
        for _,card,_,_ in self.cards:
            card.ensurePolished()
            card.layout().activate()
        if screen is None:
            screen=QtWidgets.QApplication.primaryScreen()
        available=screen.availableGeometry()
        max_width=max(118,available.width()-48)
        max_height=max(100,available.height()-80)
        count=max(1,len(self.cards))
        height=max((max(card.minimumHeight(),card.sizeHint().height()) for _,card,_,_ in self.cards),default=100)
        frame=2*self.scroll.frameWidth()+10
        columns=max(1,min(count,(max_width-frame+2)//118))
        rows=(count+columns-1)//columns
        scrollbar=self.scroll.style().pixelMetric(QtWidgets.QStyle.PM_ScrollBarExtent)
        if rows*(height+2)-2+frame>max_height:
            columns=max(1,min(count,(max_width-frame-scrollbar+2)//118))
            rows=(count+columns-1)//columns
        wanted_height=rows*(height+2)-2+frame
        width=columns*118-2+frame+(scrollbar if wanted_height>max_height else 0)
        self.resize(min(width,max_width),min(wanted_height,max_height))

    def reflow(self):
        columns=max(1,min(len(self.cards) or 1,(self.scroll.viewport().width()-2)//118))
        if columns==self.columns:return
        self.columns=columns
        for _,card,_,_ in self.cards: self.grid.removeWidget(card)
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
