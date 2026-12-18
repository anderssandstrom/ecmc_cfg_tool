"""Compatibility alias for analysis.ecmc_storage_waveform."""
import sys
from analysis import ecmc_storage_waveform as _implementation
sys.modules[__name__] = _implementation
