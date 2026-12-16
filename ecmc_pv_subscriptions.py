"""Compatibility alias for core.ecmc_pv_subscriptions."""
import sys
from core import ecmc_pv_subscriptions as _implementation
sys.modules[__name__] = _implementation
