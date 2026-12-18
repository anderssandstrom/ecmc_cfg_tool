"""Compatibility alias for sequencer.ecmc_sequence_layout."""
import sys
from sequencer import ecmc_sequence_layout as _implementation
sys.modules[__name__] = _implementation
