"""Offline identification, adapted from ecmc_autotune 1b5d967030990b654f6253c546abbcaf2f65d271."""
import numpy as np

def sine_fit_complex(tseg, vseg, f):
    """
    Fit v(t) ~ a*sin(2πft) + b*cos(2πft) + c
    Return complex phasor V = b - j*a (cosine reference), and R^2.
    """
    w = 2*np.pi*f
    s = np.sin(w*tseg)
    c = np.cos(w*tseg)
    X = np.column_stack([s, c, np.ones_like(tseg)])
    beta, *_ = np.linalg.lstsq(X, vseg, rcond=None)
    a, b, _ = beta
    V = b - 1j*a
    vhat = X @ beta
    ss_res = np.sum((vseg - vhat)**2)
    ss_tot = np.sum((vseg - np.mean(vseg))**2) + 1e-12
    R2 = 1.0 - ss_res/ss_tot
    return V, R2


def frequency_response(t, u, y, segments, r2_min=.95):
    """Fit explicitly selected measurement intervals; no inferred delay correction."""
    t,u,y = (np.asarray(v,dtype=float) for v in (t,u,y))
    if t.ndim != 1 or t.shape != u.shape or t.shape != y.shape or len(t)<4:
        raise ValueError("Matching one-dimensional signals required")
    if not all(np.isfinite(v).all() for v in (t,u,y)) or np.any(np.diff(t)<=0):
        raise ValueError("Finite signals and increasing timestamps required")
    if not 0<=r2_min<=1:
        raise ValueError("Invalid fit quality threshold")
    result=[]
    for start,end,f in segments:
        if not 0<=start<end<=len(t) or not np.isfinite(f) or f<=0:
            raise ValueError("Invalid measurement segment")
        tt=t[start:end]
        if len(tt)<4 or (tt[-1]-tt[0])*f<2.9 or np.max(np.diff(tt))*f>=.5:
            continue
        if np.ptp(u[start:end])<=1e-12 or np.ptp(y[start:end])<=1e-12:
            continue
        U,ru=sine_fit_complex(tt,u[start:end],f)
        Y,ry=sine_fit_complex(tt,y[start:end],f)
        if abs(U)>1e-12 and min(ru,ry)>=r2_min:
            result.append((f,Y/U,ru,ry))
    return result

def _interp_nan(x):
    """Fill NaNs/inf values by linear interpolation to keep filters stable."""
    x = np.asarray(x, float).copy()
    finite = np.isfinite(x)
    if finite.all():
        return x
    idx = np.flatnonzero(finite)
    if idx.size == 0:
        raise ValueError("Signal contains no finite samples")
    first, last = idx[0], idx[-1]
    x[:first] = x[first]
    x[last+1:] = x[last]
    missing = np.flatnonzero(~finite)
    x[missing] = np.interp(missing, idx, x[idx])
    return x


def _hann_smooth(x, fs, cutoff_hz):
    """Simple Hann FIR smoother driven by approximate cutoff."""
    if cutoff_hz is None or cutoff_hz <= 0.0:
        return x.copy()
    fs = float(max(fs, 1e-6))
    samples = fs / max(cutoff_hz, 1e-6)
    win = int(round(samples))
    win = max(win, 3)
    if win >= len(x):
        raise ValueError("Smoothing window exceeds capture")
    if win % 2 == 0:
        win += 1
    kernel = np.hanning(win)
    kernel /= kernel.sum() if kernel.sum() != 0 else 1.0
    return np.convolve(x, kernel, mode="same")


def fit_mechanical_model(t, torque, velocity, fs=None,
                         torque_scale=1.0, vel_scale=1.0,
                         smooth_hz=150.0, deriv_hz=120.0,
                         vel_deadband=0.0):
    """
    Fit tau = J * dw/dt + B * w + Tc * sign(w) to estimate inertia, damping and friction.
    Returns dict with J, B, Tc, residual statistics, etc.
    """
    t = np.asarray(t, float).ravel()
    torque = np.asarray(torque, float).ravel() * float(torque_scale)
    velocity = np.asarray(velocity, float).ravel() * float(vel_scale)

    if t.size != torque.size or t.size != velocity.size:
        raise ValueError("Time, torque, and velocity must be same length")
    if t.size < 10:
        raise ValueError("Signals are too short for mechanical fit")

    if not all(np.isfinite(x).all() for x in (t,torque,velocity)) or np.any(np.diff(t)<=0):
        raise ValueError("Finite signals and increasing time required")
    if not np.allclose(np.diff(t),np.median(np.diff(t)),rtol=.01,atol=0):
        raise ValueError("Uniform sampling required")
    # Infer sampling frequency if not provided
    if fs is None:
        dt = np.diff(t)
        dt = dt[np.isfinite(dt) & (dt > 0)]
        if dt.size == 0:
            raise ValueError("Unable to infer sampling period from time vector")
        fs_eff = 1.0 / np.median(dt)
    else:
        fs_eff = float(fs)

    if not np.isfinite(fs_eff) or fs_eff<=0 or not np.isclose(fs_eff,1/np.median(np.diff(t)),rtol=.01):
        raise ValueError("Invalid sample rate")
    v_filt = _hann_smooth(velocity, fs_eff, smooth_hz)
    acc = np.gradient(v_filt, t)
    acc = _hann_smooth(acc, fs_eff, deriv_hz)

    mask = np.isfinite(torque) & np.isfinite(v_filt) & np.isfinite(acc)
    edge = 2 + sum(int(round(fs_eff/f))/2 for f in (smooth_hz,deriv_hz) if f is not None and f>0)
    edge = int(np.ceil(edge))
    mask[:edge] = False
    mask[-edge:] = False
    if vel_deadband > 0.0:
        mask &= np.abs(v_filt) >= float(vel_deadband)
    if mask.sum() < 5:
        raise ValueError("Not enough valid samples for least squares fit")

    Phi = np.column_stack([acc[mask], v_filt[mask], np.sign(v_filt[mask])])
    theta = torque[mask]
    coeff, _, rank, _ = np.linalg.lstsq(Phi, theta, rcond=None)
    if rank != 3:
        raise ValueError("Mechanical parameters not identifiable")
    J, B, Tc = coeff
    if J<=0 or B<0 or Tc<0:
        raise ValueError("Nonphysical mechanical fit")
    fitted = Phi @ coeff
    resid = theta - fitted

    res_rms = float(np.sqrt(np.mean(resid**2)))
    torque_rms = float(np.sqrt(np.mean(theta**2)))
    var = float(np.var(theta)) if theta.size > 1 else 0.0
    r2 = 1.0 - (np.var(resid) / var) if var > 0 else np.nan

    return {
        "J": float(J),
        "B": float(B),
        "Tc": float(Tc),
        "residual_rms": res_rms,
        "torque_rms": torque_rms,
        "variance_explained": float(r2),
        "samples_used": int(mask.sum()),
    }



def velocity_pi_from_JB(J,B,f_bw=100.,zeta=1.):
    """Candidate continuous-time gains for J*s+B; never apply automatically."""
    if not all(np.isfinite(v) for v in (J,B,f_bw,zeta)) or J<=0 or B<0 or f_bw<=0 or zeta<=0:
        raise ValueError("Invalid model or design targets")
    w=2*np.pi*f_bw
    kp=2*zeta*w*J-B
    if kp<0:
        raise ValueError("Requested poles require negative proportional gain")
    return kp,J*w*w
