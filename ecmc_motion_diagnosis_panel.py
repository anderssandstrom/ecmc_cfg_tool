"""Compatibility alias for motion.ecmc_motion_diagnosis_panel."""
import sys
from motion import ecmc_motion_diagnosis_panel as _implementation
sys.modules[__name__] = _implementation
