#!/usr/bin/env python3
"""Build an ecmc IOC object tree from its configuration PVs."""

from __future__ import annotations

import re
from ecmc_context import combine_motor_record


def join_pv(prefix: str, suffix: str) -> str:
    return f"{str(prefix).rstrip(':')}:{str(suffix).lstrip(':')}"


def object_id(value) -> str:
    text = str(value if value is not None else "").strip().strip('"')
    if re.fullmatch(r"[-+]?\d+(?:\.0+)?", text):
        return str(int(float(text)))
    return ""


def text_value(client, pv: str, optional=False) -> str:
    try:
        reader = getattr(client, "get_optional", client.get) if optional else client.get
        value = reader(pv, as_string=True)
        return str(value if value is not None else "").strip().strip('"')
    except Exception:
        return ""


def normalize_axis_type(value) -> str:
    """Accept EPICS enum labels and numeric values from different CA clients."""
    text = str(value if value is not None else "").strip().strip('"').upper()
    labels = {"0": "BASE", "1": "REAL", "2": "VIRTUAL", "3": "TRAJECTORY", "4": "ENCODER"}
    return labels.get(object_id(text), text)


def read_pv_group(client, prefix: str, rows: list[tuple[str, str]]) -> list[dict]:
    values = []
    for label, suffix in rows:
        pv = join_pv(prefix, suffix)
        value = text_value(client, pv)
        values.append({"label": label, "pv": pv, "value": value})
    return values


def update_object_counts(snapshot: dict) -> None:
    count_labels = {
        "hardware": "Hardware objects",
        "axes": "Motion axes",
        "axis_groups": "Axis groups",
        "state_machines": "State machines",
        "plcs": "PLCs",
        "plugins": "Plugins",
        "data_storages": "Data storages",
        "cpp_logic": "CppLogic",
        "safety_plugins": "SafetyPlugin",
    }
    for group in snapshot.get("ecmc", []):
        if group.get("name") != "Object Counts":
            continue
        items = group.setdefault("items", [])
        existing = {item.get("label") for item in items}
        for key, label in count_labels.items():
            if label in existing:
                continue
            items.append({"label": label, "pv": "", "value": str(len(snapshot.get(key, [])))})
        return


def linked_ids(client, first_pv: str, next_pv, limit=1000) -> list[str]:
    current = object_id(text_value(client, first_pv))
    result = []
    visited = set()
    while current and current != "-1" and current not in visited and len(result) < limit:
        visited.add(current)
        result.append(current)
        current = object_id(text_value(client, next_pv(current)))
    return result


