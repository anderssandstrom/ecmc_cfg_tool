"""Compatibility alias for motion.ecmc_axis_diagnostics."""
import sys
from motion import ecmc_axis_diagnostics as _implementation
sys.modules[__name__] = _implementation
