"""Compatibility alias for apps.ecmc_plc_demo."""
import sys
from apps import ecmc_plc_demo as _implementation
sys.modules[__name__] = _implementation
