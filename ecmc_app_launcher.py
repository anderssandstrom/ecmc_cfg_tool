"""Compatibility alias for core.ecmc_app_launcher."""
import sys
from core import ecmc_app_launcher as _implementation
sys.modules[__name__] = _implementation
