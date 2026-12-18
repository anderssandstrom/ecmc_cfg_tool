"""Compatibility alias for sequencer.ecmc_sequence_editor."""
import sys
from sequencer import ecmc_sequence_editor as _implementation
sys.modules[__name__] = _implementation
