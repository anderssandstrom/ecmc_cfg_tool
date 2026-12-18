"""Compatibility alias for apps.ecmc_native_diagnostic_panel."""
import sys
from apps import ecmc_native_diagnostic_panel as _implementation
sys.modules[__name__] = _implementation
