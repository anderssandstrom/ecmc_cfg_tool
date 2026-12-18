"""Compatibility alias for core.ecmc_ioc_tree."""
import sys
from core import ecmc_ioc_tree as _implementation
sys.modules[__name__] = _implementation
