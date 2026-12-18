"""Compatibility alias for hardware.ecmc_native_diagnostic_spec."""
import sys
from hardware import ecmc_native_diagnostic_spec as _implementation
sys.modules[__name__] = _implementation
