"""Compatibility alias for motion.ecmc_parameter_conversion."""
import sys
from motion import ecmc_parameter_conversion as _implementation
sys.modules[__name__] = _implementation
