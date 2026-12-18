"""Compatibility entry point for apps.ecmc_mtn_qt."""
import sys
from apps import ecmc_mtn_qt as _implementation
if __name__ == "__main__":
    raise SystemExit(_implementation.main())
else:
    sys.modules[__name__] = _implementation
