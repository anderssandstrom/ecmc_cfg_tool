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
