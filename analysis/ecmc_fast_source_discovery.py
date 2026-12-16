"""Fast Capture suggestions from Navigator inventory and ecmccfg."""
import json
import re
from functools import lru_cache
from pathlib import Path


# Direct scalar descriptors accepted by ECMC's fast sampler.
AXIS_SOURCES = (
    "enc.actpos", "traj.setpos", "enc.actvel", "traj.setvel", "traj.targetpos",
    "traj.setvelffraw", "cntrl.error", "cntrl.output", "traj.command",
    "traj.cmddata", "counter", "error", "id", "status", "control",
)
_AXIS_WORD_BITS = (("status.1", "Enabled"), ("status.3", "Busy"))
_CATALOG = Path(__file__).resolve().parent.parent / "ecmc_fast_source_catalog.json"


def _slave_prefix(snapshot, slave):
    master = slave.get("master", snapshot.get("master", 0))
    try:
        return f"ec{int(master)}.s{int(slave.get('id'))}."
    except (TypeError, ValueError):
        return ""


@lru_cache(maxsize=1)
def _catalog_entries():
    return json.loads(_CATALOG.read_text(encoding="utf-8"))["entries"]


def catalog_ethercat_sources(snapshot):
    """Suggest native entries for discovered hardware types."""
    catalog = _catalog_entries()
    for slave in snapshot.get("hardware", ()):
        prefix = _slave_prefix(snapshot, slave)
        if not prefix:
            continue
        device = str(slave.get("name", "")).removeprefix("ecmc")
        for entry in catalog.get(device, ()):
            yield prefix + entry, f"{device} (ecmccfg example)"


def axis_sources(axes):
    for axis in axes:
        axis_id = str(axis.get("id", ""))
        if re.fullmatch(r"[0-9]+", axis_id) and int(axis_id) > 0:
            prefix = f"ax{int(axis_id)}."
            label = axis.get("name") or f"Axis {axis_id}"
            for field in AXIS_SOURCES:
                yield prefix + field, label
            for field, meaning in _AXIS_WORD_BITS:
                yield prefix + field, f"{label} · {meaning}"
