"""Compatibility alias for analysis.ecmc_waveform_widget."""
import sys
from analysis import ecmc_waveform_widget as _implementation
sys.modules[__name__] = _implementation
