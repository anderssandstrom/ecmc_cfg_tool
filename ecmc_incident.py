"""Compatibility alias for core.ecmc_incident."""
import sys
from core import ecmc_incident as _implementation
sys.modules[__name__] = _implementation
