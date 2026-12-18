"""Compatibility entry point for apps.ecmc_fast_capture_qt."""
import sys
from apps import ecmc_fast_capture_qt as _implementation
sys.modules[__name__] = _implementation
