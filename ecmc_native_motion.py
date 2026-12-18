"""Compatibility alias for motion.ecmc_native_motion."""
import sys
from motion import ecmc_native_motion as _implementation
sys.modules[__name__] = _implementation
