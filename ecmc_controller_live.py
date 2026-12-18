"""Compatibility alias for tuning.ecmc_controller_live."""
import sys
from tuning import ecmc_controller_live as _implementation
sys.modules[__name__] = _implementation
