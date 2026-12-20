"""Offline outer position-loop analysis for unity feedback.

Only valid for captures with fixed controller gains, no feedforward,
no saturation and no additional reference path. Never writes to an IOC.
"""
import numpy as np


def outer_loop_response(frequency, reference_to_position, min_denominator=0.1):
    """Recover L=T/(1-T) from measured closed-loop T, rejecting ill-conditioned bins."""
    f = np.asarray(frequency, dtype=float)
    t = np.asarray(reference_to_position, dtype=complex)
    if f.ndim != 1 or f.shape != t.shape or not len(f):
        raise ValueError("Matching nonempty frequency and response vectors required")
    if (not np.isfinite(f).all() or not np.isfinite(t).all()
            or np.any(f <= 0) or np.any(np.diff(f) <= 0)
            or not np.isfinite(min_denominator) or not 0 < min_denominator < 1):
        raise ValueError("Invalid response or threshold")
    valid = np.abs(1-t) >= min_denominator
    loop = np.full(t.shape, complex(np.nan, np.nan))
    loop[valid] = t[valid] / (1-t[valid])
    return loop, valid


def position_response_metrics(frequency, response):
    """Measured magnitude, phase and peak; no extrapolated bandwidth."""
    f = np.asarray(frequency, dtype=float)
    h = np.asarray(response, dtype=complex)
    if (f.ndim != 1 or f.shape != h.shape or not len(f)
            or not np.isfinite(f).all() or not np.isfinite(h).all()
            or np.any(f <= 0) or np.any(np.diff(f) <= 0)
            or np.any(np.abs(h) == 0)):
        raise ValueError("Invalid frequency response")
    magnitude = 20*np.log10(np.abs(h))
    phase = np.rad2deg(np.unwrap(np.angle(h)))
    peak = int(np.argmax(magnitude))
    return dict(frequency=f, magnitude_db=magnitude, phase_deg=phase,
                peak_frequency=float(f[peak]), peak_db=float(magnitude[peak]))
