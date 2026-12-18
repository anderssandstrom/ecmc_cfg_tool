"""Compatibility alias for apps.ecmc_plc_metadata."""
import sys
from apps import ecmc_plc_metadata as _implementation
sys.modules[__name__] = _implementation
