"""Offline regression checks for compact axis controls and trend interaction."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import time
import unittest
from qt_compat import QtCore, QtWidgets
from ecmc_axis_expert_panel import AxisExpertPanel
from ecmc_tuning_qt import Trend


class WheelEvent:
    def __init__(self, pos, modifiers):
        self._pos = pos
        self._modifiers = modifiers
        self.accepted = False

    def position(self):
        return self._pos

    def angleDelta(self):
        return QtCore.QPoint(0, 120)

    def modifiers(self):
        return self._modifiers

    def accept(self):
        self.accepted = True


class AxisTrendInteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def test_axis_resize_and_tweak(self):
        for interface, suffix in (("native", "-TwkDstCmd"), ("motor", ".TWV")):
            with self.subTest(interface=interface):
                panel = AxisExpertPanel("DEMO:X", 1, demo=True, interface=interface)
                try:
                    panel.resize(1100, 650)
                    panel.show()
                    self.app.processEvents()
                    panel._tick()
                    self.assertEqual(panel.tweak_suffix, suffix)
                    self.assertIn("DEMO:X"+suffix, panel._labels)
                    self.assertTrue(panel.tweak_value.isVisible())
                    self.assertEqual(float(panel.tweak_value.text()), 0.1)
                    def rect(w):
                        return QtCore.QRect(w.mapTo(panel, QtCore.QPoint()), w.size())
                    # Move controls and tweak controls occupy distinct rows.
                    # All controls must be aligned within their row and nonoverlapping.
                    tweak = rect(panel.tweak_value)
                    move = rect(panel.move_button)
                    second = list(panel._tweak_buttons) + [
                        panel.enable_button] + list(panel._jog_buttons)
                    first = [panel.move_mode, panel.move_target, panel.move_velocity]
                    for widget in second:
                        self.assertLess(abs(rect(widget).center().y() - tweak.center().y()), 12)
                    for widget in first:
                        self.assertLess(abs(rect(widget).center().y() - move.center().y()), 12)
                    self.assertLess(move.bottom(), tweak.top())
                    controls = first + [panel.move_button, panel.tweak_value] + second
                    for i, widget in enumerate(controls):
                        for other in controls[i+1:]:
                            self.assertFalse(rect(widget).intersects(rect(other)))
                    for button in (panel.stop_button,panel.kill_button):
                        self.assertTrue(button.isVisible())
                        self.assertGreater(rect(button).left(),rect(panel.move_button).right())
                    self.assertFalse(hasattr(panel, "tweak_apply"))
                    writes = []
                    original_write = panel._write
                    panel._write = lambda suffix, values: writes.append((suffix, values))
                    try:
                        panel.tweak_value.setText("0.5")
                        panel.tweak_value.textEdited.emit("0.5")
                        self.assertEqual(writes, [])
                        panel.tweak_value.editingFinished.emit()
                        panel.tweak_value.editingFinished.emit()
                        self.assertEqual(writes, [(suffix, (0.5,))])
                    finally:
                        panel._write = original_write
                    before = panel.detail_tabs.height()
                    height = panel._overview.height()
                    panel.resize(panel.width(), panel.height()+220)
                    self.app.processEvents()
                    self.assertEqual(panel._overview.height(), height)
                    self.assertGreater(panel.detail_tabs.height(), before)
                    widgets = [panel._overview, panel.move_button, panel.tweak_value,
                               panel.detail_tabs]
                    for i, first in enumerate(widgets):
                        for second in widgets[i+1:]:
                            self.assertFalse(rect(first).intersects(rect(second)))
                finally:
                    panel.close()
                    panel.deleteLater()
                    self.app.processEvents()

    def test_frozen_zoom_and_reset(self):
        trend = Trend([("x", "Position", "#287bc0")])
        try:
            trend.resize(700, 300)
            now = time.monotonic()
            for i in range(10):
                trend.append("x", now-10+i, float(i))
            trend.freeze(True)
            trend.show()
            self.app.processEvents()
            trend.repaint()
            rect, original = trend._paint_view
            event = WheelEvent(rect.center(), QtCore.Qt.ShiftModifier)
            trend.wheelEvent(event)
            self.assertTrue(event.accepted)
            zoomed = trend._view
            self.assertLess(zoomed[0][1]-zoomed[0][0], original[0][1]-original[0][0])
            self.assertEqual(zoomed[1:], original[1:])
            trend.append("x", time.monotonic(), 1000.)
            trend.repaint()
            self.assertEqual(trend._paint_view[1], zoomed)
            self.assertEqual(len(trend.frozen[1]["x"]), 10)
            trend.freeze(False)
            self.assertIsNone(trend._view)
        finally:
            trend.close()
            trend.deleteLater()
            self.app.processEvents()
