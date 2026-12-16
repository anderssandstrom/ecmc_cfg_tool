"""Compatibility alias for motion.ecmc_axis_write."""
import sys
from motion import ecmc_axis_write as _implementation
sys.modules[__name__] = _implementation
