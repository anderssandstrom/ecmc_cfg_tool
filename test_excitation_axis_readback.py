import unittest
from unittest.mock import Mock
from autotune.central import assert_axis

class AxisReadbackTests(unittest.TestCase):
    def client(self, readback):
        client = Mock()
        client.get_optional.return_value = readback
        client.get.side_effect = lambda name, **kw: (
            0 if name.endswith(".SEVR") else 5 if name.endswith("Axis-RB") else 6)
        return client

    def test_rejected_request_does_not_change_accepted_axis(self):
        client = self.client(5)
        assert_axis(client, "SIM", 5)
        client.put.assert_called_once_with("SIM:MCU-Excite-Axis-RB.PROC", 1, wait=True)
        with self.assertRaisesRegex(RuntimeError, "expected 6, got 5"):
            assert_axis(client, "SIM", 6)

    def test_legacy_fallback(self):
        client = self.client(None)
        assert_axis(client, "SIM", 6)
        client.put.assert_not_called()

    def test_readback_failure_does_not_fall_back(self):
        client = self.client(5)
        client.put.side_effect = RuntimeError("disconnected")
        with self.assertRaisesRegex(RuntimeError, "disconnected"):
            assert_axis(client, "SIM", 6)

if __name__ == "__main__":
    unittest.main()
