"""Compatibility entry point for hardware.ecmc_hardware_catalog."""
import sys
from hardware import ecmc_hardware_catalog as _implementation
sys.modules[__name__] = _implementation
