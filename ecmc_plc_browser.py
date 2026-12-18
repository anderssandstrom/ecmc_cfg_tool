"""Compatibility alias for apps.ecmc_plc_browser."""
import sys
from apps import ecmc_plc_browser as _implementation
sys.modules[__name__] = _implementation
