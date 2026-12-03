import unittest
from ecmc_plc_metadata import writable_plc_name, write_plc_once


class FakeClient:
    command_pv = "TEST:MCU-Cmd.AOUT"

    def __init__(self, responses):
        self.responses = iter(responses)
        self.commands = []

    def query(self, command, process=False):
        assert not process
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

    def test_long_command_transport(self):
        from ecmc_command_client import LongCommandClient

        class Transport:
            def __init__(self):
                self.writes = []
                self.responses = iter(["7", "OK", "3"])

            def put_char_waveform(self, pv, value):
                self.writes.append((pv, value))

            def get(self, pv, *, as_string, use_monitor):
                assert pv == "TEST:MCU-CmdLong.AINP"
                assert as_string and not use_monitor
                return next(self.responses)

        transport = Transport()
        client = LongCommandClient.for_ioc(transport, "TEST")
        name = "static.long_variable_name_for_testing"
        self.assertEqual(write_plc_once("TEST", 3, "Local", name,
                                       100000., command_client=client), 8)
        self.assertEqual(transport.writes, [
            ("TEST:MCU-CmdLong.BOUT", "GetPLCWriteToken()"),
            ("TEST:MCU-CmdLong.BOUT", f"WritePLCVarOnce(3,{name},100000,8)"),
            ("TEST:MCU-CmdLong.BOUT", "GetPLCWriteStatus(8)")])

    def test_invalid_value(self):
        client = FakeClient([])
        with self.assertRaises(ValueError):
            write_plc_once("TEST", 3, "Local", "static.counter",
                           float("nan"), command_client=client)
        self.assertEqual(client.commands, [])


if __name__ == "__main__":
    unittest.main()
