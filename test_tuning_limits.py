"""Tuning scans respect the IOC's enabled native soft limits."""
import math
import unittest
from types import SimpleNamespace
from ecmc_tuning_qt import TuningWindow


class TuningLimitsTests(unittest.TestCase):
    def limits(self, **overrides):
        config = dict(lo=-2., hi=3., lo_enabled=1, hi_enabled=1,
                      vmax=4., vmax_enabled=1)
        config.update(overrides)
        return TuningWindow._scan_limits(SimpleNamespace(
            demo=False, read_config=lambda: config))

    def test_both_disabled_ignore_unused_bounds(self):
        self.assertEqual(self.limits(lo_enabled=0, hi_enabled=0, lo=None, hi=None),
                         (-math.inf, math.inf, 4.))

    def test_independently_enabled(self):
        self.assertEqual(self.limits(lo_enabled=0, lo=None), (-math.inf, 3., 4.))
        self.assertEqual(self.limits(hi_enabled=0, hi=None), (-2., math.inf, 4.))
        self.assertEqual(self.limits(), (-2., 3., 4.))

    def test_invalid_enabled_or_unknown_limits_rejected(self):
        for config in (dict(lo=None), dict(hi=float("nan")), dict(lo=4.),
                       dict(lo_enabled=None), dict(hi_enabled=2)):
            with self.subTest(config=config), self.assertRaises(ValueError):
                self.limits(**config)

    def test_velocity_monitor_preserved(self):
        self.assertEqual(self.limits(lo_enabled=0, hi_enabled=0, vmax_enabled=0),
                         (-math.inf, math.inf, None))
