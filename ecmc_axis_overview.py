"""Compatibility alias for motion.ecmc_axis_overview."""
import sys
from motion import ecmc_axis_overview as _implementation
sys.modules[__name__] = _implementation
