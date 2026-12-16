"""Compatibility alias for analysis.ecmc_iso230_analysis."""
import sys
from analysis import ecmc_iso230_analysis as _implementation
sys.modules[__name__] = _implementation
