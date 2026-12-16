"""Compatibility alias for core.ecmc_output_buffer."""
import sys
from core import ecmc_output_buffer as _implementation
sys.modules[__name__] = _implementation
