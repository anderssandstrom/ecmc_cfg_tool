"""Single sine commissioning using the existing synchronized streaming sampler."""
import math
import sys
import time
from threading import Event
from ecmc_fast_sampler import FastSampler
from .stream_capture import measurement_response
from .central import pv_prefix, select_axis, assert_axis, assert_reference_step
from .broadband import broadband_response
from .excitation import broadband_ramp, broadband_bounds

def run_waveform(client, prefix, axis, base, settings, stop, update, progress=lambda message: None):
    """Blocking worker entry; caller owns worker and explicit operator controls."""
    required = ("MinPos","MaxPos","MaxVel","MaxAcc","MaxLag","Amp","Freq","Duration","RampTime")
    v = {k: float(settings[k]) for k in required}
    if not all(math.isfinite(x) for x in v.values()) or v["MinPos"] >= v["MaxPos"] or any(v[k]<=0 for k in required[2:-1]) or v["RampTime"]<0:
        raise ValueError("Invalid excitation limits or waveform")
    mode = int(settings.get("Mode", 0))
    if mode not in (0, 1, 2, 3): raise ValueError("Invalid waveform mode")
    v.update(Mode=mode, EndFreq=float(settings.get("EndFreq", v["Freq"])))
    if mode in (1, 2):
        v["RampTime"] = broadband_ramp(v["Duration"], v["RampTime"])
    if mode == 2 and (not math.isfinite(v["EndFreq"]) or v["EndFreq"] < v["Freq"]):
        raise ValueError("Invalid chirp frequency range")
    if mode in (1, 2):
        velocity, acceleration = broadband_bounds(mode, v["Amp"], v["Duration"],
            v["Freq"], v["EndFreq"], v["RampTime"])
        for name, value, limit in (("velocity", velocity, "MaxVel"),
                                   ("acceleration", acceleration, "MaxAcc")):
            if value > v[limit]:
                raise ValueError(f"Required waveform {name} bound {value:.4g} exceeds {limit} {v[limit]:g}; reduce amplitude or chirp end frequency")
    if mode == 3:
        v["RampTime"] = 0
        if v["Amp"] > v["MaxLag"]:
            raise ValueError("Step amplitude exceeds the following-error allowance")
    required = (*required, "Mode", "EndFreq")
    omega=2*math.pi*v["Freq"]
    peak_velocity=v["Amp"]*omega
    peak_acceleration=peak_velocity*omega
    if mode == 0 and peak_velocity>v["MaxVel"]:
        raise ValueError(f"Required sine velocity {peak_velocity:.4g} exceeds MaxVel {v['MaxVel']:g}")
    if mode == 0 and peak_acceleration>v["MaxAcc"]:
        raise ValueError(f"Required sine acceleration {peak_acceleration:.4g} exceeds MaxAcc {v['MaxAcc']:g}")
    if 2*v["Amp"]>=v["MaxPos"]-v["MinPos"]:
        raise ValueError("Sine amplitude leaves no room within position bounds")
    if mode == 0 and v["Duration"]*v["Freq"]<3:
        raise ValueError("At least three measurement cycles required")
    pv=lambda suffix: pv_prefix(prefix)+suffix
    progress('Checking streaming sampler and excitation PVs…')
    sampler=FastSampler(client,prefix)
    if not sampler.streaming_available():
        raise RuntimeError("Streaming sampler unavailable")
    for k in (*required,"Execute","Stop"):
        if stop.is_set(): return None
        progress("Checking write access: "+pv(k))
        if client.optional_write_access(pv(k)) is not True:
            raise RuntimeError("Excitation PV not writable: "+pv(k))
    state=float(client.get(pv("State"),as_string=False,use_monitor=False))
    if state in (1,2,3,5,7):
        raise RuntimeError("Excitation already active")
    sources=tuple(f"ax{axis}.{s}" for s in ("traj.setpos","enc.actpos","traj.setvel","enc.actvel","cntrl.error")) + ("mcu.exc.state",)
    ramp=v["RampTime"] or 1/v["Freq"]
    window=v["Duration"]+2*ramp+10
    cancel=Event()
    started=False
    active=False
    stopped=False
    completed_at=None
    last=None
    deadline=None
    first_frame=True
    sample_boundary=None
    acknowledged=False
    def receive(snapshot,meta):
        nonlocal started,active,stopped,completed_at,last,deadline,first_frame,sample_boundary,acknowledged
        if first_frame:
            progress(f"RT streaming active at {meta['rate']:g} Hz")
            first_frame=False
        last=(snapshot,meta)
        update(snapshot,meta)
        if meta["missing"] or meta["dropped"]:
            raise RuntimeError("RT stream lost samples")
        if window*meta["rate"]>200000:
            raise ValueError("Experiment exceeds client history capacity")
        if stop.is_set():
            if not started:
                cancel.set()
                return
            if not stopped:
                client.put(pv("Stop"),axis,wait=True)
                stopped=True
        if not started:
            select_axis(client, prefix, axis)
            for k in required:
                if stop.is_set():
                    cancel.set()
                    return
                progress("Writing "+pv(k))
                client.put(pv(k),v[k],wait=True)
            if stop.is_set():
                cancel.set()
                return
            if mode == 3:
                assert_reference_step(client, prefix)
            sample_boundary=snapshot[sources[-1]][-1][0]
            started=True
            deadline=time.monotonic()+window
            progress("RT streaming active — requesting excitation")
            assert_axis(client, prefix, axis)
            client.put(pv("Execute"),axis,wait=True)
            progress("Execute written — waiting for excitation state")
            return
        states=[row[1] for row in snapshot[sources[-1]] if row[0]>sample_boundary]
        if not states: return
        if any(s in (1,2,3,5,7) for s in states): acknowledged=True
        if states[-1]==6 and acknowledged and not active:
            reason=client.get(pv("AbortReason"),as_string=False,use_monitor=False)
            raise RuntimeError(f"Excitation preparation aborted: reason={reason}")
        was_active=active
        active=active or any(s in (1,2,3,5) for s in states)
        if active and not was_active: progress("Excitation active — acquiring synchronized data")
        if states[-1]==7 and not was_active: progress("Waiting for IOC preparation…")
        if not acknowledged and time.monotonic()>deadline-window+3:
            reason=client.get(pv("AbortReason"),as_string=False,use_monitor=False)
            raise RuntimeError(f"Execute not accepted: state={states[-1]:g}, abort reason={reason}")
        if active and states[-1] in (4,6):
            if completed_at is None: completed_at=time.monotonic()
            elif time.monotonic()-completed_at>=.5: cancel.set()
        if time.monotonic()>deadline:
            raise TimeoutError("Excitation completion not observed")
    try:
        progress("Configuring RT streaming sources — waiting for first complete block")
        sampler.stream(sources,divisor=1,publish_rate=20,cancel=cancel,on_update=receive,history_seconds=window)
        if stop.is_set():
            return None
        if not active or completed_at is None or last is None:
            raise RuntimeError("Excitation completion not observed")
        snapshot, metadata = last
        capture = {name:[row for row in rows if row[0] > sample_boundary] for name,rows in snapshot.items()}
        last = capture, metadata
        result=(measurement_response(*last,axis,v["Freq"],detailed=True) if mode == 0
                else broadband_response(*last, axis, v))
        result["amplitude"]=v["Amp"]
        return result
    finally:
        if started and completed_at is None and not stopped:
            original = sys.exc_info()[1]
            try:
                client.put(pv("Stop"),axis,wait=True)
            except Exception as stop_error:
                message = f"Excitation Stop could not be confirmed: {stop_error}. Check IOC and axis state immediately."
                if original is not None:
                    raise RuntimeError(f"{original}; {message}") from original
                raise RuntimeError(message) from stop_error


def run_sine(client, prefix, axis, base, settings, *args, **kwargs):
    """Always select sine, even after an earlier broadband measurement."""
    return run_waveform(client, prefix, axis, base, dict(settings, Mode=0), *args, **kwargs)
