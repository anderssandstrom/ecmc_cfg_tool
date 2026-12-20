"""Sequential, individually validated single-sine measurements."""
import math
from .excitation_suggestion import waveform_bounds
import time
from threading import Event
from ecmc_fast_sampler import FastSampler
from .stream_capture import measurement_response, FitRejected
from .central import pv_prefix, select_axis, assert_axis


def sweep_plan(limits, start, end, count, amplitude, ramp_cycles, measure_cycles, gap, rate):
    # Quantize periods to whole IOC samples so both generator constraints
    # (integer sample count and integer cycle count) are satisfied.
    values=(start,end,amplitude,ramp_cycles,measure_cycles,gap,rate)
    if not all(math.isfinite(v) for v in values) or not 0<start<=end<=rate/10:
        raise ValueError("Invalid frequency range or IOC sample rate")
    if not 1<=count<=100 or amplitude<=0 or ramp_cycles<1 or measure_cycles<4 or gap<0:
        raise ValueError("Require 1–100 points, positive amplitude, >=1 ramp and >=4 measurement cycles")
    if any(not math.isfinite(limits[k]) or limits[k]<=0 for k in ("MaxVel","MaxAcc","MaxLag")) or not limits["MinPos"]<limits["MaxPos"]:
        raise ValueError("Invalid motion limits")
    if not math.isfinite(limits["RampTime"]) or limits["RampTime"]<0:
        raise ValueError("Invalid ramp time")
    plan=[]
    for i in range(count):
        requested=start*(end/start)**(i/max(1,count-1))
        period=max(10,round(rate/requested))
        frequency=rate/period
        ramp_samples=max(math.ceil(ramp_cycles*period),math.ceil(limits["RampTime"]*rate))
        ramp=ramp_samples/rate
        cycles=math.ceil(2*ramp_samples/period)+math.ceil(measure_cycles)+1+3
        duration=cycles*period/rate
        if (duration+2*ramp+10)*rate>200000:
            raise ValueError("Point exceeds RT history capacity")
        v,a=waveform_bounds(frequency,1,ramp,rate)
        amp=min(amplitude,.5*limits["MaxVel"]/v,.5*limits["MaxAcc"]/a)
        if plan and frequency==plan[-1]["Freq"]:
            continue
        plan.append(dict(limits,Freq=frequency,Amp=amp,Duration=duration,RampTime=ramp))
    return plan


