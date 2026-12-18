"""Compatibility alias for core.ecmc_asyn_group."""
import sys
from core import ecmc_asyn_group as _implementation
sys.modules[__name__] = _implementation
