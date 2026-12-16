"""Compatibility alias for motion.ecmc_axis_compare."""
import sys
from motion import ecmc_axis_compare as _implementation
sys.modules[__name__] = _implementation
