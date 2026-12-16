"""Compatibility alias for hardware.ecmc_ds402_task."""
import sys
from hardware import ecmc_ds402_task as _implementation
sys.modules[__name__] = _implementation
