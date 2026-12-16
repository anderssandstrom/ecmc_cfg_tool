"""Compatibility entry point for core.ecmc_generated_catalog."""
import sys
from core import ecmc_generated_catalog as _implementation
sys.modules[__name__] = _implementation
