"""Resolve cross-object diagnosis context using existing IOC discovery and CA links."""
import re
from ecmc_axis_hardware import axis_hardware
from ecmc_hardware_catalog import hardware_pvs
from ecmc_ioc_tree import text_value
from ecmc_axis_group_panel import group_members

def hardware_context(prefix, hardware):
    names={}
    for slave in hardware:
        m,i=int(slave["master"]),int(slave["id"])
        tag=f"m{m}s{i:03d}"
        base=f"{prefix}:{tag}"
        names[f"@master:{m}:Stat-OK"]=f"{prefix}:m{m}-Stat-OK"
        names[f"@master:{m}:Dom-WC-Complete"]=f"{prefix}:m{m}-Dom-WC-Complete"
        for suffix in ("Online","Operational"):
            names[f"@slave:{tag}:{suffix}"]=base+"-"+suffix
        pairs=dict(hardware_pvs(prefix,m,i,slave.get("panels",[])))
        # Do not infer drive/encoder channel numbers from axis encoder index.
        # Terminal-wide alarms are evidence only unless exact channel linkage is known.
        for suffix,pv in pairs.items():
            if re.fullmatch(r"(Drv|Enc)\d+-(?:\w*Alrm|NotValid|RdyStat|RdyToEna|PosAct|CurAct|TrqAct|Spd-RB|VelAct)",suffix):
                names[f"@terminal:{tag}:{suffix}"]=pv
            if re.fullmatch(r"Drv\d+-Stat",suffix):
                channel=suffix.split("-")[0]
                if all(channel+"-"+x in pairs for x in ("TrgDS402Ena","TrgDS402Dis")):
                    names[f"@ds402:{tag}:{channel}"]=pv
    return names

def resolve_context(client,prefix,base,master,snapshot):
    names={}
    notes=[]
    try:
        hardware=axis_hardware(client,prefix,base,master)
        names.update(hardware_context(prefix,hardware))
        if not hardware:
            notes.append("No EtherCAT links resolved; virtual axes or older IOCs may have none.")
    except Exception as ex:
        notes.append("Hardware link resolution failed: "+str(ex))
    groups=snapshot.get("axis_groups",[])
    axes=snapshot.get("axes",[])
    # Match group names only when unique; membership is obtained from discovery.
    relevant=set()
    for group in groups:
        name=group.get("name")
        if not name or sum(g.get("name")==name for g in groups)!=1:continue
        if any(a and a.get("motor")==base for _,a in group_members(group.get("axes",""),axes)):
            relevant.add(name)
    if relevant:
        for sm in snapshot.get("state_machines",[]):
            stem=f"{prefix}:SM{int(sm['id']):02d}-"
            roles=[]
            for suffix,role in (("MstGrpNam","master"),("SlvGrpNam","slave")):
                if text_value(client,stem+suffix,optional=True) in relevant:
                    roles.append(role)
            if not roles:continue
            tag=f"SM{int(sm['id']):02d}/"+"/".join(roles)
            for suffix in ("StatTxt","StatPrvStateTxt","StatTrRsnTxt","StatHistFault","StatTimeout","EnaCmd","StatSlvAct","StatPrepMst","StatWaitSlvExt","StatMstMov","StatWaitMstAt","StatWaitMstDis"):
                names[f"@sm:{tag}:{suffix}"]=stem+suffix
    if not any(k.startswith("@sm:") for k in names):
        notes.append("No master/slave membership resolved from discovered groups.")
    return names,notes
