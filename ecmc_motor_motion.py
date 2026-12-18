"""Compatibility alias for motion.ecmc_motor_motion."""
import sys
from motion import ecmc_motor_motion as _implementation
sys.modules[__name__] = _implementation
