"""Compatibility alias for core.ecmc_formatting."""
import sys
from core import ecmc_formatting as _implementation
sys.modules[__name__] = _implementation
