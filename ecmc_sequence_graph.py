"""Compatibility alias for sequencer.ecmc_sequence_graph."""
import sys
from sequencer import ecmc_sequence_graph as _implementation
sys.modules[__name__] = _implementation
