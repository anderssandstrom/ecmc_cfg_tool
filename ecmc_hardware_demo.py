"""Compatibility alias for hardware.ecmc_hardware_demo."""
import sys
from hardware import ecmc_hardware_demo as _implementation
sys.modules[__name__] = _implementation
