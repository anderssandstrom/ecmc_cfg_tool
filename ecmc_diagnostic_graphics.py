"""Live status graphics. No inferred sequence transitions or combined WCET."""
import math
from qt_compat import QtCore, QtWidgets, QtGui

PHASES=("IDLE","SLV_ACT","PREP_MST","WAIT_EXT","MST_MOV","WAIT_AT","WAIT_DIS","TIMEOUT")
def utilization(duration_ns, frequency_hz):
    try:
        d,f=float(duration_ns),float(frequency_hz)
        if math.isfinite(d) and math.isfinite(f) and d>=0 and f>0:
            return d*f/1e7
    except (TypeError,ValueError,OverflowError): pass
    return None

MODES=("IDLE","SLAVE","MASTER","RESET")
REASONS=("NONE","EXT_WRITE","CTRL_DISABLED","SLAVE_CMD","MASTER_CMD","SLAVE_DONE",
         "MASTER_DONE","LOST_EN_OR_ERR","SLV_SRC_FAIL","RESET_DONE","PREP_TIMEOUT","DISABLE_TIMEOUT")

def enum_name(value,names):
    if isinstance(value,str):
        value=value.strip().upper()
        if value in names: return value
    try:
        index=int(value)
        if float(value)==index and 0<=index<len(names): return names[index]
    except (TypeError,ValueError,OverflowError): pass
    return None

def state_machine_snapshot(values):
    mode=enum_name(values.get("StateCmd"),MODES)
    phase=enum_name(values.get("StatTxt"),PHASES)
    previous=enum_name(values.get("StatPrvStateTxt"),MODES)
    reason=enum_name(values.get("StatTrRsnTxt"),REASONS)
    # Stat is a bitfield, not the top-level state. Decode coherently from it
    # when available, including on IOCs with no derived text records.
    try:
        raw=int(values.get("Stat"))
        bits=raw&0xffff
        phase=next((PHASES[i+1] for i,bit in enumerate((1,2,4,8,16,32,32768)) if bits&bit),"IDLE")
        previous=MODES[(raw>>16)&3]
        code=(raw>>18)&15
        reason=REASONS[code] if code<len(REASONS) else None
    except (TypeError,ValueError,OverflowError): pass
    return mode,phase,previous,reason

class StateMachinePath(QtWidgets.QWidget):
    """Mode and phase lanes: actual StateCmd readback, not an inferred mode."""
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(190)
        self.setMaximumHeight(240)
        self.snapshot=(None,None,None,None)

    def set_snapshot(self,snapshot):
        self.snapshot=snapshot
        self.update()

    def paintEvent(self,event):
        p=QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        mode,phase,previous,reason=self.snapshot
        fg=self.palette().color(QtGui.QPalette.Text)
        muted=self.palette().color(QtGui.QPalette.Mid)
        base=self.palette().color(QtGui.QPalette.Base)
        blue=QtGui.QColor("#287bc0")
        red=QtGui.QColor("#c43c3c")
        width=self.width()
        if width<100: return
        margin=6
        def node(x,y,w,h,label,active=False,fault=False):
            rect=QtCore.QRectF(x,y,w,h)
            color=red if fault else blue
            p.setPen(QtGui.QPen(color if active else muted,2 if active else 1))
            p.setBrush(color if active else base)
            p.drawRoundedRect(rect,5,5)
            p.setPen(QtGui.QColor("white") if active else fg)
            p.drawText(rect,QtCore.Qt.AlignCenter,label)
        def arrow(x1,y1,x2,y2,active=False):
            color=blue if active else muted
            p.setPen(QtGui.QPen(color,2 if active else 1))
            p.drawLine(QtCore.QPointF(x1,y1),QtCore.QPointF(x2,y2))
            angle=math.atan2(y2-y1,x2-x1)
            p.setBrush(color)
            p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(x2,y2),
                QtCore.QPointF(x2-6*math.cos(angle-.5),y2-6*math.sin(angle-.5)),
                QtCore.QPointF(x2-6*math.cos(angle+.5),y2-6*math.sin(angle+.5))]))
        # Main state paths: IDLE <-> SLAVE, IDLE <-> MASTER, RESET -> IDLE.
        w=(width-2*margin-54)/4
        xs=[margin+i*(w+18) for i in range(4)]
        order=("SLAVE","IDLE","MASTER","RESET")
        p.setPen(fg)
        p.drawText(6,14,"Actual mode")
        for i,name in enumerate(order): node(xs[i],22,w,30,name,mode==name)
        for i in (0,1):
            left,right=order[i],order[i+1]
            arrow(xs[i]+w,31,xs[i+1],31,previous==left and mode==right)
            arrow(xs[i+1],43,xs[i]+w,43,previous==right and mode==left)
        # RESET can be commanded externally; its normal completion is IDLE.
        p.setPen(fg)
        p.drawText(6,69,"Phase / progress")
        phases=(("PREP_MST","Prepare"),("WAIT_EXT","Wait ext"),("MST_MOV","Moving"),
                ("WAIT_AT","At target"),("WAIT_DIS","Disable"))
        pw=(width-2*margin-4*12)/5
        for i,(key,label) in enumerate(phases):
            x=margin+i*(pw+12)
            node(x,78,pw,28,label,phase==key)
            if i<4: arrow(x+pw,92,x+pw+12,92)
        sw=(width-2*margin-24)/3
        for i,(key,label) in enumerate((("IDLE","Idle"),("SLV_ACT","Slave active"),("TIMEOUT","Recovery"))):
            node(margin+i*(sw+12),116,sw,28,label,phase==key,key=="TIMEOUT")
        p.setPen(fg)
        text=(f"Mode: {mode or 'Unavailable'}   ·   Phase: {phase or 'Unavailable'}")
        p.drawText(QtCore.QRectF(6,150,width-12,18),QtCore.Qt.AlignLeft,text)
        p.drawText(QtCore.QRectF(6,169,width-12,18),QtCore.Qt.AlignLeft,
                   f"Last mode transition: {previous or '—'} → {mode or '—'}   ·   {reason or '—'}")
        p.end()

