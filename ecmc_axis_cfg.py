"""Compatibility entry point for apps.ecmc_axis_cfg."""
import sys
from apps import ecmc_axis_cfg as _implementation
if __name__ == "__main__":
    _implementation.main()
else:
    sys.modules[__name__] = _implementation
