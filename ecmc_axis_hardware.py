"""Compatibility alias for motion.ecmc_axis_hardware."""
import sys
from motion import ecmc_axis_hardware as _implementation
sys.modules[__name__] = _implementation
