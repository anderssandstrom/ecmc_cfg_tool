"""Compatibility alias for sequencer.ecmc_sequence_help."""
import sys
from sequencer import ecmc_sequence_help as _implementation
sys.modules[__name__] = _implementation
