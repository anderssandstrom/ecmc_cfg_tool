"""Compatibility alias for hardware.ecmc_hardware_write."""
import sys
from hardware import ecmc_hardware_write as _implementation
sys.modules[__name__] = _implementation
