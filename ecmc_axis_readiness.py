"""Compatibility alias for motion.ecmc_axis_readiness."""
import sys
from motion import ecmc_axis_readiness as _implementation
sys.modules[__name__] = _implementation
