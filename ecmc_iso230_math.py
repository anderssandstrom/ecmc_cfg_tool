"""Compatibility alias for analysis.ecmc_iso230_math."""
import sys
from analysis import ecmc_iso230_math as _implementation
sys.modules[__name__] = _implementation
