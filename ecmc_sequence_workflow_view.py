"""Compatibility alias for sequencer.ecmc_sequence_workflow_view."""
import sys
from sequencer import ecmc_sequence_workflow_view as _implementation
sys.modules[__name__] = _implementation
