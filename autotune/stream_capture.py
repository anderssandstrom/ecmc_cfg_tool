"""Analyze locally buffered synchronized RT streaming data, never CA traces."""
import numpy as np
from .identification import frequency_response, sine_fit_complex


class FitRejected(ValueError):
    """Valid capture that does not meet sine identification criteria."""
    pass

def measurement_response(snapshot, metadata, axis, frequency, *, detailed=False, retain_low_quality=False, settling_cycles=0):
    """Return the single-sine response from a completed, contiguous capture."""
    if metadata.get("missing", 1) or metadata.get("dropped", 1):
        raise ValueError("Incomplete RT stream")
    rate = float(metadata.get("rate", 0))
    if not np.isfinite(rate) or not np.isfinite(frequency) or not 0 < frequency < rate / 2:
        raise ValueError("Invalid sample rate or frequency")
    names = [f"ax{axis}.exc.state", f"ax{axis}.traj.setpos"]
    names.append(f"ax{axis}.enc.actpos")
    arrays = [np.asarray(snapshot[name], dtype=float) for name in names]
    if any(a.ndim != 2 or a.shape[1] != 2 or len(a) < 4 or
           not np.isfinite(a).all() for a in arrays):
        raise ValueError("Invalid RT capture")
    t = arrays[0][:, 0]
    if any(a.shape != arrays[0].shape or not np.array_equal(t, a[:, 0])
           for a in arrays[1:]):
        raise ValueError("Channels are not synchronized")
    if not np.allclose(np.diff(t), 1 / rate, rtol=1e-5, atol=1e-9):
        raise ValueError("Missing or nonuniform samples")
    state = arrays[0][:, 1]
    phase = np.flatnonzero(state == 2)
    if not len(phase) or phase[0] == 0 or phase[-1] == len(t)-1:
        raise ValueError("Measurement phase not fully captured")
    if not np.all(np.diff(phase) == 1) or not np.any(state[:phase[0]] == 1):
        raise ValueError("Incomplete excitation phases")
    after = state[phase[-1]+1:]
    if not np.any(after == 4) or np.any(np.isin(state, [5, 6])):
        raise ValueError("Excitation did not complete normally")
    if not np.isfinite(settling_cycles) or settling_cycles < 0:
        raise ValueError("Invalid settling cycles")
    phase = phase[int(np.ceil(settling_cycles*rate/frequency)):]
    if len(phase)<4:
        raise FitRejected("Insufficient samples after settling")
    result = frequency_response(t, arrays[1][:, 1], arrays[2][:, 1],
                                [(phase[0], phase[-1]+1, frequency)],
                                r2_min=0 if retain_low_quality and detailed else .95)
    if not result:
        tt = t[phase]
        u, y = arrays[1][phase, 1], arrays[2][phase, 1]
        cycles = (tt[-1]-tt[0])*frequency
        U, ru = sine_fit_complex(tt-tt[0], u, frequency)
        Y, ry = sine_fit_complex(tt-tt[0], y, frequency)
        reason = ("insufficient cycles" if cycles < 2.9 else
                  "constant signal" if min(np.ptp(u), np.ptp(y)) <= 1e-12 else
                  "zero setpoint phasor" if abs(U) <= 1e-12 else
                  "low fit quality")
        if (retain_low_quality and detailed and cycles >= 2.9 and
                min(np.ptp(u), np.ptp(y)) > 1e-12 and abs(U)>1e-12 and abs(Y)>1e-12):
            result = [(frequency, Y/U, ru, ry)]
        else:
            raise FitRejected(f"{reason}: cycles={cycles:.3f} (min 2.9), "
                          f"R² set={ru:.5f}, actual={ry:.5f} (min 0.95), "
                          f"samples={len(phase)}, rate={rate:g} Hz")
    if not detailed:
        return result[0]
    f, h, ru, ry = result[0]
    if abs(h)<=1e-12:
        raise FitRejected("Zero actual position phasor")
    tt = t[phase]-t[phase[0]]
    actual = arrays[2][phase, 1]
    X = np.column_stack((np.sin(2*np.pi*f*tt), np.cos(2*np.pi*f*tt), np.ones_like(tt)))
    fitted = X @ np.linalg.lstsq(X, actual, rcond=None)[0]
    residual = actual-fitted
    spectrum = np.abs(np.fft.rfft(residual*np.hanning(len(residual))))
    freqs = np.fft.rfftfreq(len(residual), 1/rate)
    peak = int(np.argmax(spectrum[1:]))+1
    error = arrays[1][phase, 1] - arrays[2][phase, 1]
    return dict(frequency=float(f), gain=float(abs(h)),
                gain_db=float(20*np.log10(abs(h))), phase_deg=float(np.angle(h, deg=True)),
                r2_set=float(ru), r2_actual=float(ry),
                error_rms=float(np.sqrt(np.mean(error**2))),
                error_peak=float(np.max(np.abs(error))),
                samples=int(len(phase)), sample_rate=rate,
                cycles=float(len(phase)*f/rate),
                quality="Good" if min(ru,ry)>=.95 else "Investigate" if min(ru,ry)>=.8 else "Poor",
                residual_rms=float(np.sqrt(np.mean(residual**2))),
                residual_peak_hz=float(freqs[peak]) if spectrum[peak]>1e-12 else None,
                settling_cycles=float(settling_cycles))
