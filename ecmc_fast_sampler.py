"""Compatibility alias for analysis.ecmc_fast_sampler."""
import sys
from analysis import ecmc_fast_sampler as _implementation
sys.modules[__name__] = _implementation
