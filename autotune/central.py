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
    selected = int(client.get(pv_prefix(prefix)+"Axis", as_string=False, use_monitor=False))
    if selected != axis:
        raise RuntimeError(f"IOC excitation axis changed: expected {axis}, got {selected}")
