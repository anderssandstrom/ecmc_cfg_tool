"""Compatibility alias for core.ecmc_epics."""
import sys
from core import ecmc_epics as _implementation
sys.modules[__name__] = _implementation
