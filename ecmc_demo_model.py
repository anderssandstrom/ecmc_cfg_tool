"""Compatibility alias for core.ecmc_demo_model."""
import sys
from core import ecmc_demo_model as _implementation
sys.modules[__name__] = _implementation
