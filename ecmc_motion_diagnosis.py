"""Read-only correlation of native and motor-record motion diagnostics."""
import math
from ecmc_axis_diagnostics import decode_msta, native_soft_bounds

NATIVE_KEYS=("-ErrId","-WrnId","-MsgTxt","-IlockTxt","-InRT","-Blocked",
    "-EnaAct","-EnaCmd-RB","-Busy","-Moving","-AtTarget","-Homed",
    "-TrjSrcTyp-RB","-EncSrcTyp-RB","-LimFwd","-LimBwd","-SumIlockFwd","-SumIlockBwd",
    "-SftLimFwdIlock","-SftLimBwdIlock","-CfgDLLM","-CfgDHLM","-SftLimFwdEna-RB",
    "-SftLimBwdEna-RB","-PosAct","-PosSet","-TgtPosCmd","-PosErr","-VelAct",
    "-TgtVelCmd","-AccCmd","-DecCmd","-MtnCmd","-SeqState","-ExeCmd","-AutoExecuteOnTargetPos-RB")
MOTOR_KEYS=(".SPMG",".DMOV",".MSTA",".LVIO",".HLS",".LLS",".CNEN",".RBV",".VAL",".VELO")
CONTEXT_KEYS=("@master_ok","@domain_complete")

def number(v):
    try:
        x=float(v)
        return x if math.isfinite(x) else None
    except (ValueError,TypeError,OverflowError):
        return None

