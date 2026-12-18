"""Compatibility alias for widgets.ecmc_plot_widgets."""
import sys
from widgets import ecmc_plot_widgets as _implementation
sys.modules[__name__] = _implementation
