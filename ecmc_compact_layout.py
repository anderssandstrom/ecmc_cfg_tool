"""Compatibility alias for widgets.ecmc_compact_layout."""
import sys
from widgets import ecmc_compact_layout as _implementation
sys.modules[__name__] = _implementation
