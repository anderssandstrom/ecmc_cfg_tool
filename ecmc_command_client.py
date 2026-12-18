"""Compatibility alias for core.ecmc_command_client."""
import sys
from core import ecmc_command_client as _implementation
sys.modules[__name__] = _implementation
