"""Independent PVT profile document and wire encoding."""
import math
import json

def encode(profile):
    if profile.get("version") != 1:
        raise ValueError("Unsupported PVT document")
    ident, axes = profile["id"], profile["axes"]
    if type(ident) is not int or not 0 <= ident < 32 or not axes:
        raise ValueError("Invalid profile ID or empty profile")
    result = [ident, len(axes)]
    seen = set()
    duration = None
    for axis in axes:
        i, rel, samples, points = (axis[k] for k in ("axis", "relative", "samples", "points"))
        if type(i) is not int or i < 0 or i in seen or rel not in (0, 1) or type(samples) is not int or not 0 <= samples <= 4096:
            raise ValueError("Invalid axis header or duplicate axis")
        seen.add(i)
        if not 2 <= len(points) <= 4096:
            raise ValueError("Each axis requires 2–4096 points")
        result.extend([i, int(rel), samples, len(points)])
        previous = -1
        for point in points:
            if len(point) != 3 or not all(type(x) in (int,float) and math.isfinite(x) for x in point):
                raise ValueError("Invalid PVT point")
            t,p,v = point
            if (previous == -1 and t != 0) or t <= previous:
                raise ValueError("Times must start at zero and increase")
            previous = t
            result.extend(point)
        if duration is not None and previous != duration:
            raise ValueError("All axes must end at the same time")
        duration = previous
    return result

def startup_commands(profile):
    encode(profile)
    i = profile["id"]
    lines = [f'ecmcConfigOrDie "Cfg.CreatePVTProfile({i})"']
    for a in profile["axes"]:
        j = a["axis"]
        lines.append(f'ecmcConfigOrDie "Cfg.AddPVTProfileAxis({i},{j},{int(a["relative"])},{a["samples"]})"')
        for t,p,v in a["points"]:
            lines.append(f'ecmcConfigOrDie "Cfg.AddPVTProfilePoint({i},{j},{t},{p},{v})"')
    lines.append(f'ecmcConfigOrDie "Cfg.CompilePVTProfile({i})"')
    return "\n".join(lines)+"\n"

def load_json(text):
    profile = json.loads(text)
    encode(profile)
    return profile

def preview(points, subdivisions=24):
    """Cubic Hermite segments; time in seconds, velocity in units/s."""
    out = []
    for (t0,p0,v0),(t1,p1,v1) in zip(points,points[1:]):
        dt = (t1-t0)/1000
        a = 2*(p0-p1)+dt*(v0+v1)
        b = 3*(p1-p0)-dt*(2*v0+v1)
        c = dt*v0
        for k in range(subdivisions+1):
            u = k/subdivisions
            out.append((t0/1000+u*dt, ((a*u+b)*u+c)*u+p0,
                        (3*a*u*u+2*b*u+c)/dt, (6*a*u+2*b)/(dt*dt)))
    return out
