"""Compatibility alias for apps.ecmc_snapshot_compare_panel."""
import sys
from apps import ecmc_snapshot_compare_panel as _implementation
sys.modules[__name__] = _implementation
