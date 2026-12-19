"""Conservative notch candidate extraction from measured sweep points."""
import math


def notch_candidate(rows, min_quality=.9):
    """Estimate a resolved closed-loop peak, not an optimal controller notch."""
    points = []
    try:
        for row in rows:
            point = (float(row["frequency"]), float(row["gain"]),
                     float(row.get("r2_set", 0)), float(row.get("r2_actual", 0)))
            if not all(math.isfinite(v) for v in point) or min(point[:2]) <= 0:
                return None
            points.append(point)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    points.sort()
    if len(points) < 5 or any(a[0] == b[0] for a, b in zip(points, points[1:])):
        return None
    peak = max(range(len(points)), key=lambda i: points[i][1])
    if peak in (0, len(points)-1):
        return None
    frequency, gain, *_ = points[peak]
    if min(points[peak][2:]) < min_quality:
        return None
    if sum(p[1] == gain for p in points) != 1:
        return None
    half_power = gain / math.sqrt(2)

    def crossing(indices):
        for a, b in indices:
            f1, g1, *q1 = points[a]
            f2, g2, *q2 = points[b]
            if min(q1 + q2) < min_quality:
                return None
            if (g1-half_power) * (g2-half_power) <= 0 and g1 != g2:
                return f1 + (half_power-g1) * (f2-f1) / (g2-g1)
        return None

    low = crossing((i, i+1) for i in range(peak-1, -1, -1))
    high = crossing((i, i+1) for i in range(peak, len(points)-1))
    if low is None or high is None or not low < frequency < high:
        return None
    q = frequency / (high-low)
    if not math.isfinite(q) or not .25 <= q <= 100:
        return None
    return {"frequency": frequency, "q": q, "gain": gain}


def response_features(rows):
    """Quality-weighted local smoothing of log gain; diagnostic, never a notch authorization."""
    import numpy as np
    points = []
    for r in rows:
        try:
            f,g,q = float(r["frequency"]),float(r["gain"]),min(float(r["r2_set"]),float(r["r2_actual"]))
            if f>0 and g>0 and all(math.isfinite(v) for v in (f,g,q)):
                points.append((f,20*math.log10(g),max(.02,min(1.,q))**2))
        except (KeyError, ValueError, TypeError, OverflowError):
            continue
    points.sort()
    if len(points)<7 or any(a[0]==b[0] for a,b in zip(points,points[1:])):
        return None
    f,y,w=np.array(points).T
    x=np.log(f)
    smooth=[]
    for i in range(len(x)):
        idx=np.argsort(abs(x-x[i]))[:5]
        z=x[idx]-x[i]
        design=np.column_stack((np.ones(len(idx)),z,z*z))
        weight=np.sqrt(w[idx])
        coef=np.linalg.lstsq(design*weight[:,None],y[idx]*weight,rcond=None)[0]
        smooth.append(float(coef[0]))
    def extremum(sign):
        candidates=[i for i in range(2,len(f)-2) if sign*smooth[i]>sign*smooth[i-1] and sign*smooth[i]>=sign*smooth[i+1]]
        if not candidates: return None
        i=max(candidates,key=lambda j:sign*smooth[j])
        if min(sign*(smooth[i]-smooth[0]),sign*(smooth[i]-smooth[-1]))<1:
            return None
        return i
    peak,dip=extremum(1),extremum(-1)
    result=dict(curve=list(zip(f.tolist(),smooth)),peak=None,dip=None)
    if dip is not None: result["dip"]=float(f[dip])
    if peak is not None:
        target=smooth[peak]-10*math.log10(2)
        def crossing(indices):
            for i,j in indices:
                if smooth[i]<=target<smooth[j] or smooth[j]<=target<smooth[i]:
                    return float(math.exp(x[i]+(target-smooth[i])*(x[j]-x[i])/(smooth[j]-smooth[i])))
            return None
        low=crossing((i,i+1) for i in range(peak-1,-1,-1))
        high=crossing((i,i+1) for i in range(peak,len(f)-1))
        result["peak"]=float(f[peak])
        result["bandwidth"]=high-low if low is not None and high is not None else None
        result["q"]=float(f[peak]) / result["bandwidth"] if result["bandwidth"] else None
        result["quality"]=float(min(w[max(0,peak-2):peak+3])**.5)
    return result
