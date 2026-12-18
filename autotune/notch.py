"""Conservative notch candidate extraction from measured sweep points."""
import math


def notch_candidate(rows):
    """Return a (frequency, Q) candidate only for a resolved interior peak."""
    points = sorted((float(r["frequency"]), float(r["gain"]),
                     min(float(r.get("r2_set", 0)), float(r.get("r2_actual", 0))))
                    for r in rows
                    if r.get("frequency", 0) > 0 and r.get("gain", 0) > 0)
    if len(points) < 5:
        return None
    peak = max(range(1, len(points)-1), key=lambda i: points[i][1])
    frequency, gain, quality = points[peak]
    if quality < .9 or gain < 1.15 * max(points[peak-1][1], points[peak+1][1]):
        return None
    half_power = gain / math.sqrt(2)

    def crossing(indices):
        for a, b in indices:
            f1, g1, _ = points[a]
            f2, g2, _ = points[b]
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
