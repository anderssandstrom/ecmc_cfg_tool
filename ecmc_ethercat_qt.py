"""Compatibility entry point for apps.ecmc_ethercat_qt."""
import sys
from apps import ecmc_ethercat_qt as _implementation
sys.modules[__name__] = _implementation
