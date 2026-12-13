"""Sequential, individually validated single-sine measurements."""
import math
from .excitation_suggestion import waveform_bounds
from .live import run_sine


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
        cycles=math.ceil(2*ramp_samples/period)+math.ceil(measure_cycles)+1
        duration=cycles*period/rate
        if (duration+2*ramp+10)*rate>200000:
            raise ValueError("Point exceeds RT history capacity")
        v,a=waveform_bounds(frequency,1,ramp,rate)
        amp=min(amplitude,.5*limits["MaxVel"]/v,.5*limits["MaxAcc"]/a)
        if plan and frequency==plan[-1]["Freq"]:
            continue
        plan.append(dict(limits,Freq=frequency,Amp=amp,Duration=duration,RampTime=ramp))
    return plan


def run_sweep(client,prefix,axis,base,plan,gap,stop,update,result,progress=lambda msg:None):
    pv=lambda key:base+"-Excite-"+key
    for i,settings in enumerate(plan):
        if stop.is_set(): return
        progress(f"Point {i+1}/{len(plan)}: {settings['Freq']:.5g} Hz — validating")
        if float(client.get(pv("State"),as_string=False,use_monitor=False)) not in (0,4,6):
            raise RuntimeError("Previous excitation not in terminal state")
        if float(client.get(base+"-ErrId",as_string=False,use_monitor=False))!=0:
            raise RuntimeError("Axis error before sweep point")
        pos=float(client.get(base+"-PosAct",as_string=False,use_monitor=False))
        room=min(pos-settings["MinPos"],settings["MaxPos"]-pos)-settings["MaxLag"]
        if not math.isfinite(room) or room<=0:
            raise RuntimeError("Insufficient position room")
        settings=dict(settings,Amp=min(settings["Amp"],.1*room))
        for key in (*settings,"Validate","AbortReason.PROC"):
            if stop.is_set(): return
            if client.optional_write_access(pv(key)) is not True:
                raise RuntimeError("Not writable: "+pv(key))
        for key,value in settings.items():
            if stop.is_set(): return
            client.put(pv(key),value,wait=True)
        if stop.is_set(): return
        client.put(pv("Validate"),1,wait=True)
        client.put(pv("AbortReason.PROC"),1,wait=True)
        reason=float(client.get(pv("AbortReason"),as_string=False,use_monitor=False))
        if reason!=0:
            raise RuntimeError(f"Point {i+1} validation rejected: reason={reason:g}")
        if stop.is_set(): return
        measurement=run_sine(client,prefix,axis,base,settings,stop,update,
                             lambda msg:progress(f"{i+1}/{len(plan)} — {msg}"))
        if measurement is None or stop.is_set(): return
        result(measurement)
        if i+1<len(plan) and stop.wait(gap): return
    progress("Stepped sine complete")
