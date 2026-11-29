import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import unittest
from qt_compat import QtWidgets
from ecmc_axis_diagnostics import format_engineering_value, display_decimal_places
from ecmc_encoder_overview import EncoderOverview
from unittest.mock import patch

class PrecisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    def test_decimal_places(self):
        self.assertEqual(format_engineering_value(.097396851,3),"0.097")
        self.assertEqual(format_engineering_value(0,3),"0.000")
        self.assertEqual(display_decimal_places(None,4),4)
        self.assertEqual(display_decimal_places(2.5,4),4)
    def test_encoder_table(self):
        panel=EncoderOverview("TEST",demo=True)
        panel.show()
        panel.set_axis_state(2,1)
        try:
            original=panel._read
            with patch.object(panel,"_read",side_effect=lambda i,f: (2 if i==1 else 5) if f.endswith(".PREC") else original(i,f)):
                panel._tick()
                self.assertEqual(panel.table.item(0,1).text(),"10.00")
                self.assertEqual(panel.table.item(1,1).text(),"10.00100")
                self.assertEqual(panel.table.item(1,2).text(),"0.00100")
                panel.set_precision(False,4)
                self.assertEqual(panel.table.item(1,1).text(),"10.0010")
                self.assertEqual(panel.table.item(1,7).text(),"0x0")
        finally:
            panel.close()

    def test_prefill_respects_precision_and_keeps_manual_draft(self):
        from ecmc_axis_expert_panel import AxisExpertPanel
        from types import SimpleNamespace
        fields = [QtWidgets.QLineEdit() for _ in range(3)]
        fake = SimpleNamespace(interface=SimpleNamespace(currentData=lambda: "native"),
            move_mode=SimpleNamespace(currentData=lambda: "abs"), move_target=fields[0],
            move_velocity=fields[1], jog_speed=fields[2], _draft_dirty=set(),
            _format_display=lambda suffix,value: format_engineering_value(value,3))
        samples={"-TgtPosCmd":-0.30000000000000004,"-TgtVelCmd":1.0000000000000002}
        AxisExpertPanel._prefill_move(fake,samples)
        self.assertEqual([f.text() for f in fields],["-0.300","1.000","1.000"])
        fields[0].setText("0.123456789")
        fake._draft_dirty.add("target")
        AxisExpertPanel._prefill_move(fake,samples)
        self.assertEqual(fields[0].text(),"0.123456789")
