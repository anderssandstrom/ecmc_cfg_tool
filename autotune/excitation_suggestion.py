"""Conservative initial single-sine suggestions, without motion or IOC writes."""
import math


def waveform_bounds(frequency, amplitude, ramp=0.0, sample_rate=None):
    """Continuous interval bounds matching ECMC; unrounded ramp is conservative."""
    if not all(math.isfinite(v) and v > 0 for v in (frequency, amplitude)) or not math.isfinite(ramp) or ramp < 0:
        raise ValueError("Invalid waveform")
    ramp = ramp or 1/frequency
    if sample_rate is not None:
        if not math.isfinite(sample_rate) or sample_rate <= 0:
            raise ValueError("Invalid sample rate")
        ramp = math.ceil(sample_rate*ramp)/sample_rate
    omega = 2*math.pi*frequency
    vb, ab = omega, omega**2
    for i in range(16):
        lo, hi = i/16, (i+1)/16
        x = max(lo,min(.5,hi))
        q = x*(1-x)
        w = hi**3*(10+hi*(-15+6*hi))
        d = 30*q*q/ramp
        dd = 60*q*max(abs(1-2*lo),abs(1-2*hi))/ramp**2
        sa = max(w*omega**2,dd) if hi<=.5 else w*omega**2+dd
        vb = max(vb,math.hypot(w*omega,d))
        ab = max(ab,math.hypot(sa,2*d*omega))
    return amplitude*vb, amplitude*ab


def suggest_sine(room, max_velocity, max_acceleration, frequency=1.0, ramp=0.0, duration=None):
    if not all(math.isfinite(v) and v > 0 for v in
               (room, max_velocity, max_acceleration, frequency)) or not math.isfinite(ramp) or ramp < 0:
        raise ValueError("Positive finite motion limits required")
    ramp = ramp or 1/frequency
    vb, ab = waveform_bounds(frequency,1.0,ramp)
    amplitude = min(0.1*room, 0.5*max_velocity/vb, 0.5*max_acceleration/ab)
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
