"""Compatibility alias for analysis.ecmc_timing_histogram."""
import sys
from analysis import ecmc_timing_histogram as _implementation
sys.modules[__name__] = _implementation
