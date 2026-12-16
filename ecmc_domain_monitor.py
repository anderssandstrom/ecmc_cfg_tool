"""Compatibility alias for hardware.ecmc_domain_monitor."""
import sys
from hardware import ecmc_domain_monitor as _implementation
sys.modules[__name__] = _implementation
