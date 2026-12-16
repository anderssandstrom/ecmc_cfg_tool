"""Compatibility alias for core.ecmc_event_history."""
import sys
from core import ecmc_event_history as _implementation
sys.modules[__name__] = _implementation
