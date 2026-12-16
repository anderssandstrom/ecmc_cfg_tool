"""Compatibility alias for sequencer.ecmc_sequence_fields."""
import sys
from sequencer import ecmc_sequence_fields as _implementation
sys.modules[__name__] = _implementation