class DiagnosticGraphic(QtWidgets.QGroupBox):
    def __init__(self,kind):
        super().__init__("Master / slave state machine" if kind=="state_machine" else "Timing relative to average cycle")
        self.kind=kind
        grid=QtWidgets.QGridLayout(self)
        self.items={}
        if kind=="state_machine":
            self.path=StateMachinePath()
            grid.addWidget(self.path,0,0)
            self.note=QtWidgets.QLabel("Phase steps can be skipped or revisited; external commands and faults can change mode.")
            self.note.setWordWrap(True)
            grid.addWidget(self.note,1,0)
        else:
            for i,name in enumerate(("Execution maximum","Send maximum")):
                grid.addWidget(QtWidgets.QLabel(name),i,0)
                bar=QtWidgets.QProgressBar()
                bar.setRange(0,1000)
                grid.addWidget(bar,i,1)
                self.items[name]=bar
            self.note=QtWidgets.QLabel("Separate observed maxima; not additive or a WCET guarantee.")
            self.note.setWordWrap(True)
            grid.addWidget(self.note,2,0,1,2)

    def set_values(self,values):
        if self.kind=="state_machine":
            self.path.set_snapshot(state_machine_snapshot(values))
        else:
            for name,key in (("Execution maximum","ThdExeMax"),("Send maximum","ThdSndMax")):
                value=utilization(values.get(key),values.get("ThdFrqAvg"))
                bar=self.items[name]
                bar.setValue(0 if value is None else min(1000,round(value*10)))
                bar.setFormat("Unavailable" if value is None else f"{value:.1f}%")


ASYN_BUCKETS=(("0to9","0–9"),("10to19","10–19"),("20to49","20–49"),
              ("50to79","50–79"),("80plus","80+"))

def asyn_histogram(values):
    """Window counts and timing, without treating missing PVs as zero."""
    def number(key):
        try:
            value=float(values.get(key))
            if math.isfinite(value) and value>=0:
                return value
        except (TypeError,ValueError,OverflowError):
            pass
        return None
    rows=[]
    for bucket,label in ASYN_BUCKETS:
        stem="AsynW"+bucket+"-"
        count=number(stem+"Cnt")
        rows.append((label,count,number(stem+"ExeAvg"),number(stem+"ExeMax"),
                     number(stem+"DispAvg"),number(stem+"DispMax")))
    total=sum(row[1] for row in rows) if all(row[1] is not None for row in rows) else None
    return rows,total

