"""Offline troubleshooting tweak regression: repeatable native edge and guard."""
import unittest
from ecmc_axis_position import TweakTask
from ecmc_axis_diagnostics import NATIVE_ACTIONS


class FakeTweak(TweakTask):
    def __init__(self, direction, actual=0.):
        super().__init__("TEST", direction, .5)
        self.actual = actual
        self.writes = []
        self.connected = {}
        self.errors = []
        self.signals.finished.connect(self.errors.append)
    def _connect(self, key, suffix):
        self.connected[key] = suffix
    def _value(self, key):
        return {"Low": -1., "High": 1., "LowEna": 1, "HighEna": 1,
                "PosAct": self.actual}[key]
    def _ready(self):
        assert self.ioc_handles_enable
    def _bit(self, bit):
        return 0
    def _motor_put(self, key, value):
        self.writes.append((key, value))


class TweakTest(unittest.TestCase):
    def test_repeatable_edge(self):
        for direction, suffix in ((1, "-TwkFwdCmd"), (-1, "-TwkBwdCmd")):
            task = FakeTweak(direction)
            task.run()
            task.run()
            self.assertEqual(task.connected["Trigger"], suffix)
            self.assertEqual(task.writes, [("Distance", .5), ("Trigger", 0),
                                           ("Trigger", 1)] * 2)
    def test_limit_prevents_writes(self):
        task = FakeTweak(1, .8)
        task.run()
        self.assertEqual(task.writes, [])
    def test_expert_uses_same_edge(self):
        actions = {suffix: values for _, suffix, values in NATIVE_ACTIONS}
        self.assertEqual(actions["-TwkFwdCmd"], (0, 1))
        self.assertEqual(actions["-TwkBwdCmd"], (0, 1))
