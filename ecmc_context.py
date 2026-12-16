"""Compatibility alias for core.ecmc_context."""
import sys
from core import ecmc_context as _implementation
sys.modules[__name__] = _implementation
