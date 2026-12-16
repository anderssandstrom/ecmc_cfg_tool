"""Compatibility entry point for hardware.ecmc_sdo_askpass."""
import sys
from hardware import ecmc_sdo_askpass as _implementation
if __name__ == "__main__":
    raise SystemExit(_implementation.main())
else:
    sys.modules[__name__] = _implementation
