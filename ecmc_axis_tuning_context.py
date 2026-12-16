"""Compatibility alias for tuning.ecmc_axis_tuning_context."""
import sys
from tuning import ecmc_axis_tuning_context as _implementation
sys.modules[__name__] = _implementation
