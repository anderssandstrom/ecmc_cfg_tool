"""Compatibility alias for analysis.ecmc_waveform_inspector."""
import sys
from analysis import ecmc_waveform_inspector as _implementation
sys.modules[__name__] = _implementation
