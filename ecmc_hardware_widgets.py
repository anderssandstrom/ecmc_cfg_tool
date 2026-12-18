"""Compatibility alias for hardware.ecmc_hardware_widgets."""
import sys
from hardware import ecmc_hardware_widgets as _implementation
sys.modules[__name__] = _implementation
