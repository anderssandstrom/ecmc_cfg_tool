"""Compatibility alias for hardware.ecmc_slave_order."""
import sys
from hardware import ecmc_slave_order as _implementation
sys.modules[__name__] = _implementation
