"""Compatibility alias for widgets.ecmc_compact_overviews."""
import sys
from widgets import ecmc_compact_overviews as _implementation
sys.modules[__name__] = _implementation
