"""Compatibility alias for sequencer.ecmc_sequence_graph_view."""
import sys
from sequencer import ecmc_sequence_graph_view as _implementation
sys.modules[__name__] = _implementation
