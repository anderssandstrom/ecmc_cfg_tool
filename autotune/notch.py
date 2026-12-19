"""Conservative notch candidate extraction from measured sweep points."""
import math


def notch_candidate(rows):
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
    if min(points[peak][2:]) < .9:
        return None
    if sum(p[1] == gain for p in points) != 1:
        return None
    half_power = gain / math.sqrt(2)

    def crossing(indices):
        for a, b in indices:
            f1, g1, *q1 = points[a]
            f2, g2, *q2 = points[b]
            if min(q1 + q2) < .9:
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
