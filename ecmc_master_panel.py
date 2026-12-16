"""Compatibility alias for hardware.ecmc_master_panel."""
import sys
from hardware import ecmc_master_panel as _implementation
sys.modules[__name__] = _implementation