def diagnose_motion(s, history=(), motor=False):
    """Return ordered findings (severity, cause, explanation, evidence keys).
    No inference of command intent from a position mismatch alone.
    History consists of monotonic timestamps and cached native samples.
    """
    rows=[]
    def add(level,title,detail,*keys):
        rows.append((level,title,detail,keys))
    def n(k): return number(s.get(k))
    if n("@master_ok")==0 or n("@domain_complete")==0:
        add("Fault","EtherCAT master/domain not healthy",
            "Inspect master diagnostics and linked slaves. This is IOC-level evidence, not proof of the axis fault.",
            "@master_ok","@domain_complete")
    if n("-ErrId") not in (None,0):
        add("Fault","Axis error",str(s.get("-MsgTxt") or "Inspect ECMC error ID."),"-ErrId","-MsgTxt")
    if n("-InRT")==0:
        add("Blocked","Axis not in realtime","Inspect IOC and RT thread status.","-InRT")
    if n("-Blocked")==1:
        add("Blocked","Axis motion blocked",str(s.get("-IlockTxt") or "Inspect interlock and motion ownership."),"-Blocked","-IlockTxt")
    if n("-TrjSrcTyp-RB")==1:
        add("Info","External trajectory source","Direct native moves may be rejected. Check PLC or master/slave state-machine ownership.","-TrjSrcTyp-RB","-Busy")
    if n("-EncSrcTyp-RB")==1:
        add("Info","External encoder source","Actual position is supplied externally; inspect its producer.","-EncSrcTyp-RB")
    if n("-EnaAct")==0:
        if n("-EnaCmd-RB")==1:
            add("Possible","Enable requested, drive not enabled","May be waiting for enable or drive readiness. Inspect linked drive/DS402 state.","-EnaCmd-RB","-EnaAct","-SeqState")
        else:
            add("Info","Drive disabled","May be normal with automatic enable. Check enable policy and whether a move was requested.","-EnaCmd-RB","-EnaAct")
    target,actual=n("-TgtPosCmd"),n("-PosAct")
    direction=None if target is None or actual is None or target==actual else ("Fwd" if target>actual else "Bwd")
    for short,label in (("Fwd","Forward"),("Bwd","Backward")):
        hard,soft,ilk="-Lim"+short,"-SftLim"+short+"Ilock","-SumIlock"+short
        if n(hard)==0 or n(soft)==1 or n(ilk)==1:
            specific="hardware limit" if n(hard)==0 else "software limit" if n(soft)==1 else "interlock"
            add("Blocked" if direction==short else "Warning",label+" "+specific+" active",
                "Inhibits motion in this direction; opposite-direction motion may still be permitted.",hard,soft,ilk,"-IlockTxt")
    if target is not None:
        try:
            low,high=native_soft_bounds(n("-CfgDLLM"),n("-CfgDHLM"),n("-SftLimBwdEna-RB"),n("-SftLimFwdEna-RB"))
            if not low<=target<=high:
                add("Possible","Target outside enabled soft limits","Check requested target against native limits.","-TgtPosCmd","-CfgDLLM","-CfgDHLM")
        except ValueError:
            pass
    if n("-Homed")==0:
        add("Warning","Not homed","Whether this prevents motion depends on axis configuration.","-Homed")
    if n("-WrnId") not in (None,0):
        add("Warning","Axis warning","Inspect warning ID and axis message.","-WrnId","-MsgTxt")
    if n("-Moving")==1:
        add("Info","Motion reported active","The axis currently reports moving.","-Moving","-VelAct","-Busy")
    elif n("-Busy")==1:
        add("Info","Busy without moving indication","May be a sequence, enable wait, external trajectory or settling. Inspect sequence state.","-Busy","-Moving","-SeqState","-TrjSrcTyp-RB")
    if n("-AtTarget")==1 and n("-Busy")==0:
        add("Info","At target and idle","No active move is indicated.","-AtTarget","-Busy")
    if n("-AutoExecuteOnTargetPos-RB")==0 and direction and n("-Busy")==0 and n("-AtTarget")==0 and n("-TrjSrcTyp-RB")==0:
        add("Possible","Explicit execute mode","A target write alone does not execute a move in this mode. Verify the execute request; do not infer a missing edge from its current value.","-AutoExecuteOnTargetPos-RB","-ExeCmd","-TgtPosCmd","-PosSet")
    if direction and n("-TgtVelCmd")==0 and n("-TrjSrcTyp-RB")==0:
        add("Possible","Target velocity is zero","Check motion mode and configured velocity.","-TgtVelCmd","-MtnCmd")
    if motor:
        if n(".SPMG") in (0,1):
            add("Blocked","Motor record stopped or paused","SPMG inhibits motor-record motion requests.",".SPMG")
        elif n(".SPMG")==2:
            add("Info","Motor record Move mode","SPMG is Move rather than Go.",".SPMG")
        if n(".LVIO")==1:
            add("Blocked","Motor record limit violation","Inspect motor-record user-coordinate limits.",".LVIO",".VAL",".RBV")
        bits=decode_msta(s.get(".MSTA"))
        for name in ("Problem","Communication error","Slip/stall"):
            if bits.get(name):
                add("Fault","Motor record: "+name,"Reported by MSTA; inspect native and drive diagnostics.",".MSTA")
    # Require a sustained interval and continuous samples, not two arbitrary snapshots.
    if history:
        end=history[-1][0]
        recent=[(t,v) for t,v in history if end-t<=3.0]
        if len(recent)>=4 and recent[-1][0]-recent[0][0]>=1.5 and all(b[0]-a[0]<=0.8 for a,b in zip(recent,recent[1:])):
            sp=[number(v.get("-PosSet")) for _,v in recent]
            act=[number(v.get("-PosAct")) for _,v in recent]
            if None not in sp+act and all(v.get("-Busy")==1 and v.get("-EnaAct")==1 for _,v in recent):
                delta=max(sp)-min(sp)
                travel=max(act)-min(act)
                if delta>max(1e-9,max(abs(x) for x in sp)*1e-12) and travel<delta*0.01:
                    add("Possible","Setpoint changes but feedback barely changes","Observed over the popup sample window. Check drive output, encoder, mechanics and resolution.","-PosSet","-PosAct","-PosErr")
    # Cross-object evidence is scoped to discovered links, not arbitrary IOC devices.
    from ecmc_ds402 import decode_state
    for key,value in s.items():
        if not key.startswith("@") or value is None:continue
        kind,sep,rest=key.partition(":")
        if not sep:continue
        tag,_,signal=rest.rpartition(":")
        if kind=="@master" and signal in ("Stat-OK","Dom-WC-Complete") and number(value)==0:
            add("Fault","EtherCAT master "+tag+" unhealthy","A master serving linked hardware reports a communication problem; inspect domain diagnostics.",key)
        elif kind=="@slave" and signal in ("Online","Operational") and number(value)==0:
            add("Fault",tag+" linked slave "+("offline" if signal=="Online" else "not operational"),"Check the configured hardware link and EtherCAT communication.",key)
        elif kind=="@terminal" and (signal.endswith("Alrm") or signal.endswith("-NotValid")) and number(value)==1:
            add("Warning",tag+" "+signal,"Alarm on a linked terminal. The affected channel may belong to another axis; verify channel mapping.",key)
        elif kind=="@ds402":
            state=decode_state(value)
            if state in ("Fault","Fault reaction active","Quick stop active"):
                add("Warning",tag+" "+signal+": "+state,"DS402 state on linked terminal; verify the affected drive channel.",key)
            elif n("-EnaCmd-RB")==1 and n("-EnaAct")==0 and state not in ("Operation enabled","Unknown state","Unavailable"):
                add("Possible",tag+" "+signal+": "+state,"Enable is requested but this terminal channel is not operation enabled. Verify channel mapping.",key,"-EnaAct","-EnaCmd-RB")
        elif kind=="@sm":
            if signal=="StatTimeout" and number(value)==1:
                add("Fault",tag+" timeout","Associated master/slave state machine reports a timeout.",key,"@sm:"+tag+":StatTxt","@sm:"+tag+":StatTrRsnTxt")
            elif signal=="StatHistFault" and number(value)==1:
                add("Warning",tag+" historical fault","Historical fault is latched; it need not be the current blocker.",key)
            elif signal in ("StatPrepMst","StatWaitSlvExt","StatWaitMstAt","StatWaitMstDis") and number(value)==1:
                detail={"StatPrepMst":"Preparing master","StatWaitSlvExt":"Waiting for slave external trajectory","StatWaitMstAt":"Waiting for master target","StatWaitMstDis":"Waiting for master disable"}[signal]
                add("Possible",tag+" — "+detail,"Associated state machine is in a waiting phase; inspect transition reason and other group axes.",key,"@sm:"+tag+":StatTxt","@sm:"+tag+":StatTrRsnTxt")
            elif signal=="StatTxt":
                add("Info",tag+" state: "+str(value),"Associated master/slave state machine; membership resolved from configured groups.",key,"@sm:"+tag+":StatTrRsnTxt")
    required=("-ErrId","-InRT","-Blocked","-EnaAct","-Busy","-TrjSrcTyp-RB")
    absent=tuple(k for k in required if n(k) is None)
    if absent:
        add("Unknown","Incomplete axis status","Cannot establish readiness; required PVs are unavailable.",*absent)
    if not any(r[0] in ("Fault","Blocked","Possible") for r in rows):
        add("Info","No confirmed blocking cause found","This is not proof of readiness; inspect command history if a move failed.")
    order={"Fault":0,"Blocked":1,"Possible":2,"Unknown":3,"Warning":4,"Info":5}
    return sorted(rows,key=lambda r:order[r[0]])
