"""Compatibility alias for hardware.ecmc_ds402_widget."""
import sys
from hardware import ecmc_ds402_widget as _implementation
sys.modules[__name__] = _implementation
