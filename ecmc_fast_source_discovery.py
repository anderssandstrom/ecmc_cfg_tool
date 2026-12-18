"""Compatibility alias for analysis.ecmc_fast_source_discovery."""
import sys
from analysis import ecmc_fast_source_discovery as _implementation
sys.modules[__name__] = _implementation
