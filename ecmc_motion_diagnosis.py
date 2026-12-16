"""Compatibility alias for motion.ecmc_motion_diagnosis."""
import sys
from motion import ecmc_motion_diagnosis as _implementation
sys.modules[__name__] = _implementation
