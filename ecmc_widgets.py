"""Compatibility alias for widgets.ecmc_widgets."""
import sys
from widgets import ecmc_widgets as _implementation
sys.modules[__name__] = _implementation
