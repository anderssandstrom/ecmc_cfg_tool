"""Verified ECMCCFG native diagnostic record contracts."""
PLC = (
    ("Description","Desc","text"), ("Enabled","EnaCmd","switch"),
    ("Scan time","ScanTime","seconds"), ("Error","Err","error"),
    ("Debug flag","DbgCmd","switch"),
)
SM = (
    ("Name","Nam","text"),("Slave group","SlvGrpNam","text"),("Master group","MstGrpNam","text"),
    ("Enabled","EnaCmd","switch"),("Requested state","StateCmd","enum"),
    ("Current phase","StatTxt","text"),("Previous state","StatPrvStateTxt","text"),
    ("Transition reason","StatTrRsnTxt","text"),("Historical fault","StatHistFault","alarm"),
    ("Timeout","StatTimeout","alarm"),("Status word","Stat","hex"),
    ("Slave active","StatSlvAct","bool"),("Preparing master","StatPrepMst","bool"),
    ("Waiting for slave external","StatWaitSlvExt","bool"),("Master moving","StatMstMov","bool"),
    ("Waiting for master target","StatWaitMstAt","bool"),("Waiting for master disable","StatWaitMstDis","bool"),
    ("Auto disable masters","MstsAutoDsbleCmd","switch"),("Auto disable slaves","SlvsAutoDsbleCmd","switch"),
    ("Debug printouts","DbgPrntEna","switch"),
)
THREAD = (
    ("RT priority OK","ThdRTPrioOK","health"),("Memory locked","ThdMemLocked","health"),
    ("Average frequency","ThdFrqAvg","hz"),("Period minimum","ThdPrdMin","ns"),
    ("Period maximum","ThdPrdMax","ns"),("Latency minimum","ThdLatMin","ns"),
    ("Latency maximum","ThdLatMax","ns"),("Execution minimum","ThdExeMin","ns"),
    ("Execution maximum","ThdExeMax","ns"),("Execution average","ThdExeAvg","ns"),("Send minimum","ThdSndMin","ns"),
    ("Send maximum","ThdSndMax","ns"),
)

# Profiling records are optional on older IOCs and when asyn profiling is off.
ASYN_PROFILE = (
    ("Profiling active","AsynProfile","bool"),
    ("Dispatch average","AsynDispatchAvg","ns"), ("Dispatch maximum","AsynDispatchMax","ns"),
    ("Dispatch count","AsynDispatchCnt","number"),
    ("Scalars average","AsynScalarAvg","number"), ("Scalars maximum","AsynScalarMax","number"),
) + tuple(
    (f"{label} {metric}", stem+suffix, mode)
    for label,stem in (("Empty cycle","AsynEmpty"),("Busy cycle","AsynBusy"),
                       ("With dispatch","ThdExeCb"),("Without dispatch","ThdExeNoCb"))
    for metric,suffix,mode in (("average","Avg","ns"),("maximum","Max","ns"),("count","Cnt","number"))
) + tuple(
    (f"{bucket} {label}", f"AsynW{bucket}-{suffix}", mode)
    for bucket in ("0to9","10to19","20to49","50to79","80plus")
    for label,suffix,mode in (("cycles","Cnt","number"),("execution avg","ExeAvg","ns"),
        ("execution max","ExeMax","ns"),("dispatch avg","DispAvg","ns"),
        ("dispatch max","DispMax","ns"),("dispatch count","DispCnt","number"))
)
PLC_PROFILE = (("Profiling enabled","ProfileEnable","switch"),
               ("Measured scans","ProfileCount","number")) + tuple(
    (f"{phase} {metric}", f"Profile{phase}{suffix}", "us")
    for phase in ("Read","Eval","Write","Diag","Total")
    for metric,suffix in (("average","Avg"),("maximum","Max"))
)

STORAGE = (("Description","Desc","text"),("Write index","DataIdAct","number"),
           ("Buffer type","Type","number"),("Full","Full","bool"),
           ("Status word","Stat","hex"),("Capacity","DataAct.NELM","number"),
           ("Elements reported","DataAct.NORD","number"))
PLUGIN = (("Previous object","PrvObjId","number"),("Next object","NxtObjId","number"))
PLUGIN_PROFILE = (("Profiling enabled","ProfileEnable","switch"),("Measured executions","ProfileCount","number"),
                  ("Execution average","ProfileExeAvg","ns"),("Execution maximum","ProfileExeMax","ns"))

SAFETY_PROFILE = (("Profiling enabled","ProfileEnable","switch"),("Measured executions","ProfileCount","number"),
                  ("Execution average","ExeAvg","ns"),("Execution maximum","ExeMax","ns"),
                  ("Execution minimum","ExeMin","ns"))

CPP = (("Control word","CtrlWord-RB","hex"),("Status word","StatWord","hex"),
       ("Execution divider","DivAct","number"),("Execution count","CntAct","number"),
       ("Requested rate","RateMs-RB","ms"),("Actual rate","RateMsAct","ms"),
       ("Requested update rate","UpdMs-RB","ms"),("Actual update rate","UpdMsAct","ms"),
       ("Execution time","ExeNsAct","ns"),("Input copy","InNsAct","ns"),
       ("Output copy","OutNsAct","ns"),("Total time","TotNsAct","ns"),
       ("Execution time (legacy)","ExeMsAct","cpp_ms"),("Input copy (legacy)","InMsAct","cpp_ms"),
       ("Output copy (legacy)","OutMsAct","cpp_ms"),("Total time (legacy)","TotMsAct","cpp_ms"),("Debug text","DbgTxtAct","text"))

SAFETY = (("Plugin loaded","Loaded","bool"),("Group count","GrpCnt","number"))

def diagnostic_rows(prefix,kind,object_id=None):
    prefix = str(prefix).strip().rstrip(":")
    if not prefix:
        raise ValueError("IOC prefix required")
    if kind in ("thread","asyn_profile"):
        base,rows = prefix+":MCU-",THREAD if kind=="thread" else ASYN_PROFILE
    elif kind=="safety_profile":
        base,rows=prefix+":MCU-Safety",SAFETY_PROFILE
    elif kind=="plugin_profile":
        index=int(object_id)
        if index<0: raise ValueError("Invalid object ID")
        base,rows=prefix+f":PLG{index:02d}-",PLUGIN_PROFILE
    elif kind=="plc_profile":
        index=int(object_id)
        if index<0: raise ValueError("Invalid object ID")
        base,rows=prefix+f":PLC{index:02d}-",PLC_PROFILE
    elif kind in ("plc","state_machine"):
        index=int(object_id)
        if index<0:
            raise ValueError("Invalid object ID")
        base = prefix+(":PLC" if kind=="plc" else ":SM")+f"{index:02d}-"
        rows = PLC if kind=="plc" else SM
    elif kind=="safety_plugin":
        base,rows=prefix+":SS1-",SAFETY
    elif kind=="cpp_logic":
        index=int(object_id)
        if index<0: raise ValueError("Invalid object ID")
        base,rows=prefix+f":CPP{index:02d}-",CPP
    elif kind in ("data_storage","plugin"):
        index=int(object_id)
        if index<0:
            raise ValueError("Invalid object ID")
        if kind=="data_storage":
            base,rows=prefix+f":DS{index:02d}-",STORAGE
        else:
            base,rows=prefix+f":MCU-Cfg-PLG{index}-",PLUGIN
    else:
        raise ValueError("Unknown diagnostic kind")
    return tuple((label,base+suffix,mode) for label,suffix,mode in rows)
