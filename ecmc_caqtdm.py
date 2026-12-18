"""Compatibility alias for core.ecmc_caqtdm."""
import sys
from core import ecmc_caqtdm as _implementation
sys.modules[__name__] = _implementation
