"""Compatibility alias for hardware.ecmc_sdo."""
import sys
from hardware import ecmc_sdo as _implementation
sys.modules[__name__] = _implementation
