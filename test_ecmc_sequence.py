"""Offline tests for the sequence document and EPICS transport."""
import unittest
from ecmc_sequence_model import ACTIONS, FIELDS, TEXT_FIELDS, new_step, dumps, loads, remap_order, rename_step_id, validate_execution_order, insert_if_else
from ecmc_sequence_io import SequenceIO, waveform_text


def step(index, action=4, **fields):
    return dict(new_step(action), id=index, Enable=1, **fields)


class FakeIOC:
    def __init__(self):
        self.capacity = 8
        self.revision = 12
        self.rows = {1: step(1, Position=-0.5), 4: dict(step(4, 9, Name="disabled wait"), Enable=0),
                     7: step(7, 19, Args="target=1")}
        self.cursor = 0
        self.edit = {}
        self.running = 0
        self.busy = 0
        self.valid = 1
        self.armed = 1
        self.writes = []
        self.conflict = False
        self.corrupt = False

    def factory(self, name, auto_monitor=False):
        ioc = self
        suffix = name.removeprefix("CUSTOM:Sequence-")
        class PV:
            write_access = True
            def wait_for_connection(self, timeout): return True
            def disconnect(self): pass
            def get(self, **kw):
                scalars = {"MaxSteps": ioc.capacity, "CfgRevision": ioc.revision,
                           "Read-Index": ioc.cursor, "Running": ioc.running,
                           "CompileBusy": ioc.busy, "Valid": ioc.valid, "Armed": ioc.armed}
                if suffix in scalars: return scalars[suffix]
                if suffix.startswith("Read-"):
                    field = suffix[5:]
                    value = ioc.rows.get(ioc.cursor, new_step(0))[field]
                    return list(value.encode() + b"\0") if field in TEXT_FIELDS else value
                raise AssertionError(suffix)
            def put(self, value, **kw):
                ioc.writes.append((suffix, value))
                if suffix.endswith(".PROC"): return 1
                if suffix == "Read-Index":
                    assert 0 <= value < ioc.capacity
                    ioc.cursor = value
                elif suffix == "Read-Cmd":
                    if ioc.conflict:
                        ioc.revision += 1
                        ioc.conflict = False
                elif suffix == "Edit-Index": ioc.edit = {"id": value}
                elif suffix == "Edit-Apply":
                    row = dict(ioc.edit)
                    if ioc.corrupt: row["Position"] += 1
                    ioc.rows[row["id"]] = row
                    ioc.revision += 2
                    ioc.valid = ioc.armed = 0
                elif suffix.startswith("Edit-"):
                    field = suffix[5:]
                    ioc.edit[field] = waveform_text(value) if field in TEXT_FIELDS else value
                elif suffix.startswith("Cmd-"): pass
                else: raise AssertionError(suffix)
                return 1
        return PV()


