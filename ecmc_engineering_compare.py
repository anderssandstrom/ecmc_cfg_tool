"""Compatibility alias for apps.ecmc_engineering_compare."""
import sys
from apps import ecmc_engineering_compare as _implementation
sys.modules[__name__] = _implementation
