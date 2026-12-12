"""Offline PVT profile builder for position-loop commissioning.

No IOC access. The caller must validate live axis state and configured
limits, reserve motion ownership, and use the normal PVT stop path.
"""
import math
import numpy as np


def build_position_profile(center, amplitude, frequency, cycles, sample_rate,
                           lower, upper, max_velocity, max_acceleration,
                           max_points=1000):
    """Return absolute position, velocity and time columns.

    Raised cosine: amplitude denotes peak-to-peak displacement / 2.
    Validate the actual cubic Hermite interpolant, not only its knots.
    """
    values = (center, amplitude, frequency, cycles, sample_rate, lower,
              upper, max_velocity, max_acceleration, max_points)
    if not all(math.isfinite(v) for v in values):
        raise ValueError("Nonfinite profile parameter")
    if (min(amplitude, frequency, sample_rate, max_velocity,
            max_acceleration) <= 0 or lower >= upper
            or cycles < 1 or int(cycles) != cycles
            or max_points < 2 or int(max_points) != max_points):
        raise ValueError("Invalid profile parameter")
    ratio = sample_rate / frequency
    if not math.isfinite(ratio) or ratio < 10:
        raise ValueError("Require at least ten RT samples per period")
    # Knots aligned to a fixed integer number of RT cycles per period.
    n = round(ratio)
    if n > 2000000 or cycles*n > 2000000:
        raise ValueError("Profile duration exceeds supported range")
    if abs(ratio-n) > 1e-8:
        raise ValueError("Frequency must correspond to an integer RT period")
    # Use a divisor of the RT period, with at least ten knots per period.
    stride = next((k for k in range(n//10, 0, -1) if n % k == 0), 1)
    count = int(cycles)*n//stride + 1
    if count > min(max_points, 2000000):
        raise ValueError("PVT point capacity exceeded")
    omega = 2*np.pi*frequency
    t = np.arange(count, dtype=float)*stride/sample_rate
    p = center + amplitude*(1-np.cos(omega*t))
    v = amplitude*omega*np.sin(omega*t)
    p[0] = p[-1] = center
    v[0] = v[-1] = 0.
    if not all(np.isfinite(x).all() for x in (t,p,v)):
        raise ValueError("Nonfinite profile")
    # Cubic in normalized segment coordinate s in [0,1].
    for i in range(count-1):
        dt = t[i+1]-t[i]
        if dt <= 0:
            raise ValueError("Invalid knot time")
        a = 2*(p[i]-p[i+1])+dt*(v[i]+v[i+1])
        b = 3*(p[i+1]-p[i])-dt*(2*v[i]+v[i+1])
        c = dt*v[i]
        d = p[i]
        if not all(math.isfinite(x) for x in (a,b,c,d)):
            raise ValueError("Nonfinite interpolant")
        roots = np.roots([3*a,2*b,c])
        candidates = [0.,1.] + [float(z.real) for z in roots
                               if abs(z.imag)<1e-12 and 0<z.real<1]
        for s in candidates:
            pos = ((a*s+b)*s+c)*s+d
            if not lower <= pos <= upper:
                raise ValueError("Interpolated position exceeds limits")
        candidates = [0.,1.]
        if a != 0 and 0 < -b/(3*a) < 1:
            candidates.append(-b/(3*a))
        if any(not abs(((3*a*s+2*b)*s+c)/dt) <= max_velocity
               for s in candidates):
            raise ValueError("Interpolated velocity exceeds limit")
        if any(not abs((6*a*s+2*b)/dt**2) <= max_acceleration
               for s in (0.,1.)):
            raise ValueError("Interpolated acceleration exceeds limit")
    return np.column_stack((p,v,t))