def discover_ioc(client, prefix: str, ssh_host_pv: str = "") -> dict:
    prefix = str(prefix).strip().rstrip(":")
    snapshot = {
        "prefix": prefix, "master": "0", "ec_rows": "1", "ssh_host": "", "ecmc": [], "axes": [],
        "axis_groups": [], "state_machines": [], "hardware": [], "plcs": [], "plugins": [],
        "data_storages": [], "cpp_logic": [], "safety_plugins": [], "sequences": []
    }
    if ssh_host_pv:
        pv = ssh_host_pv if ":" in ssh_host_pv else join_pv(prefix, ssh_host_pv)
        snapshot["ssh_host"] = text_value(client, pv)

    master = object_id(text_value(client, join_pv(prefix, "MCU-Cfg-EC-Mst")))
    snapshot["master"] = master if master and master != "-1" else "0"
    master_id = snapshot["master"]
    rows = object_id(text_value(client, join_pv(prefix, "MCU-Cfg-UI-EC-Rows")))
    snapshot["ec_rows"] = rows if rows and rows != "-1" else "1"

    snapshot["ecmc"] = [
        {
            "name": "General",
            "items": read_pv_group(client, prefix, [
                ("IOC prefix", f"m{master_id}-Prefix"),
                ("Config info", "MCU-Cfg-Info"),
                ("Naming", "MCU-Cfg-Naming"),
                ("Mode", "MCU-Cfg-Mode"),
                ("Engineering mode", "MCU-Cfg-Eng-Mode"),
                ("PV time", "MCU-Cfg-PV-Time"),
                ("Config time", "MCU-Cfg-Time"),
                ("Realtime rate", "MCU-Cfg-Rate"),
                ("EtherCAT master", "MCU-Cfg-EC-Mst"),
            ]),
        },
        {
            "name": "Versions",
            "items": read_pv_group(client, prefix, [
                ("EPICS version", f"m{master_id}-Epics-Ver"),
                ("ecmccfg version", f"m{master_id}-Ecmccfg-Ver"),
            ]),
        },
        {
            "name": "Thread",
            "items": read_pv_group(client, prefix, [
                ("Period min", "MCU-ThdPrdMin"),
                ("Period max", "MCU-ThdPrdMax"),
                ("Latency min", "MCU-ThdLatMin"),
                ("Latency max", "MCU-ThdLatMax"),
                ("Execute min", "MCU-ThdExeMin"),
                ("Execute max", "MCU-ThdExeMax"),
                ("Send min", "MCU-ThdSndMin"),
                ("Send max", "MCU-ThdSndMax"),
                ("Average frequency", "MCU-ThdFrqAvg"),
                ("RT priority OK", "MCU-ThdRTPrioOK"),
                ("Memory locked", "MCU-ThdMemLocked"),
            ]),
        },
        {
            "name": "Object Counts",
            "items": read_pv_group(client, prefix, [
                ("Axes", "MCU-Cfg-AX-Cnt"),
                ("Axis groups", "MCU-Cfg-AXGRP-Cnt"),
                ("Sequences", "MCU-Cfg-SEQ-Cnt"),
                ("PLCs", "MCU-Cfg-PLC-Cnt"),
                ("Plugins", "MCU-Cfg-PLG-Cnt"),
                ("Data storages", "MCU-Cfg-DS-Cnt"),
                ("EtherCAT slaves", "MCU-Cfg-EC-Slv-Cnt"),
                ("EtherCAT domains", "MCU-Cfg-EC-Dom-Cnt"),
            ]),
        },
        {
            "name": "Status",
            "items": read_pv_group(client, prefix, [
                ("Error id", "MCU-ErrId"),
                ("Error message", "MCU-ErrMsg"),
            ]),
        },
    ]

    axis_ids = linked_ids(
        client,
        join_pv(prefix, "MCU-Cfg-AX-FrstObjId"),
        lambda item_id: join_pv(prefix, f"MCU-Cfg-AX{item_id}-NxtObjId"),
    )
    for item_id in axis_ids:
        axis_prefix = text_value(client, join_pv(prefix, f"MCU-Cfg-AX{item_id}-Pfx"))
        name = text_value(client, join_pv(prefix, f"MCU-Cfg-AX{item_id}-Nam"))
        motor = combine_motor_record(axis_prefix, name) if name else axis_prefix.rstrip(":")
        axis_type = normalize_axis_type(text_value(client, f"{motor}-Type")) if motor else ""
        snapshot["axes"].append(
            {"id": item_id, "name": name or f"Axis {item_id}", "motor": motor, "axis_type": axis_type}
        )

    group_count = object_id(text_value(client, join_pv(prefix, "MCU-Cfg-AXGRP-Cnt")))
    for item_id in range(int(group_count or "0")):
        name = text_value(client, join_pv(prefix, f"MCU-Cfg-AXGRP{item_id}-Nam"))
        axes = text_value(client, join_pv(prefix, f"MCU-Cfg-AXGRP{item_id}-Axes"))
        snapshot["axis_groups"].append(
            {"id": str(item_id), "name": name or f"Axis Group {item_id}", "axes": axes}
        )

    # Optional linked list: older IOCs return no first object.
    first = join_pv(prefix, "MCU-Cfg-SEQ-FrstObjId")
    if text_value(client, first, optional=True):
        for item_id in linked_ids(client, first,
                lambda i: join_pv(prefix, f"MCU-Cfg-SEQ{i}-NxtObjId")):
            name = text_value(client, join_pv(prefix, f"MCU-Cfg-SEQ{item_id}-Nam"), optional=True)
            pv_prefix = text_value(client, join_pv(prefix, f"MCU-Cfg-SEQ{item_id}-Pfx"), optional=True)
            snapshot["sequences"].append({"id": item_id, "name": name or f"Sequence {item_id}", "pv_prefix": pv_prefix})

    sm_ids = linked_ids(
        client,
        join_pv(prefix, "MCU-Cfg-SM-FrstObjId"),
        lambda item_id: join_pv(prefix, f"MCU-Cfg-SM{item_id}-NxtObjId"),
    )
    snapshot["state_machines"] = [
        {"id": item_id, "name": f"State Machine {item_id}"} for item_id in sm_ids
    ]

    hardware_ids = linked_ids(
        client,
        join_pv(prefix, "MCU-Cfg-EC-FrstObjId"),
        lambda item_id: join_pv(prefix, f"m{master_id}s{int(item_id):03d}-NxtObjId"),
    )
    for item_id in hardware_ids:
        base = f"m{master_id}s{int(item_id):03d}"
        hw_type = text_value(client, join_pv(prefix, f"{base}-HWType"))
        panel = text_value(client, join_pv(prefix, f"{base}-PnlTyp")) or "GenericSlave"
        snapshot["hardware"].append(
            {"id": item_id, "name": hw_type or f"Slave {item_id}", "pv_base": base, "panel": panel}
        )

    plc_ids = linked_ids(
        client,
        join_pv(prefix, "MCU-Cfg-PLC-FrstObjId"),
        lambda item_id: join_pv(prefix, f"MCU-Cfg-PLC{item_id}-NxtObjId"),
    )
    for item_id in plc_ids:
        desc = text_value(client, join_pv(prefix, f"PLC{int(item_id):02d}-Desc"))
        snapshot["plcs"].append({"id": item_id, "name": desc or f"PLC {item_id}"})

    plugin_ids = linked_ids(
        client,
        join_pv(prefix, "MCU-Cfg-PLG-FrstObjId"),
        lambda item_id: join_pv(prefix, f"MCU-Cfg-PLG{item_id}-NxtObjId"),
    )
    snapshot["plugins"] = [{"id": item_id, "name": f"Plugin {item_id}"} for item_id in plugin_ids]

    storage_ids = linked_ids(
        client,
        join_pv(prefix, "MCU-Cfg-DS-FrstObjId"),
        lambda item_id: join_pv(prefix, f"MCU-Cfg-DS{item_id}-NxtObjId"),
    )
    for item_id in storage_ids:
        desc = text_value(client, join_pv(prefix, f"DS{int(item_id):02d}-Desc"))
        snapshot["data_storages"].append({"id": item_id, "name": desc or f"Data Storage {item_id}"})

    # CppLogic instances are allocated sequentially by loadCppLogic.cmd. There is
    # currently no configuration linked list, so stop at the first absent core PV.
    for item_id in range(32):
        rate = text_value(client, join_pv(prefix, f"CPP{item_id:02d}-RateMsAct"), optional=True)
        if not rate:
            # Direct ECMC installs use CppLogicN; ECMCCFG uses CPPnn.
            rate = text_value(client, join_pv(prefix, f"CppLogic{item_id}-RateMsAct"), optional=True)
        if not rate:
            break
        snapshot["cpp_logic"].append({"id": str(item_id), "name": f"CppLogic {item_id}", "rate_ms": rate})

    safety_loaded = text_value(client, join_pv(prefix, "SS1-Loaded"), optional=True)
    if safety_loaded.casefold() in {"1", "1.0", "true", "yes", "loaded", "on"}:
        group_count = text_value(client, join_pv(prefix, "SS1-GrpCnt"), optional=True)
        snapshot["safety_plugins"].append(
            {"id": "0", "name": "SafetyPlugin", "loaded": safety_loaded, "group_count": group_count}
        )
    # Probe optional interfaces without issuing IOC commands.
    info = next((item["value"] for group in snapshot["ecmc"]
                 for item in group["items"] if item["label"] == "Config info"), "")
    version = re.search(r"\becmc\s+v?(\d+\.\d+\.\d+(?:[_-]RC\d+)?)", info, re.I)
    snapshot["ecmc_version"] = version.group(1) if version else ""
    probes = {
        "fast_sampler": ("MCU-Sampler-State",),
        "rt_trend": ("MCU-Sampler-State", "MCU-Sampler-FrameMode"),
        "rt_log": ("MCU-RTLog-Cnt",),
        "plc_write": ("MCU-PlcWriteEna-RB",),
        "asyn_group_diagnostics": ("MCU-AsynDispatchAvg",),
    }
    values = {}
    for suffix in dict.fromkeys(pv for pvs in probes.values() for pv in pvs):
        values[suffix] = text_value(client, join_pv(prefix, suffix), optional=True)
    snapshot["capabilities"] = {
        name: all(values[pv] != "" for pv in pvs) for name, pvs in probes.items()
    }
    snapshot["ecmc"].append({"name": "Capabilities", "items": [
        {"label": "ECMC version", "pv": "", "value": snapshot["ecmc_version"] or "Unknown"},
        *({"label": name.replace("_", " ").title(), "pv": "",
           "value": "Available" if available else "Not detected"}
          for name, available in snapshot["capabilities"].items()),
    ]})
    update_object_counts(snapshot)
    return snapshot


