"""Compatibility alias for core.ecmc_demo."""
import sys
from core import ecmc_demo as _implementation
sys.modules[__name__] = _implementation