class DocumentTests(unittest.TestCase):
    def test_all_actions_and_disabled_roundtrip(self):
        rows = [dict(new_step(a), id=2*a, Name=f"Step {a}", Args="x=1;y=2") for a in range(len(ACTIONS))]
        self.assertEqual(loads(dumps(rows)), rows)

    def test_bad_documents(self):
        for row in (dict(step(0), Action=25), dict(step(0), Position=float("nan")),
                    dict(step(0), Name="x"*128), dict(step(0), Enable=2)):
            with self.assertRaises(ValueError): dumps([row])
        with self.assertRaises(ValueError): dumps([step(1), step(1)])

    def test_sparse_reorder_and_branch_targets(self):
        rows = [step(7, 19, Args="target=1"), step(1), step(4, 18, Args="item=foo;true_step=7;false_step=1")]
        result = remap_order(rows, 8)
        self.assertEqual([r["id"] for r in result], [1, 4, 7])
        self.assertEqual(result[0]["Args"], "target=4")
        self.assertEqual(result[2]["Args"], "item=foo;true_step=1;false_step=4")

    def test_rename_step_id(self):
        rows = [step(1), step(3, 19, Args="target=1"),
                step(5, 18, Args="item=foo;true=1;false_step=3")]
        renamed = rename_step_id(rows, 1, 6, 8)
        self.assertEqual([s["id"] for s in renamed], [3, 5, 6])
        self.assertEqual(renamed[0]["Args"], "target=6")
        self.assertEqual(renamed[1]["Args"], "item=foo;true=6;false_step=3")
        self.assertEqual(remap_order(renamed, 8), renamed)
        self.assertEqual(rows[0]["id"], 1)
        for invalid in (-1, 3, 8):
            with self.assertRaises(ValueError):
                rename_step_id(rows, 1, invalid, 8)

    def test_if_else_paths(self):
        from ecmc_sequence_graph import flow_edges
        rows = insert_if_else([step(10,9)], 0, 16)
        edges = {(a,b,label) for a,b,label,valid in flow_edges(rows) if valid}
        ids = [r["id"] for r in rows]
        self.assertIn((ids[0],ids[1],"True"), edges)
        self.assertIn((ids[0],ids[3],"False"), edges)
        self.assertIn((ids[2],ids[4],"Goto"), edges)
        self.assertIn((ids[3],ids[4],""), edges)
        self.assertNotIn((ids[2],ids[3],""), edges)
        with self.assertRaises(ValueError):
            insert_if_else([], 0, 4)

    def test_missing_target_and_capacity(self):
        with self.assertRaises(ValueError): remap_order([step(0, 19, Args="target=3")], 8)
        with self.assertRaises(ValueError): remap_order([step(8)], 8)


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.ioc = FakeIOC()
        self.io = SequenceIO("CUSTOM:Sequence-", factory=self.ioc.factory)
        self.addCleanup(self.io.close)

    def test_read_all_slots_no_motion_or_config_write(self):
        capacity, revision, rows = self.io.read_table()
        self.assertEqual((capacity, revision), (8, 12))
        self.assertEqual([r["id"] for r in rows], [1, 4, 7])
        self.assertEqual(rows[1]["Enable"], 0)
        self.assertEqual([v for k,v in self.ioc.writes if k=="Read-Index"], list(range(8)))
        self.assertFalse(any(k.startswith(("Edit-", "Cmd-")) for k,v in self.ioc.writes))

    def test_concurrent_read(self):
        self.ioc.conflict = True
        with self.assertRaisesRegex(RuntimeError, "changed during read"): self.io.read_table()

    def test_unchanged_apply_does_not_scan_or_write_steps(self):
        cap, rev, rows = self.io.read_table()
        self.ioc.writes.clear()
        self.assertEqual(self.io.apply(rows, rows, cap, rev), (cap, rev, rows))
        self.assertFalse(any(k.startswith(("Read-", "Edit-")) for k, v in self.ioc.writes))

    def test_apply_reorder_delete_and_readback(self):
        cap, rev, baseline = self.io.read_table()
        desired = remap_order([baseline[2], baseline[0]], cap)
        result = self.io.apply(desired, baseline, cap, rev)
        self.assertEqual(result[2], desired)
        self.assertEqual(result[1], rev + 6)
        self.assertFalse(any(k.startswith("Cmd-") for k,v in self.ioc.writes))

    def test_apply_rejects_unsorted_and_invalid_targets_without_writes(self):
        cap, rev, rows = self.io.read_table()
        for desired in (list(reversed(rows)),
                        [step(1, 19, Args="target=99")],
                        [step(1, 19, Args="")],
                        [step(1, 18, Args="true_step=-1")]):
            self.ioc.writes.clear()
            with self.assertRaises(ValueError):
                self.io.apply(desired, rows, cap, rev)
            self.assertEqual(self.ioc.writes, [])

    def test_apply_preserves_exact_target_text(self):
        cap, rev, rows = self.io.read_table()
        desired = [step(1), step(7, 19, Args="target=01")]
        result = self.io.apply(desired, rows, cap, rev)
        self.assertEqual(result[2], desired)

    def test_stale_revision_refuses_edit(self):
        cap, rev, rows = self.io.read_table()
        self.ioc.revision += 1
        with self.assertRaisesRegex(RuntimeError, "changed"): self.io.apply(rows, rows, cap, rev)
        self.assertFalse(any(k.startswith("Edit-") for k,v in self.ioc.writes))

    def test_running_or_compiling_refuses_edit(self):
        cap, rev, rows = self.io.read_table()
        for running,busy in ((1,0),(0,1)):
            self.ioc.running, self.ioc.busy = running,busy
            with self.assertRaisesRegex(RuntimeError, "running or compiling"): self.io.apply(rows, rows, cap, rev)
        self.assertFalse(any(k.startswith("Edit-") for k,v in self.ioc.writes))

    def test_readback_mismatch(self):
        cap, rev, rows = self.io.read_table()
        desired = [dict(r) for r in rows]
        desired[0]["Position"] = 3
        self.ioc.corrupt = True
        with self.assertRaisesRegex(RuntimeError, "mismatch"): self.io.apply(desired, rows, cap, rev)

    def test_start_requires_valid_and_armed(self):
        for valid,armed in ((0,1),(1,0)):
            self.ioc.valid,self.ioc.armed = valid,armed
            with self.assertRaisesRegex(RuntimeError, "Compile and arm"): self.io.command("Start", 12)
        self.assertNotIn(("Cmd-Start",1), self.ioc.writes)
        self.ioc.valid = self.ioc.armed = 1
        self.io.command("Start",12)
        self.assertIn(("Cmd-Start",1), self.ioc.writes)

    def test_stop_allowed_running(self):
        self.ioc.running = 1
        self.io.command("Stop")
        self.assertIn(("Cmd-Stop",1), self.ioc.writes)


if __name__ == "__main__":
    unittest.main()
