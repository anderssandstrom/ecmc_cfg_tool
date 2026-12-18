"""Compatibility alias for hardware.ecmc_hardware_trend."""
import sys
from hardware import ecmc_hardware_trend as _implementation
sys.modules[__name__] = _implementation
