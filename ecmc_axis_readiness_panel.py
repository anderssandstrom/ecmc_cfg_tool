"""Compatibility alias for motion.ecmc_axis_readiness_panel."""
import sys
from motion import ecmc_axis_readiness_panel as _implementation
sys.modules[__name__] = _implementation