class AsynHistogram(QtWidgets.QGroupBox):
    """Compact graphical workload distribution using existing profiling PVs."""
    def __init__(self):
        super().__init__("Asyn workload histogram")
        grid=QtWidgets.QGridLayout(self)
        grid.setContentsMargins(6,6,6,6)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(2)
        self.items=[]
        for col,text in enumerate(("Scalars / cycle","Cycle distribution","Cycles","RT avg / max (µs)","Dispatch avg / max (µs)")):
            label=QtWidgets.QLabel(text)
            label.setWordWrap(True)
            grid.addWidget(label,0,col)
        for i,(_,label) in enumerate(ASYN_BUCKETS,1):
            grid.addWidget(QtWidgets.QLabel(label),i,0)
            bar=QtWidgets.QProgressBar()
            bar.setRange(0,1000)
            bar.setTextVisible(True)
            bar.setFixedHeight(18)
            bar.setMinimumWidth(90)
            grid.addWidget(bar,i,1)
            cells=[]
            for col in (2,3,4):
                cell=QtWidgets.QLabel("—")
                cell.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                grid.addWidget(cell,i,col)
                cells.append(cell)
            self.items.append((bar,*cells))
        grid.setColumnStretch(1,1)
        self.note=QtWidgets.QLabel()
        self.note.setWordWrap(True)
        grid.addWidget(self.note,6,0,1,5)
        self.set_values({})

    def set_values(self,values):
        rows,total=asyn_histogram(values)
        active=values.get("AsynProfile")
        try: active=float(active)==1
        except (TypeError,ValueError,OverflowError): active=False
        def timing(avg,maximum,count):
            if not count or avg is None or maximum is None: return "—"
            return f"{avg/1000:.2f} / {maximum/1000:.2f}"
        for index,((bar,count_label,exe,dispatch),(label,count,avg,maximum,disp_avg,disp_max)) in enumerate(zip(self.items,rows)):
            valid=active and count is not None
            percentage=100*count/total if valid and total else None
            bar.setValue(round(percentage*10) if percentage is not None else 0)
            bar.setFormat(f"{percentage:.1f}%" if percentage is not None else "—")
            count_label.setText(str(int(count)) if valid else "—")
            exe.setText(timing(avg,maximum,count) if valid else "—")
            # Zero dispatches means the dispatch timing is not applicable.
            bucket=ASYN_BUCKETS[index][0]
            try: dispatched=float(values.get("AsynW"+bucket+"-DispCnt"))
            except (TypeError,ValueError,OverflowError): dispatched=0
            dispatch.setText(timing(disp_avg,disp_max,dispatched>0) if valid else "—")
        self.note.setText("Profiling disabled or unavailable" if not active else
                          "Waiting for all workload buckets" if total is None else
                          f"{int(total)} cycles in latest window · distribution by scalar refresh count")


from ecmc_timing_histogram import TimingHistory, histogram
from qt_compat import QtGui

