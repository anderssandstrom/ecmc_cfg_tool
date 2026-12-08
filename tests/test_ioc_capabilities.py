"""Compatibility checks using simulated CA interfaces; no IOC required."""
import unittest

from ecmc_ioc_tree import discover_ioc
from ecmc_plc_metadata import fetch_write_enabled


class FakeClient:
    def __init__(self, version, suffixes=()):
        self.values = {"TEST:IOC:MCU-Cfg-Info": "ecmc v" + version}
        self.values.update({"TEST:IOC:" + suffix: 0 for suffix in suffixes})

    def get(self, pv, as_string=True):
        return self.values.get(pv)

    get_optional = get


class CapabilityTests(unittest.TestCase):
    def test_older_ioc(self):
        for version in ("11.0.8", "11.2.0"):
            with self.subTest(version=version):
                result = discover_ioc(FakeClient(version), "TEST:IOC")
                self.assertEqual(result["ecmc_version"], version)
                self.assertFalse(result["capabilities"]["rt_trend"])
                self.assertFalse(result["capabilities"]["plc_write"])

    def test_new_ioc(self):
        result = discover_ioc(FakeClient("11.2.3_RC1", (
            "MCU-Sampler-State", "MCU-Sampler-FrameMode",
            "MCU-PlcWriteEna-RB", "MCU-RTLog-Cnt",
        )), "TEST:IOC")
        self.assertEqual(result["ecmc_version"], "11.2.3_RC1")
        self.assertTrue(result["capabilities"]["rt_trend"])
        self.assertTrue(result["capabilities"]["plc_write"])
        self.assertTrue(result["capabilities"]["rt_log"])

    def test_partial_interface(self):
        result = discover_ioc(FakeClient("11.2.3_RC1", (
            "MCU-Sampler-State",
        )), "TEST:IOC")
        self.assertTrue(result["capabilities"]["fast_sampler"])
        self.assertFalse(result["capabilities"]["rt_trend"])

    def test_unknown_version_does_not_prevent_discovery(self):
        result = discover_ioc(FakeClient("unknown", (
            "MCU-Sampler-State", "MCU-Sampler-FrameMode",
        )), "TEST:IOC")
        self.assertEqual(result["ecmc_version"], "")
        self.assertTrue(result["capabilities"]["rt_trend"])


class FakePV:
    def __init__(self, connected=True, value=1, write_access=True):
        self.connected = connected
        self.value = value
        self.write_access = write_access

    def wait_for_connection(self, timeout):
        return self.connected

    def get_with_metadata(self, **kwargs):
        return {"value": self.value, "severity": 0}


class FakeEpics:
    def __init__(self, admission, command):
        self.admission = admission
        self.command = command

    def PV(self, name, **kwargs):
        return self.command if name.endswith(".BOUT") else self.admission


class WritePermissionTests(unittest.TestCase):
    def test_permissions(self):
        for admission, command, expected in (
            (FakePV(), FakePV(), True),
            (FakePV(), FakePV(write_access=False), False),
            (FakePV(value=0), FakePV(), False),
            (FakePV(connected=False), FakePV(), None),
            (FakePV(), FakePV(connected=False), None),
        ):
            with self.subTest(expected=expected):
                self.assertIs(fetch_write_enabled("TEST", epics_module=FakeEpics(
                    admission, command)), expected)


if __name__ == "__main__":
    unittest.main()
