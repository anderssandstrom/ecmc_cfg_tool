"""Compatibility alias for apps.ecmc_tuning_qt."""
import sys
from apps import ecmc_tuning_qt as _implementation
sys.modules[__name__] = _implementation
