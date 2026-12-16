"""Compatibility alias for hardware.ecmc_sdo_compare."""
import sys
from hardware import ecmc_sdo_compare as _implementation
sys.modules[__name__] = _implementation
