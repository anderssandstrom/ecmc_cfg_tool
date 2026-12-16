"""Compatibility alias for motion.ecmc_homing_indicators."""
import sys
from motion import ecmc_homing_indicators as _implementation
sys.modules[__name__] = _implementation
