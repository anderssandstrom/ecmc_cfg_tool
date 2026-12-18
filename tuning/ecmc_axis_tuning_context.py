"""Axis-bound tuning callbacks without a Controller window."""
import math
import re
from ecmc_command_client import CommandClient
from ecmc_stream_qt import query_value_indicates_error


class AxisTuningContext:
    def __init__(self, client, prefix, axis_id, base, writable=lambda: True):
        self.client = client
        self.axis_id = str(axis_id)
        if not re.fullmatch(r"[0-9]+", self.axis_id) or not prefix or not base:
            raise ValueError("Valid IOC, axis ID and native PV base required")
        self.base = base
        self.commands = CommandClient.for_ioc(client, prefix)
        self.writable = writable

    def read(self, name):
        result = self.commands.query(f"{name}({self.axis_id})")
        if query_value_indicates_error(result):
            raise RuntimeError(f"{name}: {result}")
        value = float(result)
        if not math.isfinite(value):
            raise RuntimeError(f"{name}: nonfinite readback")
        return value

    def read_config(self):
        return {key: self.read(name) for key, name in (
            ("lo", "GetAxisSoftLimitPosBwd"), ("hi", "GetAxisSoftLimitPosFwd"),
            ("lo_enabled", "GetAxisEnableSoftLimitBwd"), ("hi_enabled", "GetAxisEnableSoftLimitFwd"),
            ("vmax", "GetAxisMonMaxVel"), ("vmax_enabled", "GetAxisMonEnableMaxVel"))}

    def read_auto_enable(self):
        return self.read("GetAxisAutoEnableTimeout") if self.read("GetAxisEnableAutoEnable") == 1 else 0.

    def read_lag(self):
        return self.read("GetAxisMonPosLagTol")

    def read_jerk(self):
        return self.read("GetAxisJerk")

    def write_jerk(self, value):
        if not self.writable():
            raise RuntimeError("Write protection enabled")
        self.commands.send(f"Cfg.SetAxisJerk({self.axis_id},{value:.17g})")
        actual = self.read_jerk()
        if abs(actual-value)>max(1e-12, abs(value)*1e-8):
            raise RuntimeError("Jerk readback mismatch")

    def kwargs(self):
        return dict(read_config=self.read_config, read_lag=self.read_lag,
                    read_auto_enable=self.read_auto_enable,
                    read_jerk=self.read_jerk, write_jerk=self.write_jerk,
                    writes_allowed=self.writable)
