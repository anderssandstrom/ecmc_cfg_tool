"""Compatibility alias for core.ecmc_source_mode."""
import sys
from core import ecmc_source_mode as _implementation
sys.modules[__name__] = _implementation