def run_sweep(client,prefix,axis,base,plan,gap,stop,update,result,progress=lambda msg:None, diagnostic=lambda row:None):
    """Keep one sampler session; only accept contiguous per-point captures."""
    if not plan or stop.is_set(): return
    pv=lambda key:pv_prefix(prefix)+key
    plan=[dict(p, Mode=0, EndFreq=p["Freq"]) for p in plan]
    # Resolve access before starting the RT stream; never retry motion writes.
    pending = {pv(key) for key in (*plan[0], "Validate", "AbortReason.PROC", "Execute", "Stop")}
    until = time.monotonic() + 5.
    progress("Waiting for excitation PV write access")
    while pending:
        if stop.is_set():
            return
        pending = {name for name in pending if client.optional_write_access(name) is not True}
        if not pending:
            break
        if time.monotonic() >= until:
            raise RuntimeError("Not writable after connection wait: " + ", ".join(sorted(pending)))
        stop.wait(.1)
    sources=tuple(f"ax{axis}.{s}" for s in
                  ("traj.setpos","enc.actpos","traj.setvel","enc.actvel","cntrl.error")) + ("mcu.exc.state",)
    sampler=FastSampler(client,prefix)
    if not sampler.streaming_available():
        raise RuntimeError("Streaming sampler unavailable")
    window=max(p["Duration"]+2*p["RampTime"]+10 for p in plan)
    cancel=Event()
    index=0
    settings=None
    boundary=None
    losses=None
    ready_at=0.
    deadline=0.
    active=False
    stopping=False
    completed=False
    stage="Starting sampler"
    def report(state, **extra):
        nonlocal stage
        stage=state
        if index<len(plan):
            p=settings if settings is not None else plan[index]
            diagnostic(dict(index=index, frequency=p["Freq"], amplitude=p["Amp"],
                            status=state, **extra))
    def receive(snapshot,meta):
        nonlocal index,settings,boundary,losses,ready_at,deadline,active,stopping,completed
        now=time.monotonic()
        rows=snapshot[sources[-1]]
        if not rows: return
        if window*meta["rate"]>200000:
            raise ValueError("Experiment exceeds client history capacity")
        if stop.is_set():
            if settings is None:
                cancel.set()
                return
            if not stopping:
                client.put(pv("Stop"),axis,wait=True)
                stopping=True
        if settings is None:
            if now<ready_at: return
            if index>=len(plan):
                completed=True
                cancel.set()
                return
            p=plan[index]
            if abs(p["Duration"]*meta["rate"]-round(p["Duration"]*meta["rate"]))>1e-8 or p["Freq"]>meta["rate"]/10:
                raise ValueError("Sweep settings incompatible with actual IOC sample rate")
            report("Validating", rate=meta["rate"])
            progress(f"Point {index+1}/{len(plan)}: {p['Freq']:.5g} Hz — validating")
            state=float(client.get(pv("State"),as_string=False,use_monitor=False))
            if state not in ((0,4,6) if index==0 else (4,)):
                raise RuntimeError("Previous excitation not in expected terminal state")
            if float(client.get(base+"-ErrId",as_string=False,use_monitor=False))!=0:
                raise RuntimeError("Axis error before sweep point")
            pos=float(client.get(base+"-PosAct",as_string=False,use_monitor=False))
            room=min(pos-p["MinPos"],p["MaxPos"]-pos)-p["MaxLag"]
            if not math.isfinite(room) or room<=0:
                raise RuntimeError("Insufficient position room")
            p=dict(p,Amp=min(p["Amp"],.1*room))
            for key in (*p,"Validate","AbortReason.PROC","Execute","Stop"):
                if stop.is_set(): cancel.set(); return
                if client.optional_write_access(pv(key)) is not True:
                    raise RuntimeError("Not writable: "+pv(key))
            select_axis(client, prefix, axis)
            for key,value in p.items():
                if stop.is_set(): cancel.set(); return
                client.put(pv(key),value,wait=True)
            if stop.is_set(): cancel.set(); return
            client.put(pv("Validate"),axis,wait=True)
            client.put(pv("AbortReason.PROC"),1,wait=True)
            reason=float(client.get(pv("AbortReason"),as_string=False,use_monitor=False))
            if reason!=0:
                raise RuntimeError(f"Point {index+1} validation rejected: reason={reason:g}")
            if stop.is_set(): cancel.set(); return
            # Start on the next complete block, after the synchronous writes.
            settings=p
            report("Validated", rate=meta["rate"])
            boundary=None
            deadline=time.monotonic()+5
            return
        if boundary is None:
            if stop.is_set():
                settings=None
                cancel.set()
                return
            if rows[-1][1] not in (0,4,6):
                raise RuntimeError("Unexpected active axis before execute")
            boundary=rows[-1][0]
            losses=(meta["missing"],meta["dropped"])
            active=False
            deadline=time.monotonic()+settings["Duration"]+10
            assert_axis(client, prefix, axis)
            client.put(pv("Execute"),axis,wait=True)
            report("Acquiring", rate=meta["rate"], missing=0, dropped=0)
            progress(f"Point {index+1}/{len(plan)}: {settings['Freq']:.5g} Hz — acquiring")
            return
        if (meta["missing"],meta["dropped"])!=losses:
            report("Stream loss", rate=meta["rate"], missing=meta["missing"]-losses[0], dropped=meta["dropped"]-losses[1])
            raise RuntimeError(f"Point {index+1}: RT stream lost samples (missing {meta['missing']-losses[0]}, dropped {meta['dropped']-losses[1]})")
        capture={name:[row for row in snapshot[name] if row[0]>boundary] for name in sources}
        states=[row[1] for row in capture[sources[-1]]]
        if states:
            active=active or any(s in (1,2,3,5,7) for s in states)
            if active and states[-1] in (4,6):
                if stop.is_set():
                    settings=None
                    cancel.set()
                    return
                if states[-1]!=4:
                    reason=client.get(pv("AbortReason"),as_string=False,use_monitor=False)
                    err=client.get(base+"-ErrId",as_string=False,use_monitor=False)
                    raise RuntimeError(f"IOC aborted: reason={reason}, axis error={err}")
                # Discard previous terminal state and idle samples, including
                # a previous abort; retain the complete ramp/measurement/ramp.
                first=next(i for i,s in enumerate(states) if s in (1,2,3,5,7))
                capture={k:v[first:] for k,v in capture.items()}
                update(capture,meta)
                report("Analyzing")
                try:
                    measurement=measurement_response(capture,dict(meta,missing=0,dropped=0),axis,settings["Freq"],detailed=True, retain_low_quality=True, settling_cycles=3)
                except FitRejected as exc:
                    report("Rejected", rate=meta["rate"], missing=0, dropped=0, detail=str(exc))
                    progress(f"Point {index+1}/{len(plan)}: rejected fit; continuing: {exc}")
                else:
                    measurement["amplitude"]=settings["Amp"]
                    result(measurement)
                    report("Complete" if measurement["quality"]=="Good" else "Low quality", rate=meta["rate"], missing=0, dropped=0,
                           detail=f"R² actual={measurement['r2_actual']:.5f}; {measurement['quality']}")
                settings=None
                index+=1
                ready_at=now+gap
                if index==len(plan):
                    completed=True
                    cancel.set()
                    progress("Stepped sine complete")
                return
            update(capture,meta)
            if not active and now>deadline-settings["Duration"]-7:
                raise RuntimeError("Execute not acknowledged")
        if now>deadline:
            raise TimeoutError("Excitation completion not observed")
    try:
        sampler.stream(sources,divisor=1,publish_rate=20,cancel=cancel,
                       on_update=receive,history_seconds=window)
        if not completed and not stop.is_set():
            raise RuntimeError("Sweep ended before completion")
    except Exception as ex:
        failed_stage=stage
        report("Failed", detail=f"{failed_stage}: {ex}")
        f=plan[min(index,len(plan)-1)]["Freq"]
        raise RuntimeError(f"Point {index+1}/{len(plan)} ({f:.5g} Hz), {failed_stage}: {ex}") from ex
    finally:
        if stop.is_set() and not completed:
            report("Stopped")
        if settings is not None and boundary is not None:
            client.put(pv("Stop"),axis,wait=True)
