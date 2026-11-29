"""Offline tests of background axis command acquisition."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import threading
import time
import unittest
from unittest.mock import patch
from pathlib import Path
from qt_compat import QtCore, QtWidgets
from ecmc_demo import DemoClient
from ecmc_axis_cfg import AxisYamlConfigWindow, BulkReadTask
from ecmc_parameter_conversion import from_runtime, REVERSE

ROOT = Path(__file__).resolve().parent


class SlowClient(DemoClient):
    entered = threading.Event()
    release = threading.Event()
    threads = []
    commands = []
    reads = []

    def get(self, pv, **kwargs):
        self.reads.append(str(pv))
        return super().get(pv, **kwargs)

    def put(self, pv, value, **kwargs):
        if str(pv).endswith("MCU-Cmd.AOUT"):
            self.threads.append(threading.get_ident())
            self.commands.append(str(value))
            self.entered.set()
            if not self.release.wait(5):
                raise RuntimeError("Test worker release timed out")
        return super().put(pv, value, **kwargs)


class AxisBulkReadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def wait_until(self, condition):
        end = time.monotonic() + 5
        while not condition() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(condition())

    def setUp(self):
        SlowClient.entered.clear()
        SlowClient.release.clear()
        SlowClient.threads.clear()
        SlowClient.commands.clear()
        SlowClient.reads.clear()
        self.window = AxisYamlConfigWindow(
            catalog_path=str(ROOT/"ecmc_commands.json"),
            yaml_path=str(ROOT/"axis_template.yaml"), mapping_path="",
            default_cmd_pv="DEMO:MCU-Cmd.AOUT",
            default_qry_pv="DEMO:MCU-Cmd.AINP", timeout=.1,
            title_prefix="DEMO", demo=True, auto_read_on_startup=False)
        self.window.show()
        self.app.processEvents()
        self.window.demo = False
        self.window._axis_is_real_cache["1"] = True
        self.client_patch = patch("ecmc_axis_cfg.EpicsClient", SlowClient)
        self.client_patch.start()

    def tearDown(self):
        SlowClient.release.set()
        self.window.close()
        for name in ('_bulk_thread', '_poll_thread'):
            worker = getattr(self.window, name, None)
            if worker is not None:
                worker.join(6)
                self.assertFalse(worker.is_alive())
        self.app.processEvents()
        self.window.deleteLater()
        self.app.processEvents()
        self.client_patch.stop()

    def test_worker_keeps_gui_responsive_and_copies_after_completion(self):
        w = self.window
        with patch.object(w, "_copy_read_to_set", wraps=w._copy_read_to_set) as copy:
            self.assertTrue(w._start_bulk_read(copy_after=True))
            self.wait_until(SlowClient.entered.is_set)
            self.assertNotEqual(SlowClient.threads[0], threading.get_ident())
            self.assertFalse(w.write_all_btn.isEnabled())
            self.assertFalse(w.axis_pick_combo.isEnabled())
            self.assertFalse(w._poll_timer.isActive())
            copy.assert_not_called()
            fired = []
            QtCore.QTimer.singleShot(0, lambda: fired.append(True))
            self.wait_until(lambda: bool(fired))
            SlowClient.release.set()
            self.wait_until(lambda: not w._read_all_in_progress)
            copy.assert_called_once()
            self.assertTrue(w.read_all_btn.isEnabled())

    def test_cancel_skips_copy(self):
        w = self.window
        with patch.object(w, "_copy_read_to_set") as copy:
            self.assertTrue(w._start_bulk_read(copy_after=True))
            self.wait_until(SlowClient.entered.is_set)
            w._request_read_all_cancel()
            SlowClient.release.set()
            self.wait_until(lambda: not w._read_all_in_progress)
            copy.assert_not_called()
            self.assertEqual(len(SlowClient.threads), 1)

    def test_close_cancels_in_flight_worker(self):
        w = self.window
        self.assertTrue(w._start_bulk_read(copy_after=True))
        self.wait_until(SlowClient.entered.is_set)
        task = w._bulk_task
        worker = w._bulk_thread
        w.close()
        self.assertTrue(task.cancelled.is_set())
        self.assertIsNone(w._bulk_task)
        SlowClient.release.set()
        worker.join(6)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(SlowClient.commands), 1)

    def test_conversion_metadata_acquired_once(self):
        SlowClient.release.set()
        paths = ("controller.TiMs", "controller.TdMs",
                 "controller.inner.TiMs", "monitoring.lag.timeMs")
        task = BulkReadTask(
            ["GetAxisCntrlKi(1)", "GetAxisCntrlKd(1)",
             "GetAxisCntrlInnerKi(1)", "GetAxisMonPosLagTime(1)"],
            "DEMO:MCU-Cmd.AOUT", "DEMO:MCU-Cmd.AINP", .1,
            paths=paths, rate_pv="DEMO:MCU-Cfg-Rate", axis_id="1")
        worker = threading.Thread(target=task.run)
        worker.start()
        worker.join(6)
        self.assertFalse(worker.is_alive())
        self.assertEqual(SlowClient.reads.count("DEMO:MCU-Cfg-Rate"), 1)
        self.assertEqual(SlowClient.commands.count("GetAxisCntrlKp(1)"), 1)
        self.assertEqual(SlowClient.commands.count("GetAxisCntrlInnerKp(1)"), 1)
        expected = [200., 5., 500., 100.]
        for index, path in enumerate(paths):
            kind, i, ok, msg, metadata = task.results.get_nowait()
            self.assertEqual((kind, i, ok), ("result", index, True))
            raw = msg.split(": ", 1)[1]
            value = from_runtime(path, raw, metadata["rate"],
                                 metadata.get(path.rsplit(".", 1)[0]))
            self.assertAlmostEqual(float(value), expected[index])
        self.assertEqual(task.results.get_nowait(), ("finished", False, ""))


    def test_discovery_inventory_and_cached_types(self):
        w = self.window
        values = {
            "DEMO:MCU-Cfg-AX-FrstObjId": "1",
            "DEMO:MCU-Cfg-AX1-Pfx": "DEV:",
            "DEMO:MCU-Cfg-AX1-Nam": "X",
            "DEV:X-Type": "REAL",
            "DEMO:MCU-Cfg-AX1-NxtObjId": "3",
            "DEMO:MCU-Cfg-AX3-Pfx": "DEV",
            "DEMO:MCU-Cfg-AX3-Nam": "Gap",
            "DEV:Gap-Type": "VIRTUAL",
            "DEMO:MCU-Cfg-AX3-NxtObjId": "1",
        }
        calls = []
        class InventoryClient:
            def __init__(self, timeout):
                pass
            def get(self, pv, **kwargs):
                calls.append((pv, threading.get_ident()))
                return values[pv]
        with patch("ecmc_axis_cfg.EpicsClient", InventoryClient):
            w._start_axis_discovery("DEMO")
            self.wait_until(lambda: w._startup_discovery is None)
        self.assertEqual([a["axis_id"] for a in w._discovered_axes], ["1", "3"])
        self.assertEqual(w._resolve_motor_record_name("3"), "DEV:Gap")
        self.assertTrue(w._axis_is_real("1"))
        self.assertFalse(w._axis_is_real("3"))
        self.assertTrue(all(t != threading.get_ident() for _, t in calls))
        with patch.object(w.client, "get", side_effect=AssertionError("Unexpected synchronous read")) as get:
            w._set_axis_id("3")
            self.assertFalse(w._axis_is_real())
            get.assert_not_called()
        self.assertTrue(w.read_all_btn.isEnabled())

    def test_discovery_cancellation_discards_partial_inventory(self):
        w = self.window
        entered, release = threading.Event(), threading.Event()
        calls = []
        class BlockedClient:
            def __init__(self, timeout):
                pass
            def get(self, pv, **kwargs):
                calls.append(pv)
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("test release timed out")
                return "1"
        with patch("ecmc_axis_cfg.EpicsClient", BlockedClient):
            try:
                w._start_axis_discovery("DEMO")
                self.wait_until(entered.is_set)
                self.assertFalse(w.axis_pick_combo.isEnabled())
                self.assertTrue(w.cancel_read_all_btn.isEnabled())
                w._request_read_all_cancel()
            finally:
                release.set()
            self.wait_until(lambda: w._startup_discovery is None)
        self.assertIsNone(w._discovered_axes)
        self.assertEqual(len(calls), 1)
        self.assertTrue(w.axis_pick_combo.isEnabled())
        self.assertTrue(w.read_all_btn.isEnabled())


    def _prepare_poll_row(self):
        w = self.window
        row = next(r for r in w._leaf_rows if not r.get("blocked")
                   and (r.get("pair") or {}).get("get")
                   and r["path"] not in REVERSE)
        item = row["item"]
        while item.parent() is not None:
            item = item.parent()
            item.setExpanded(True)
        self.assertTrue(w._row_is_visible_for_poll(row))
        w._set_poll_checkbox_state(row, True, suppress_signal=True)
        w._poll_timer.stop()
        return row

    def test_poll_does_not_overlap_and_keeps_controls_enabled(self):
        w = self.window
        row = self._prepare_poll_row()
        with patch.object(w, "_visible_poll_rows", return_value=[row]), \
             patch.object(w, "_row_is_visible_for_poll", return_value=True), \
             patch.object(w, "_apply_read_result", wraps=w._apply_read_result) as apply:
            w._poll_checked_rows_once()
            self.wait_until(SlowClient.entered.is_set)
            task = w._poll_task
            self.assertTrue(w.write_all_btn.isEnabled())
            self.assertTrue(w.axis_pick_combo.isEnabled())
            w._poll_checked_rows_once()
            self.assertIs(w._poll_task, task)
            self.assertEqual(len(SlowClient.commands), 1)
            fired = []
            QtCore.QTimer.singleShot(0, lambda: fired.append(True))
            self.wait_until(lambda: bool(fired))
            SlowClient.release.set()
            self.wait_until(lambda: w._poll_task is None)
            apply.assert_called_once()
            self.assertEqual(len(SlowClient.commands), 1)

    def test_poll_discards_results_after_context_change(self):
        w = self.window
        row = self._prepare_poll_row()
        with patch.object(w, "_visible_poll_rows", return_value=[row]), \
             patch.object(w, "_row_is_visible_for_poll", return_value=True), \
             patch.object(w, "_apply_read_result") as apply:
            w._poll_checked_rows_once()
            self.wait_until(SlowClient.entered.is_set)
            task = w._poll_task
            w.qry_pv.setText("OTHER:MCU-Cmd.AINP")
            SlowClient.release.set()
            self.wait_until(lambda: w._poll_task is None)
            self.assertTrue(task.cancelled.is_set())
            apply.assert_not_called()

    def test_poll_cancel_discards_in_flight_result(self):
        w = self.window
        row = self._prepare_poll_row()
        with patch.object(w, "_visible_poll_rows", return_value=[row]), \
             patch.object(w, "_row_is_visible_for_poll", return_value=True), \
             patch.object(w, "_apply_read_result") as apply:
            w._poll_checked_rows_once()
            self.wait_until(SlowClient.entered.is_set)
            task = w._poll_task
            w._cancel_poll_batch()
            w._poll_checked_rows_once()
            self.assertIs(w._poll_task, task)
            SlowClient.release.set()
            self.wait_until(lambda: w._poll_task is None)
            apply.assert_not_called()
            self.assertEqual(len(SlowClient.commands), 1)
