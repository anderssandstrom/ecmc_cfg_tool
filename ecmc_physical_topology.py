"""Compatibility alias for hardware.ecmc_physical_topology."""
import sys
from hardware import ecmc_physical_topology as _implementation
sys.modules[__name__] = _implementation
