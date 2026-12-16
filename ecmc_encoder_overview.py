"""Compatibility alias for motion.ecmc_encoder_overview."""
import sys
from motion import ecmc_encoder_overview as _implementation
sys.modules[__name__] = _implementation
