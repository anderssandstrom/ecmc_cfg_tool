"""Compatibility alias for tuning.ecmc_excitation_preview."""
import sys
from tuning import ecmc_excitation_preview as _implementation
sys.modules[__name__] = _implementation
