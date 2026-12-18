"""Compatibility alias for analysis.ecmc_trend_hold."""
import sys
from analysis import ecmc_trend_hold as _implementation
sys.modules[__name__] = _implementation
