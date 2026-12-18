"""Compatibility alias for apps.ecmc_ioc_dashboard."""
import sys
from apps import ecmc_ioc_dashboard as _implementation
sys.modules[__name__] = _implementation