class TimingHistogramPlot(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(145)
        self.setMaximumHeight(215)
        self.series=[]
        self.labels=[]

    def set_series(self,series,labels):
        self.series,self.labels=series,labels
        self.update()

    def paintEvent(self,event):
        p=QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(self.palette().color(QtGui.QPalette.Text))
        bounds,counts=histogram(self.series)
        if bounds is None:
            p.drawText(self.rect(),QtCore.Qt.AlignCenter,"Waiting for timing samples")
            return
        left,top,right,bottom=42,20,self.width()-12,self.height()-28
        if right<=left or bottom<=top: return
        peak=max(1,max((max(c,default=0) for c in counts),default=0))
        p.drawLine(left,top,left,bottom)
        p.drawLine(left,bottom,right,bottom)
        p.drawText(2,top+8,str(peak))
        p.drawText(20,bottom,"0")
        colors=("#3985bd","#df8c36","#45976b")
        n=len(counts[0])
        width=(right-left)/n
        for j,row in enumerate(counts):
            color=QtGui.QColor(colors[j%len(colors)])
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(color)
            for i,count in enumerate(row):
                h=(bottom-top)*count/peak
                w=width/max(1,len(counts))
                if count: p.drawRect(QtCore.QRectF(left+i*width+j*w,bottom-h,max(0.5,w-1),h))
        p.setPen(self.palette().color(QtGui.QPalette.Text))
        p.drawText(QtCore.QRectF(left,bottom+3,right-left,22),QtCore.Qt.AlignLeft,f"{bounds[0]:.3g}")
        p.drawText(QtCore.QRectF(left,bottom+3,right-left,22),QtCore.Qt.AlignRight,f"{bounds[1]:.3g} µs")
        p.end()

class BufferedTimingHistogram(QtWidgets.QGroupBox):
    def __init__(self,kind):
        super().__init__("Timing distribution · local buffer")
        self.kind=kind
        self.history=TimingHistory()
        self.spec=(
            [(phase,(f"Profile{phase}Avg",f"Profile{phase}Max"),("Window average","Window maximum"))
             for phase in ("Total","Read","Eval","Write","Diag")] if kind=="plc_profile" else
            [("Execution",("ProfileExeAvg","ProfileExeMax"),("Window average","Window maximum"))] if kind=="plugin_profile" else
            [("Execution",("ExeAvg","ExeMax","ExeMin"),("Window average","Window maximum","Window minimum"))] if kind=="safety_profile" else
            [("Execution",("ThdExeAvg","ThdExeMax"),("Window average","Window maximum")),
             ("Latency",("ThdLatMin","ThdLatMax"),("Window minimum","Window maximum")),
             ("Period",("ThdPrdMin","ThdPrdMax"),("Window minimum","Window maximum")),
             ("Send",("ThdSndMin","ThdSndMax"),("Window minimum","Window maximum"))] if kind=="thread" else
            ([(name,(stem+"Avg",stem+"Max"),("Window average","Window maximum"))
              for name,stem in (("Dispatch","AsynDispatch"),("Empty cycle","AsynEmpty"),
                                ("Busy cycle","AsynBusy"),("RT with dispatch","ThdExeCb"),
                                ("RT without dispatch","ThdExeNoCb"))] +
             [(f"{label} · {metric}",(f"AsynW{bucket}-{suffix}Avg",f"AsynW{bucket}-{suffix}Max"),
               ("Window average","Window maximum"))
              for bucket,label in ASYN_BUCKETS for metric,suffix in (("RT execution","Exe"),("Dispatch","Disp"))])
            if kind=="asyn_profile" else
            [(name,(stem+"NsAct",),("Execution sample",)) for name,stem in
             (("Total","Tot"),("Logic","Exe"),("Input","In"),("Output","Out"))])
        layout=QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6,6,6,6)
        layout.setSpacing(2)
        row=QtWidgets.QHBoxLayout()
        self.choice=QtWidgets.QComboBox()
        self.choice.addItems([item[0] for item in self.spec])
        row.addWidget(self.choice)
        row.addStretch()
        self.pause=QtWidgets.QCheckBox("Pause")
        row.addWidget(self.pause)
        clear=QtWidgets.QPushButton("Clear")
        clear.clicked.connect(self.clear)
        row.addWidget(clear)
        layout.addLayout(row)
        self.legend=QtWidgets.QLabel()
        layout.addWidget(self.legend)
        self.plot=TimingHistogramPlot()
        layout.addWidget(self.plot)
        self.note=QtWidgets.QLabel("Last 600 received samples per signal; not a cycle-level histogram.")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.choice.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def clear(self):
        # Retain timestamps so a cached sample is not immediately reinserted.
        last=dict(self.history.last)
        self.history.clear()
        self.history.last=last
        self.refresh()

    def add_samples(self,values,stamps,plc_unit=None,active=True):
        if self.pause.isChecked() or not active: return
        for _,keys,_ in self.spec:
            for key in keys:
                source=key
                scale=.001
                if self.kind=="plc_profile":
                    if plc_unit not in ("ns","us","µs"): continue
                    scale=.001 if plc_unit=="ns" else 1
                elif self.kind=="cpp_logic" and values.get(key) is None:
                    source=key.replace("NsAct","MsAct")
                    scale=1000
                if self.kind=="asyn_profile":
                    # A zero-count window has no timing observation for that category.
                    count_key=(key[:-3]+"Cnt" if not key.startswith("AsynW") else
                               key.split("-",1)[0]+("-DispCnt" if "-Disp" in key else "-Cnt"))
                    try:
                        if float(values.get(count_key) or 0)<=0: continue
                    except (TypeError,ValueError,OverflowError): continue
                value=values.get(source)
                if value is not None:
                    try: self.history.add(key,float(value)*scale,(source,stamps.get(source)) if stamps.get(source) is not None else None)
                    except (TypeError,ValueError,OverflowError): pass
        self.refresh()

    def refresh(self,*_):
        _,keys,labels=self.spec[self.choice.currentIndex()]
        series=[list(self.history.samples.get(key,())) for key in keys]
        self.legend.setText("   ".join(f'<span style="color:{color}">■</span> {label}: {len(samples)}'
                            for color,label,samples in zip(("#3985bd","#df8c36","#45976b"),labels,series)))
        self.plot.set_series(series,labels)
