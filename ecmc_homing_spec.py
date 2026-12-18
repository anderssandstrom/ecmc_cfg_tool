"""Compatibility alias for motion.ecmc_homing_spec."""
import sys
from motion import ecmc_homing_spec as _implementation
sys.modules[__name__] = _implementation
