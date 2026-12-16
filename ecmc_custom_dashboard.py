"""Compatibility alias for apps.ecmc_custom_dashboard."""
import sys
from apps import ecmc_custom_dashboard as _implementation
sys.modules[__name__] = _implementation
