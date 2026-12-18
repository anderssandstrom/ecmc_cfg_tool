"""Compatibility alias for motion.ecmc_encoder_homing_panel."""
import sys
from motion import ecmc_encoder_homing_panel as _implementation
sys.modules[__name__] = _implementation
