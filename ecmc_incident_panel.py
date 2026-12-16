"""Compatibility alias for apps.ecmc_incident_panel."""
import sys
from apps import ecmc_incident_panel as _implementation
sys.modules[__name__] = _implementation
