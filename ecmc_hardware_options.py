"""Compatibility alias for hardware.ecmc_hardware_options."""
import sys
from hardware import ecmc_hardware_options as _implementation
sys.modules[__name__] = _implementation
