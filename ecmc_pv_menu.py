"""Compatibility alias for widgets.ecmc_pv_menu."""
import sys
from widgets import ecmc_pv_menu as _implementation
sys.modules[__name__] = _implementation
