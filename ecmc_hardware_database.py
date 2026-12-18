"""Compatibility alias for hardware.ecmc_hardware_database."""
import sys
from hardware import ecmc_hardware_database as _implementation
sys.modules[__name__] = _implementation
