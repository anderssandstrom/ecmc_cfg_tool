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
