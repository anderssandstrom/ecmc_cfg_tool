"""Compatibility alias for sequencer.ecmc_sequence_workflow."""
import sys
from sequencer import ecmc_sequence_workflow as _implementation
sys.modules[__name__] = _implementation
