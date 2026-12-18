"""Compatibility alias for widgets.ecmc_diagnostic_presets."""
import sys
from widgets import ecmc_diagnostic_presets as _implementation
sys.modules[__name__] = _implementation
