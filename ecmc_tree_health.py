"""Compatibility alias for core.ecmc_tree_health."""
import sys
from core import ecmc_tree_health as _implementation
sys.modules[__name__] = _implementation
