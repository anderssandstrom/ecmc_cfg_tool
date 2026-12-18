"""Compatibility alias for core.ecmc_settings."""
import sys
from core import ecmc_settings as _implementation
sys.modules[__name__] = _implementation
