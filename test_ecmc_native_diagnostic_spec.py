import unittest
from ecmc_native_diagnostic_spec import diagnostic_rows

class NativeDiagnosticSpecTest(unittest.TestCase):
    def test_plc(self):
        rows=diagnostic_rows("IOC:", "plc", 3)
        self.assertIn(("Scan time","IOC:PLC03-ScanTime","seconds"),rows)
        self.assertIn(("Enabled","IOC:PLC03-EnaCmd","switch"),rows)

    def test_state_machine(self):
        rows=diagnostic_rows("IOC","state_machine",12)
        self.assertIn(("Current phase","IOC:SM12-StatTxt","text"),rows)
        self.assertIn(("Requested state","IOC:SM12-StateCmd","enum"),rows)

    def test_thread(self):
        rows=diagnostic_rows("IOC","thread")
        self.assertIn(("Latency maximum","IOC:MCU-ThdLatMax","ns"),rows)
        self.assertFalse(any(mode in ("switch","enum") for _,_,mode in rows))

    def test_optional_profiles(self):
        rows=diagnostic_rows("IOC", "asyn_profile")
        self.assertEqual(len(rows),48)
        self.assertEqual(len({pv for _,pv,_ in rows}),48)
        self.assertIn(("Dispatch maximum","IOC:MCU-AsynDispatchMax","ns"),rows)
        self.assertIn(("80plus dispatch count","IOC:MCU-AsynW80plus-DispCnt","number"),rows)
        plc=diagnostic_rows("IOC","plc_profile",3)
        self.assertEqual(len(plc),12)
        self.assertIn(("Eval maximum","IOC:PLC03-ProfileEvalMax","us"),plc)
        self.assertIn(("Profiling enabled","IOC:PLC03-ProfileEnable","switch"),plc)
        self.assertIn(("Execution average","IOC:MCU-ThdExeAvg","ns"),diagnostic_rows("IOC","thread"))

    def test_plugin_profile(self):
        rows=diagnostic_rows("IOC","plugin_profile",5)
        self.assertEqual(len(rows),4)
        self.assertIn(("Execution maximum","IOC:PLG05-ProfileExeMax","ns"),rows)
        self.assertIn(("Profiling enabled","IOC:PLG05-ProfileEnable","switch"),rows)

    def test_safety_profile(self):
        rows=diagnostic_rows("IOC:", "safety_profile")
        self.assertEqual(len(rows),5)
        self.assertIn(("Profiling enabled","IOC:MCU-SafetyProfileEnable","switch"),rows)
        self.assertIn(("Execution minimum","IOC:MCU-SafetyExeMin","ns"),rows)
        self.assertIn(("Execution maximum","IOC:MCU-SafetyExeMax","ns"),rows)

    def test_invalid(self):
        for args in (("", "thread"),("IOC","other"),("IOC","plc",-1)):
            with self.assertRaises(ValueError):
                diagnostic_rows(*args)
