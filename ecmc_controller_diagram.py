"""Compatibility alias for tuning.ecmc_controller_diagram."""
import sys
from tuning import ecmc_controller_diagram as _implementation
sys.modules[__name__] = _implementation
