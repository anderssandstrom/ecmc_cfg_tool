"""Compatibility alias for sequencer.ecmc_sequence_model."""
import sys
from sequencer import ecmc_sequence_model as _implementation
sys.modules[__name__] = _implementation
