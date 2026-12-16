"""Compatibility alias for widgets.ecmc_diagnostic_graphics."""
import sys
from widgets import ecmc_diagnostic_graphics as _implementation
sys.modules[__name__] = _implementation
