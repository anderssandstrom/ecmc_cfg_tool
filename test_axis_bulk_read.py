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
from ecmc_axis_cfg import AxisYamlConfigWindow

ROOT = Path(__file__).resolve().parent


class SlowClient(DemoClient):
    entered = threading.Event()
    release = threading.Event()
    threads = []

    def put(self, pv, value, **kwargs):
        if str(pv).endswith("MCU-Cmd.AOUT"):
            self.threads.append(threading.get_ident())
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
        self.assertTrue(QtCore.QThreadPool.globalInstance().waitForDone(6000))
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
