"""Compatibility alias for analysis.ecmc_acquisition."""
import sys
from analysis import ecmc_acquisition as _implementation
sys.modules[__name__] = _implementation
