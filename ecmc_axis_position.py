"""Compatibility alias for motion.ecmc_axis_position."""
import sys
from motion import ecmc_axis_position as _implementation
sys.modules[__name__] = _implementation
