"""Conservative measurements before the return edge; no tuning or IOC writes."""
import numpy as np


def additional_step_metrics(t, command, actual, hold, edge, amplitude, rate, reference_step):
    metrics = dict(steady_state_error_egu=None, steady_state_error_percent=None,
                   response_delay_s=None, response_threshold_percent=None,
                   damping_ratio_estimate=None)
    reasons = {}
    minimum = max(10, int(np.ceil(.1*rate)))
    tail = hold[-max(minimum, int(np.ceil(len(hold)*.2))):]
    baseline = actual[:edge] if reference_step else actual[:1]
    noise = float(np.std(baseline)) if len(baseline)>1 else 0.
    baseline_value = float(np.mean(baseline))
    scale = abs(amplitude)
    stable = len(tail)>=minimum and noise<=.01*scale
    if stable:
        values=actual[tail]
        trend=float(np.polyfit(t[tail]-t[tail[0]], values-values[0], 1)[0])
        stable = (np.ptp(values)<=max(.01*scale,6*noise) and
                  abs(trend)*(t[tail[-1]]-t[tail[0]])<=.005*scale)
    if stable:
        error=float(np.mean(command[tail]-actual[tail]))
        metrics.update(steady_state_error_egu=error, steady_state_error_percent=100*error/scale)
    else:
        reasons['steady_state_error']='No sufficiently quiet, stable final hold window (at least 0.1 s).'
    if reference_step and len(baseline)>=minimum:
        threshold=max(.02*scale,5*noise)
        metrics['response_threshold_percent']=100*threshold/scale
        if threshold<=.1*scale:
            above=actual[edge:hold[-1]+1]-baseline_value>=threshold
            run=max(3,int(np.ceil(.005*rate)))
            # Require sustained departure: isolated noise spikes do not count.
            hits=np.flatnonzero(np.convolve(above.astype(int),np.ones(run,dtype=int),'valid')==run) if len(above)>=run else []
            if len(hits): metrics['response_delay_s']=max(0.,float(t[edge+int(hits[0])]-t[edge]))
        if metrics['response_delay_s'] is None:
            reasons['response_delay']='No sustained response above the 2% / five-noise-sigma threshold.'
    else:
        reasons['response_delay']='Requires a reference step and at least 0.1 s of baseline.'
    # Overshoot relative to measured final change, not the commanded target.
    # Only an indicative second-order estimate; never infer zeta=1 from no peak.
    if reference_step and stable and len(baseline)>=minimum:
        final=float(np.mean(actual[tail]))
        change=final-baseline_value
        peak_index=edge+int(np.argmax(actual[edge:hold[-1]+1]))
        peak=float(actual[peak_index])
        ratio=(peak-final)/change if change>.1*scale else 0.
        width=max(1,int(np.ceil(.002*rate)))
        resolved=(peak_index-width>=edge and peak_index+width<tail[0] and
                  np.all(actual[peak_index-width:peak_index+width+1]>final+max(.01*change,5*noise)))
        if (resolved and .01<ratio<.9 and peak-final>5*noise and
                edge<peak_index<tail[0] and final>baseline_value):
            log=float(np.log(ratio))
            metrics['damping_ratio_estimate']=float(-log/np.sqrt(np.pi**2+log**2))
    if metrics['damping_ratio_estimate'] is None:
        reasons['damping_ratio']='Requires a reference step, stable final level and resolved decaying overshoot; monotonic/noisy/unsettled responses do not identify damping.'
    return metrics,reasons
