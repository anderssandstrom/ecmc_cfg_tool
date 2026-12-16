"""Compatibility alias for sequencer.ecmc_sequence_io."""
import sys
from sequencer import ecmc_sequence_io as _implementation
sys.modules[__name__] = _implementation
