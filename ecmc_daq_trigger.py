"""Compatibility alias for analysis.ecmc_daq_trigger."""
import sys
from analysis import ecmc_daq_trigger as _implementation
sys.modules[__name__] = _implementation
