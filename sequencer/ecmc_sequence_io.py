"""Bounded EPICS sequence table access. No motion commands on import."""
from .ecmc_sequence_model import FIELDS, TEXT_FIELDS, INT_FIELDS, new_step, validate_execution_order

def waveform_text(value):
    if isinstance(value, str):
        return value.split("\0", 1)[0]
    return bytes(int(v) & 255 for v in value).split(b"\0", 1)[0].decode("utf-8")

class SequenceIO:
    def __init__(self, prefix, timeout=2.0, factory=None):
        self.prefix = prefix
        self.timeout = timeout
        if factory is None:
            import epics
            factory = epics.PV
        self.factory = factory
        self.pvs = {}

    def close(self):
        for pv in self.pvs.values():
            pv.disconnect()
        self.pvs.clear()

    def pv(self, suffix):
        if suffix not in self.pvs:
            pv = self.factory(self.prefix + suffix, auto_monitor=False)
            self.pvs[suffix] = pv
            if not pv.wait_for_connection(timeout=self.timeout):
                raise RuntimeError("Disconnected: " + suffix)
        return self.pvs[suffix]

    def get(self, suffix):
        value = self.pv(suffix).get(use_monitor=False, timeout=self.timeout)
        if value is None:
            raise RuntimeError("Read failed: " + suffix)
        return value

    def put(self, suffix, value):
        pv = self.pv(suffix)
        if not pv.write_access:
            raise RuntimeError("Write denied: " + suffix)
        result = pv.put(value, wait=True, timeout=self.timeout)
        if result is None or result <= 0:
            raise RuntimeError("Write failed: " + suffix)

    def fresh(self, suffix):
        # Process polled input explicitly instead of relying on stale VAL.
        self.put(suffix + ".PROC", 1)
        return self.get(suffix)

    def revision(self):
        return int(self.fresh("CfgRevision"))

    def capacity(self):
        count = int(self.get("MaxSteps"))
        if not 1 <= count <= 256:
            raise RuntimeError("Invalid sequence capacity")
        return count

    def read_step(self, index):
        self.put("Read-Index", index)
        self.put("Read-Cmd", 1)
        row = {"id": index}
        for field in FIELDS:
            value = self.fresh("Read-" + field)
            row[field] = waveform_text(value) if field in TEXT_FIELDS else int(value) if field in INT_FIELDS else float(value)
        if int(self.get("Read-Index")) != index:
            raise RuntimeError("Read cursor changed by another client")
        return row

    def read_table(self):
        capacity = self.capacity()
        revision = self.revision()
        rows = [self.read_step(i) for i in range(capacity)]
        if revision != self.revision():
            raise RuntimeError("Sequence changed during read; retry")
        empty = new_step(0)
        return capacity, revision, [r for r in rows if any(r[f] != empty[f] for f in FIELDS)]

    def idle(self):
        if int(self.fresh("Running")) or int(self.fresh("CompileBusy")):
            raise RuntimeError("Sequence running or compiling")

    def apply(self, steps, baseline, capacity, revision):
        desired = validate_execution_order(steps, capacity)
        self.idle()
        if self.capacity() != capacity or self.revision() != revision:
            raise RuntimeError("IOC sequence changed; read again before applying")
        old = {r["id"]: r for r in baseline}
        new = {r["id"]: r for r in desired}
        # An unchanged, revision-checked baseline needs no edit or table scan.
        if old == new:
            return capacity, revision, [dict(row) for row in baseline]
        for index in sorted(old.keys() | new.keys()):
            row = new.get(index, dict(new_step(0), id=index))
            if row == old.get(index):
                continue
            self.idle()
            if self.revision() != revision:
                raise RuntimeError("Concurrent edit; apply may be partial, read IOC again")
            self.put("Edit-Index", index)
            for field in FIELDS:
                value = row[field]
                if field in TEXT_FIELDS:
                    value = list(value.encode("utf-8") + b"\0")
                self.put("Edit-" + field, value)
            if self.revision() != revision:
                raise RuntimeError("Concurrent edit before apply")
            self.put("Edit-Apply", 1)
            actual = self.read_step(index)
            if actual != row:
                raise RuntimeError("Step readback mismatch; read IOC again")
            updated = self.revision()
            if (updated - revision) % (2**32) != 2:
                raise RuntimeError("Unexpected revision change; read IOC again")
            revision = updated
        result = self.read_table()
        if result[1] != revision:
            raise RuntimeError("Sequence changed after apply")
        return result

    def command(self, name, revision=None):
        if name not in ("Compile", "Arm", "Start", "Stop", "Reset"):
            raise ValueError("Unknown command")
        if name != "Stop":
            self.idle()
            if revision is None or self.revision() != revision:
                raise RuntimeError("Read current configuration first")
            if name == "Arm" and not int(self.fresh("Valid")):
                raise RuntimeError("Compile successfully first")
            if name == "Start" and not (int(self.fresh("Valid")) and int(self.fresh("Armed"))):
                raise RuntimeError("Compile and arm first")
        self.put("Cmd-" + name, 1)
