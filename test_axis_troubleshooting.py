import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import unittest
from qt_compat import QtWidgets
from ecmc_axis_troubleshooting import AxisTroubleshooting, display_sample, selected_axes

class TroubleshootingTest(unittest.TestCase):
    def test_limits(self):
        self.assertEqual(display_sample('-LimFwd',1)[0],'No')
        self.assertEqual(display_sample('-LimFwd',0),('Yes','#c43c3c'))
        self.assertEqual(display_sample('-ErrId',None)[0],'—')
    def test_demo(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        axes=[dict(id='1',name='A',motor='DEMO:A'),dict(id='2',name='B',motor='DEMO:B')]
        self.assertEqual(len(selected_axes(axes+axes)),2)
        pane=AxisTroubleshooting(axes,axes,demo=True)
        pane.show()
        app.processEvents()
        self.assertEqual(len(pane.cards),2)
        # Offscreen Qt backends choose different default window sizes.
        # Explicitly reveal each card before checking its live readback.
        for index,base,expected in ((0,'DEMO:A','10 mm'),(1,'DEMO:B','15 mm')):
            pane.scroll.ensureWidgetVisible(pane._axis_widgets[index],0,0)
            app.processEvents()
            pane._tick()
            self.assertIn(base,pane._visible_axes())
            self.assertEqual(pane.cards[index][1]['-PosAct'].text(),expected)
        pane.scroll.ensureWidgetVisible(pane._axis_widgets[0],0,0)
        app.processEvents()
        pane._tick()
        self.assertFalse(pane.leases)
        pane._move('DEMO:A','20','5')
        self.assertTrue(pane.models['DEMO:A'].active)
        pane.set_write_protected(True)
        self.assertFalse(pane.controls['DEMO:A'][0].isEnabled())
        pane._command('DEMO:A','stop')
        self.assertFalse(pane.models['DEMO:A'].active)
        pane.set_write_protected(False)
        self.assertTrue(pane.controls['DEMO:A'][0].isEnabled())
        pane.hide()
        self.assertFalse(pane.timer.isActive())
        pane.close()
