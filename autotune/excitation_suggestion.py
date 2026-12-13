"""Conservative initial single-sine suggestions, without motion or IOC writes."""
import math


def suggest_sine(room, max_velocity, max_acceleration):
    if not all(math.isfinite(v) and v > 0 for v in
               (room, max_velocity, max_acceleration)):
        raise ValueError("Positive finite motion limits required")
    # One-period quintic ramp, matching the IOC conservative bounds.
    # Start at 1 Hz with at most 10% of the remaining position window,
    # and use at most half of the configured derivative limits.
    omega = 2 * math.pi
    amplitude = min(0.1 * room, 0.5 * max_velocity / (omega + 1.875),
                    0.5 * max_acceleration / (omega**2 + 3.75*omega + 6))
    if not math.isfinite(amplitude) or amplitude <= 0:
        raise ValueError("No usable excitation amplitude")
    return dict(amplitude=amplitude, frequency=1.0, duration=10.0)


def clearance_summary(values, amplitude):
    """Format the last IOC preflight calculation, in engineering units."""
    v = values
    margin = v["StopMargin"]
    available = min(v["Origin"]-v["EffectiveLo"], v["EffectiveHi"]-v["Origin"])
    required = amplitude + margin
    headroom = available - required
    result = (f"Waveform: v ≤ {v['BoundVel']:.5g}, a ≤ {v['BoundAcc']:.5g} (EGU/s, EGU/s²)"
              f" | Stop: dec {v['StopDec']:.5g}, jerk {v['StopJerk']:.5g}")
    result += (f"\nOrigin {v['Origin']:.5g}; effective limits "
               f"[{v['EffectiveLo']:.5g}, {v['EffectiveHi']:.5g}] EGU")
    if margin < 0:
        return result + " | Invalid stopping model"
    return result + (f" | Margin {margin:.5g}; required ±{required:.5g}; "
                     f"available ±{available:.5g}; headroom {headroom:.5g} EGU")
