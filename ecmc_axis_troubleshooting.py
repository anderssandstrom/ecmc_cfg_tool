"""Compatibility alias for motion.ecmc_axis_troubleshooting."""
import sys
from motion import ecmc_axis_troubleshooting as _implementation
sys.modules[__name__] = _implementation
