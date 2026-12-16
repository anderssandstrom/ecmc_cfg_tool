"""Compatibility alias for hardware.ecmc_hardware_inventory."""
import sys
from hardware import ecmc_hardware_inventory as _implementation
sys.modules[__name__] = _implementation
