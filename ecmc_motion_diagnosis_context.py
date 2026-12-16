"""Compatibility alias for motion.ecmc_motion_diagnosis_context."""
import sys
from motion import ecmc_motion_diagnosis_context as _implementation
sys.modules[__name__] = _implementation