def demo_ioc(prefix="DEMO:ECMC") -> dict:
    snapshot = {
        "prefix": prefix,
        "master": "0",
        "ec_rows": "8",
        "ssh_host": "demo-host",
        "ecmc": [
            {
                "name": "General",
                "items": [
                    {"label": "IOC prefix", "pv": f"{prefix}:m0-Prefix", "value": prefix},
                    {"label": "Realtime rate", "pv": f"{prefix}:MCU-Cfg-Rate", "value": "1000"},
                    {"label": "EtherCAT master", "pv": f"{prefix}:MCU-Cfg-EC-Mst", "value": "0"},
                ],
            },
            {
                "name": "Versions",
                "items": [
                    {"label": "EPICS version", "pv": f"{prefix}:m0-Epics-Ver", "value": "demo-epics"},
                    {"label": "ecmccfg version", "pv": f"{prefix}:m0-Ecmccfg-Ver", "value": "demo-ecmccfg"},
                ],
            },
            {
                "name": "Thread",
                "items": [
                    {"label": "Period min", "pv": f"{prefix}:MCU-ThdPrdMin", "value": "999000"},
                    {"label": "Period max", "pv": f"{prefix}:MCU-ThdPrdMax", "value": "1001000"},
                    {"label": "Average frequency", "pv": f"{prefix}:MCU-ThdFrqAvg", "value": "1000.000"},
                    {"label": "RT priority OK", "pv": f"{prefix}:MCU-ThdRTPrioOK", "value": "Yes"},
                ],
            },
            {
                "name": "Object Counts",
                "items": [
                    {"label": "Axes", "pv": f"{prefix}:MCU-Cfg-AX-Cnt", "value": "2"},
                    {"label": "EtherCAT slaves", "pv": f"{prefix}:MCU-Cfg-EC-Slv-Cnt", "value": "2"},
                ],
            },
            {
                "name": "Status",
                "items": [
                    {"label": "Error id", "pv": f"{prefix}:MCU-ErrId", "value": "0"},
                    {"label": "Error message", "pv": f"{prefix}:MCU-ErrMsg", "value": ""},
                ],
            },
        ],
        "hardware": [
            {"id": "0", "name": "EK1100", "pv_base": "m0s000", "panel": "EK1100"},
            {"id": "1", "name": "EL7041", "pv_base": "m0s001", "panel": "EL70x1"},
            {"id": "2", "name": "EL7062", "pv_base": "m0s002", "panel": "EL7062"},
            {"id": "3", "name": "EL5042", "pv_base": "m0s003", "panel": "EL5042"},
            {"id": "4", "name": "EL5102", "pv_base": "m0s004", "panel": "EL5102"},
            {"id": "5", "name": "EL2008", "pv_base": "m0s005", "panel": "Ex20x8"},
            {"id": "6", "name": "EL4132", "pv_base": "m0s006", "panel": "Ex4xx2"},
            {"id": "7", "name": "EL7201", "pv_base": "m0s007", "panel": "Ex72x1_STD"},
            {"id": "8", "name": "EL7062_OPT", "pv_base": "m0s008", "panel": "EX7062_OPT"},
            {"id":"9","name":"EL5001","pv_base":"m0s009","panel":"EL5001"},
            {"id":"10","name":"EL5002","pv_base":"m0s010","panel":"EL5002"},
            {"id":"11","name":"EL5072","pv_base":"m0s011","panel":"EL5072"},
            {"id":"12","name":"EL5101-0011","pv_base":"m0s012","panel":"EL5101-0011"},
            {"id":"13","name":"EL4132","pv_base":"m0s013","panel":"EL4132"},
            {"id":"14","name":"EL4732","pv_base":"m0s014","panel":"EL4732"},
            {"id":"15","name":"EL2068","pv_base":"m0s015","panel":"EL2068"},
            {"id":"16","name":"EL2819","pv_base":"m0s016","panel":"EL2819"},
            {"id":"17","name":"EL3255","pv_base":"m0s017","panel":"EL3255"},
            {"id":"18","name":"ELM3504_Scalar","pv_base":"m0s018","panel":"ELM3504_Scalar"},
            {"id":"19","name":"ELM3604","pv_base":"m0s019","panel":"ELM3604"},
            {"id":"20","name":"EL7037","pv_base":"m0s020","panel":"EL7037"},
            {"id":"21","name":"ELM3504","pv_base":"m0s021","panel":"ELM3504"},
            {"id":"22","name":"EL3702","pv_base":"m0s022","panel":"EL3702"},
            {"id":"23","name":"EL3751","pv_base":"m0s023","panel":"EL3751"},
        ],
        "axes": [
            {"id": "1", "name": "Axis1", "motor": "DEMO:Axis1", "axis_type": "REAL",
             "hardware_links": [{"master": 0, "id": 1, "name": "EL7041", "panels": ["EL70x1"],
                                 "roles": ["Encoder 1", "Drive", "Forward limit", "Backward limit"]}]},
            {"id": "2", "name": "VirtualAxis", "motor": "DEMO:VirtualAxis", "axis_type": "VIRTUAL"},
        ],
        "axis_groups": [{"id": "0", "name": "Demo group", "axes": "1,2"}],
        "state_machines": [{"id": "0", "name": "State Machine 0"}],
        "sequences": [{"id": "0", "name": "Demo sequence"}, {"id": "3", "name": "Demo sparse sequence"}],
        "plcs": [{"id": "0", "name": "Main PLC"}],
        "plugins": [{"id": "0", "name": "Plugin 0"}],
        "data_storages": [{"id": "0", "name": "Position capture"}],
        "cpp_logic": [{"id": "0", "name": "CppLogic 0", "rate_ms": "1.0"}],
        "safety_plugins": [{"id": "0", "name": "SafetyPlugin", "loaded": "1", "group_count": "2"}],
    }
    from ecmc_hardware_catalog import load_catalog, demo_definitions
    existing={slave['name'] for slave in snapshot['hardware']}
    for key in demo_definitions(load_catalog()):
        if key not in existing:
            i=len(snapshot['hardware'])
            snapshot['hardware'].append({'id':str(i),'name':key,'pv_base':f'm0s{i:03d}','panel':key})
            existing.add(key)
    snapshot['ec_rows']=str(len(snapshot['hardware']))
    update_object_counts(snapshot)
    return snapshot
