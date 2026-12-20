"""Read-only analysis of complete, synchronized smooth-step and chirp captures."""
import numpy as np
from .step_metrics import additional_step_metrics


def broadband_response(snapshot, metadata, axis, settings):
    rate = float(metadata.get("rate", 0))
    if metadata.get("missing", 1) or metadata.get("dropped", 1) or not np.isfinite(rate) or rate <= 0:
        raise ValueError("Incomplete RT stream")
    names = ("mcu.exc.state", f"ax{axis}.traj.setpos", f"ax{axis}.enc.actpos")
    data = [np.asarray(snapshot[k], dtype=float) for k in names]
    if any(a.ndim != 2 or a.shape[1] != 2 or len(a) < 20 or not np.isfinite(a).all() for a in data):
        raise ValueError("Invalid broadband capture")
    t = data[0][:, 0]
    if any(a.shape != data[0].shape or not np.array_equal(t, a[:, 0]) for a in data[1:]):
        raise ValueError("Channels are not synchronized")
    if not np.allclose(np.diff(t), 1/rate, rtol=1e-5, atol=1e-9):
        raise ValueError("Missing or nonuniform samples")
    states = data[0][:, 1]
    active = np.flatnonzero(np.isin(states, (1, 2, 3)))
    if (not len(active) or np.any(np.isin(states, (5, 6))) or
            not np.all(np.diff(active) == 1) or states[active[0]] != 1 or
            not np.any(states[active[-1]+1:] == 4) or
            not all(np.any(states[active] == phase) for phase in (1, 2, 3))):
        raise ValueError("Excitation did not complete normally")
    start, end = active[0], active[-1]+1
    tt = t[start:end]-t[start]
    u, y = data[1][start:end, 1], data[2][start:end, 1]
    phase = states[start:end]
    stride = max(1, int(np.ceil(len(tt)/4000)))
    result = dict(mode="step" if int(settings["Mode"]) in (1,3) else "chirp",
                  sample_rate=rate, samples=len(tt), settings=dict(settings),
                  raw_capture={k: np.asarray(v, dtype=float).tolist() for k, v in snapshot.items()},
                  trace=dict(t=tt[::stride].tolist(), actual=y[::stride].tolist(),
                             fitted=u[::stride].tolist(), residual=(y-u)[::stride].tolist()),
                  error_rms=float(np.sqrt(np.mean((y-u)**2))))
    if result["mode"] == "step":
        hold = np.flatnonzero(phase == 2)
        is_step = int(settings["Mode"]) == 3
        edge = int(hold[0]) if is_step else 0
        baseline = float(np.mean(y[:edge])) if edge else y[0]
        amplitude = float(settings["Amp"])
        if not np.isfinite(amplitude) or amplitude<=0: raise ValueError("Invalid step amplitude")
        z = (y-baseline)/amplitude
        rising = np.arange(edge,hold[-1]+1)
        def crossing(level):
            ix = rising[z[rising] >= level]
            if not len(ix): return None
            i = int(ix[0])
            if i == 0: return float(tt[0])
            return float(tt[i-1]+(level-z[i-1])/(z[i]-z[i-1])*(tt[i]-tt[i-1]))
        t10, t90 = crossing(.1), crossing(.9)
        outside = hold[np.abs(z[hold]-1) > .02]
        settled = int(outside[-1]+1) if len(outside) else int(hold[0])
        settling = (float(tt[settled]-tt[edge]) if settled <= hold[-1] and
                    (hold[-1]-settled)/rate >= max(.1, 10/rate) else None)
        metrics = dict(rise_time_s=None if t10 is None or t90 is None else t90-t10,
                       overshoot_percent=float(max(0, np.max(z[rising])-1)*100),
                       settling_time_s=settling, settling_band_percent=2,
                       hold_duration_s=len(hold)/rate)
        extra,reasons=additional_step_metrics(tt,u,y,hold,edge,amplitude,rate,is_step)
        metrics.update(extra)
        result['metric_unresolved_reasons']=reasons
        title="Reference step" if is_step else "Smooth move"
        result.update(metrics=metrics, quality="Measured "+title.lower()+" response",
                      summary=title+" complete: "+", ".join(
                          f"{label} {metrics[key]:.4g} {unit}" if metrics[key] is not None else f"{label} unresolved"
                          for key, label, unit in (("rise_time_s", "rise", "s"),
                              ("overshoot_percent", "overshoot", "%"), ("settling_time_s", "settling", "s"),
                              ("steady_state_error_egu", "steady-state error (command − actual)", "EGU"),
                              ("response_delay_s", "response onset", "s"),
                              ("damping_ratio_estimate", "estimated damping ζ", ""))))
        result["metric_note"] = ("Rise time is 10–90%; settling is measured from the reference edge and assessed only before return. Velocity feed-forward is suppressed." if is_step else
            "Timings include the commanded smooth ramp; settling is assessed only before return to origin.")
        result["metric_note"] += " Steady-state error uses a stable final hold window; positive means undershoot. Response onset uses a sustained 2% / five-noise-sigma crossing, not pure transport delay. Damping assumes a dominant underdamped second-order response; it is indicative, not a PID recommendation."
        if is_step: result["metrics"]["step_time_s"]=float(tt[edge])
        return result
    # Welch H1 estimate. Coherence is a consistency diagnostic for this
    # nonstationary sweep, not a substitute for repeated independent runs.
    nfft = 2**int(np.floor(np.log2(len(tt)/4)))
    if nfft < 32: raise ValueError("Chirp capture too short for spectral estimation")
    window = np.hanning(nfft)
    sx = np.zeros(nfft//2+1); sy = sx.copy(); cross = sx.astype(complex)
    segments = 0
    for i in range(0, len(tt)-nfft+1, nfft//2):
        x = u[i:i+nfft]; yy = y[i:i+nfft]
        X = np.fft.rfft((x-x.mean())*window)
        Y = np.fft.rfft((yy-yy.mean())*window)
        sx += np.abs(X)**2; sy += np.abs(Y)**2; cross += Y*np.conj(X)
        segments += 1
    f = np.fft.rfftfreq(nfft, 1/rate)
    mask = (f >= settings["Freq"]) & (f <= settings["EndFreq"]) & (sx > max(float(sx.max())*1e-4, 1e-20)) & (sy > 1e-20)
    bins = np.flatnonzero(mask)
    if len(bins) < 3: raise ValueError("Insufficient excited frequency bins; use a longer chirp")
    bins = bins[np.unique(np.linspace(0, len(bins)-1, min(150, len(bins))).astype(int))]
    response = []
    for i in bins:
        h = cross[i]/sx[i]
        if abs(h) <= 1e-12: continue
        coherence = float(np.clip(abs(cross[i])**2/(sx[i]*sy[i]), 0, 1))
        response.append(dict(frequency=float(f[i]), gain=float(abs(h)),
                             gain_db=float(20*np.log10(abs(h))), phase_deg=float(np.angle(h, deg=True)),
                             coherence=coherence, input_power_relative=float(sx[i]/sx.max()),
                             quality="Exploratory"))
    result.update(response=response, resolution_hz=rate/nfft, segments=segments,
                  quality="Exploratory", summary=f"Chirp complete: {len(response)} frequency bins, resolution {rate/nfft:.3g} Hz; verify features with stepped sine.",
                  metric_note="Welch H1 with overlapping windows; nonstationary chirp coherence can be optimistic. No automatic tuning or notch preparation.")
    return result
