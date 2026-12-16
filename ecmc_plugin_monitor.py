"""Compatibility alias for apps.ecmc_plugin_monitor."""
import sys
from apps import ecmc_plugin_monitor as _implementation
sys.modules[__name__] = _implementation
