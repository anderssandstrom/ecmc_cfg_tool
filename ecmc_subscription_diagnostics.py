"""Compatibility alias for core.ecmc_subscription_diagnostics."""
import sys
from core import ecmc_subscription_diagnostics as _implementation
sys.modules[__name__] = _implementation
