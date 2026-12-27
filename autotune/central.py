"""Central excitation protocol. Commands carry the intended axis ID."""
ACTIVE = (1, 2, 3, 5, 7)

def pv_prefix(prefix):
    return prefix.rstrip(":") + ":MCU-Excite-"

def select_axis(client, prefix, axis):
    pv = pv_prefix(prefix)
    if not isinstance(axis, int) or axis <= 0:
        raise ValueError("Invalid axis")
    if client.optional_write_access(pv+"Axis") is not True:
        raise RuntimeError("Central excitation unavailable; matching IOC version required")
    if int(client.get(pv+"State", as_string=False, use_monitor=False)) in ACTIVE:
        raise RuntimeError("Excitation already active")
    client.put(pv+"Axis", axis, wait=True)
    assert_axis(client, prefix, axis)

def assert_axis(client, prefix, axis):
    pv = pv_prefix(prefix)
    # Older IOCs lack Axis-RB. Once discovered, never silently fall back
    # after a readback processing/read failure.
    probe = getattr(client, "get_optional", None)
    if probe is not None and probe(pv+"Axis-RB", as_string=False) is not None:
        client.put(pv+"Axis-RB.PROC", 1, wait=True)
        if int(client.get(pv+"Axis-RB.SEVR", as_string=False, use_monitor=False)) != 0:
            raise RuntimeError("Invalid excitation axis readback")
        selected = int(client.get(pv+"Axis-RB", as_string=False, use_monitor=False))
    else:
        selected = int(client.get(pv+"Axis", as_string=False, use_monitor=False))
        if int(client.get(pv+"Axis.SEVR", as_string=False, use_monitor=False)) != 0:
            raise RuntimeError("Invalid legacy excitation axis selection")
    if selected != axis:
        raise RuntimeError(f"IOC excitation axis changed: expected {axis}, got {selected}")


def assert_reference_step(client, prefix):
    """Fail closed if old records clamp mode 3 or the core rejects it."""
    pv = pv_prefix(prefix)+"Mode"
    get = lambda name: float(client.get(name, as_string=False, use_monitor=False))
    if get(pv+".DRVH") < 3 or get(pv) != 3 or get(pv+".SEVR") != 0:
        raise RuntimeError("Reference step requires matching updated ECMC core and ecmccfg records; rebuild/restart the IOC")
