"""Compatibility alias for hardware.ecmc_ds402."""
import sys
from hardware import ecmc_ds402 as _implementation
sys.modules[__name__] = _implementation
