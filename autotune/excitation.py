"""Bounded, offline excitation generator adapted from ecmc_autotune 1b5d967030990b654f6253c546abbcaf2f65d271."""
import numpy as np

MAX_SAMPLES = 2_000_000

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
