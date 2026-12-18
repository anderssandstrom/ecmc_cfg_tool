"""Compatibility alias for hardware.ecmc_hardware_panel."""
import sys
from hardware import ecmc_hardware_panel as _implementation
sys.modules[__name__] = _implementation
