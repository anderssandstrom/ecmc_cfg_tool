"""Compatibility entry point for apps.ecmc_ioc_navigator."""
import sys
from apps import ecmc_ioc_navigator as _implementation
if __name__ == "__main__":
    _implementation.main()
else:
    sys.modules[__name__] = _implementation
