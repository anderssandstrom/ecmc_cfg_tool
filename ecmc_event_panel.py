"""Compatibility alias for apps.ecmc_event_panel."""
import sys
from apps import ecmc_event_panel as _implementation
sys.modules[__name__] = _implementation
