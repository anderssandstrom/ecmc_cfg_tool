"""Bounded, offline excitation generator adapted from ecmc_autotune 1b5d967030990b654f6253c546abbcaf2f65d271."""
import numpy as np

MAX_SAMPLES = 2_000_000

def broadband_ramp(duration, ramp_seconds):
    """Resolve UI auto ramp before preview, validation or IOC execution."""
    duration, ramp = float(duration), float(ramp_seconds)
    if not np.isfinite(duration) or duration <= 0 or not np.isfinite(ramp) or ramp < 0:
        raise ValueError("Invalid duration or ramp")
    ramp = duration / 4 if ramp == 0 else ramp
    if 2 * ramp >= duration:
        raise ValueError("Ramp leaves no hold interval")
    return ramp

def broadband_bounds(mode, amplitude, duration, frequency, end_frequency, ramp_seconds):
    """Conservative IOC derivative bounds before cycle rounding of the ramp."""
    ramp = broadband_ramp(duration, ramp_seconds)
    values = (amplitude, frequency, end_frequency)
    if not all(np.isfinite(v) for v in values) or amplitude <= 0 or mode not in (1, 2):
        raise ValueError("Invalid waveform parameters")
    if mode == 2 and (frequency <= 0 or end_frequency < frequency):
        raise ValueError("Invalid chirp frequency range")
    omega = 0 if mode == 1 else 2*np.pi*end_frequency
    slope = 0 if mode == 1 else 2*np.pi*(end_frequency-frequency)/duration
    velocity = amplitude*(omega+1.875/ramp)
    acceleration = amplitude*(omega**2+slope+3.75*omega/ramp+6/ramp**2)
    return float(velocity), float(acceleration)

def stepped_sine(fs, frequencies, amplitude, settle_cycles=5, measure_cycles=10, gap_s=1., taper_cycles=1.):
    fs,amplitude,gap_s,taper_cycles=map(float,(fs,amplitude,gap_s,taper_cycles))
    f=np.asarray(frequencies,dtype=float)
    if f.ndim!=1 or not 1<=len(f)<=1000 or not np.isfinite(f).all():
        raise ValueError("Invalid frequency list")
    if not all(np.isfinite(v) for v in (fs,amplitude,gap_s,taper_cycles,settle_cycles,measure_cycles)) or fs<=0 or amplitude<=0 or gap_s<0 or taper_cycles<0 or settle_cycles<0 or measure_cycles<3:
        raise ValueError("Invalid excitation parameters")
    if np.any(f<=0) or np.any(f>fs/10):
        raise ValueError("Require at least ten samples per cycle")
    lengths=[]
    for hz in f:
        counts=[settle_cycles*fs/hz,measure_cycles*fs/hz,taper_cycles*fs/hz,gap_s*fs]
        if not all(np.isfinite(c) and c<=MAX_SAMPLES for c in counts):
            raise ValueError("Excitation too long")
        lengths.append(tuple(round(c) for c in counts))
    total=sum(s+m+min(s,r)+g for s,m,r,g in lengths)
    if total>MAX_SAMPLES:
        raise ValueError("Excitation too long")
    u=np.zeros(total); segments=[]; cursor=0
    for hz,(settle,measure,ramp,gap) in zip(f,lengths):
        ramp=min(settle,ramp)
        n=settle+measure+ramp
        tone=amplitude*np.sin(2*np.pi*hz*np.arange(n)/fs)
        if ramp:
            fade=.5*(1-np.cos(np.pi*(np.arange(ramp)+1)/ramp))
            tone[:ramp]*=fade
            tone[-ramp:]*=fade[::-1]
        u[cursor:cursor+n]=tone
        segments.append((cursor+settle,cursor+settle+measure,float(hz)))
        cursor+=n+gap
    return np.arange(total)/fs,u,segments

def waveform(kind, fs, amplitude, duration, frequency=1., end_frequency=10., seed=1, ramp_seconds=None):
    """Offline preview, relative engineering units. No hardware side effects."""
    fs, amplitude, duration, frequency, end_frequency = map(float,
        (fs,amplitude,duration,frequency,end_frequency))
    if not all(np.isfinite(v) for v in (fs,amplitude,duration,frequency,end_frequency)) or fs<=0 or amplitude<=0 or duration<=0:
        raise ValueError("Invalid waveform parameters")
    count=fs*duration
    if not np.isfinite(count) or not 4<=count<=MAX_SAMPLES:
        raise ValueError("Waveform length outside supported range")
    t=np.arange(round(count))/fs
    if kind=="step":
        u=np.zeros(len(t))
        edge=len(t)//4
        u[edge:len(t)-edge]=amplitude
    elif kind=="smooth":
        u=np.full(len(t),amplitude)
    else:
        if not 0<frequency<=fs/10:
            raise ValueError("Require at least ten samples per cycle or bit")
        if kind=="sine":
            u=amplitude*np.sin(2*np.pi*frequency*t)
        elif kind=="chirp":
            if not frequency<=end_frequency<=fs/10:
                raise ValueError("Invalid chirp end frequency")
            u=amplitude*np.sin(2*np.pi*(frequency*t+
                (end_frequency-frequency)*t*t/(2*duration)))
        elif kind=="prbs":
            # Reproducible maximal-length 16-bit LFSR, period 65535 bits.
            state=int(seed)
            if not 1<=state<=65535:
                raise ValueError("PRBS seed must be 1..65535")
            indices=np.floor(t*frequency).astype(int)
            bits=np.empty(int(indices[-1])+1)
            for i in range(len(bits)):
                bits[i]=amplitude if state&1 else -amplitude
                state=(state>>1)^(0xB400 if state&1 else 0)
            u=bits[indices]
        else:
            raise ValueError("Unknown waveform")
    if kind in ("smooth", "chirp"):
        ramp = broadband_ramp(duration, 0 if ramp_seconds is None else ramp_seconds)
        if not np.isfinite(ramp) or ramp <= 0:
            raise ValueError("Positive ramp required")
        ramp = np.ceil(ramp*fs)/fs
        if ramp*fs < 2 or 2*ramp >= duration:
            raise ValueError("Ramp leaves no hold interval")
        x=np.clip(np.minimum(t,duration-t)/ramp,0,1)
        u *= x**3*(10+x*(-15+6*x))
    return t,u
