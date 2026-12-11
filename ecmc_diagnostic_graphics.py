"""Live status graphics. No inferred sequence transitions or combined WCET."""
import math
from qt_compat import QtCore, QtWidgets

PHASES=("IDLE","SLV_ACT","PREP_MST","WAIT_EXT","MST_MOV","WAIT_AT","WAIT_DIS","TIMEOUT")
def utilization(duration_ns, frequency_hz):
    try:
        d,f=float(duration_ns),float(frequency_hz)
        if math.isfinite(d) and math.isfinite(f) and d>=0 and f>0:
            return d*f/1e7
    except (TypeError,ValueError,OverflowError): pass
    return None

class DiagnosticGraphic(QtWidgets.QGroupBox):
    def __init__(self,kind):
        super().__init__("Current phase" if kind=="state_machine" else "Timing relative to average cycle")
        self.kind=kind
        grid=QtWidgets.QGridLayout(self)
        self.items={}
        if kind=="state_machine":
            for i,name in enumerate(PHASES):
                label=QtWidgets.QLabel(name)
                label.setAlignment(QtCore.Qt.AlignCenter)
                grid.addWidget(label,i//4,i%4)
                self.items[name]=label
            self.note=QtWidgets.QLabel("Phase indicators only; transitions depend on configuration.")
            grid.addWidget(self.note,2,0,1,4)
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
            phase=values.get("StatTxt")
            for name,w in self.items.items():
                active=phase==name
                w.setStyleSheet("padding: 5px; border: 1px solid #89939e;"+("background: #c43c3c; color: white;" if active and name=="TIMEOUT" else "background: #287bc0; color: white;" if active else ""))
            self.note.setText("Previous: "+str(values.get("StatPrvStateTxt") or "—")+"  ·  Reason: "+str(values.get("StatTrRsnTxt") or "—"))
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
