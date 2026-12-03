import unittest
from ecmc_plc_metadata import writable_plc_name, write_plc_once


class FakeClient:
    command_pv = "TEST:MCU-Cmd.AOUT"

    def __init__(self, responses):
        self.responses = iter(responses)
        self.commands = []

    def query(self, command):
        self.commands.append(command)
        result = next(self.responses)
        if isinstance(result, Exception):
            raise result
        return result


class TestPlcWriteOnce(unittest.TestCase):
    def test_names(self):
        self.assertTrue(writable_plc_name("Local", "static.counter"))
        self.assertTrue(writable_plc_name("Global", "global.counter"))
        self.assertFalse(writable_plc_name("Global", "ax1.pos"))
        self.assertFalse(writable_plc_name("Local", "static.x,1"))
        self.assertFalse(writable_plc_name("Local", "global.counter"))

    def test_acknowledged(self):
        client = FakeClient(["7", "OK", "1", "3"])
        self.assertEqual(write_plc_once("TEST", 3, "Local", "static.counter",
                                       10., command_client=client), 8)
        self.assertEqual(client.commands, ["GetPLCWriteToken()",
                         "WritePLCVarOnce(3,static.counter,10,8)",
                         "GetPLCWriteStatus(8)", "GetPLCWriteStatus(8)"])

    def test_rejected_or_uncertain(self):
        for responses in (["7", "Error: 123"], ["7", TimeoutError("transport")],
                          ["7", "OK", "0"], ["7", "OK", "4"]):
            client = FakeClient(responses)
            with self.assertRaises(RuntimeError):
                write_plc_once("TEST", 3, "Local", "static.counter",
                               10., command_client=client)
            self.assertEqual(sum(c.startswith("WritePLCVarOnce(")
                                 for c in client.commands), 1)

    def test_invalid_value(self):
        client = FakeClient([])
        with self.assertRaises(ValueError):
            write_plc_once("TEST", 3, "Local", "static.counter",
                           float("nan"), command_client=client)
        self.assertEqual(client.commands, [])


if __name__ == "__main__":
    unittest.main()
