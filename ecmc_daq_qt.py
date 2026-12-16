"""Compatibility entry point for apps.ecmc_daq_qt."""
import sys
from apps import ecmc_daq_qt as _implementation
if __name__ == "__main__":
    _implementation.main()
else:
    sys.modules[__name__] = _implementation
