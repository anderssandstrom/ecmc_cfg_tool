"""Conservative initial single-sine suggestions, without motion or IOC writes."""
import math


def suggest_sine(room, max_velocity, max_acceleration, frequency=1.0, ramp=0.0, duration=None):
    if not all(math.isfinite(v) and v > 0 for v in
               (room, max_velocity, max_acceleration, frequency)) or not math.isfinite(ramp) or ramp < 0:
        raise ValueError("Positive finite motion limits required")
    ramp = ramp or 1/frequency
    omega = 2*math.pi*frequency
    d = 1.875/ramp
    amplitude = min(0.1*room, 0.5*max_velocity/(omega+d),
                    0.5*max_acceleration/(omega**2+2*d*omega+6/ramp**2))
    if not math.isfinite(amplitude) or amplitude <= 0:
        raise ValueError("No usable excitation amplitude")
    duration = max(10.0, 2*ramp+4/frequency) if duration is None else duration
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Positive duration required")
    return dict(amplitude=amplitude, frequency=frequency,
                duration=math.ceil(max(duration,2*ramp+4/frequency)*frequency)/frequency)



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
