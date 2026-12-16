"""Display-only zero-order hold for asynchronous PV events."""

def held_points(events, start, end):
    """Clip to window, retaining the last valid event before its start.

    None marks a disconnect/invalid sample. Never bridge such gaps or
    invent a value before the first event. Raw acquisition remains unchanged.
    """
    previous = None
    points = []
    for stamp, value in events:
        if stamp < start:
            previous = value
            continue
        if stamp > end:
            break
        if not points and previous is not None:
            points.append((start, previous))
        if previous is not None:
            points.append((stamp, previous))
        points.append((stamp, value))
        previous = value
    if not points and previous is not None:
        points.append((start, previous))
    if previous is not None:
        points.append((end, previous))
    return points


def envelope_points(points, start, end, pixels):
    """Display-only min/max per pixel, keeping time order and explicit gaps."""
    if end <= start:
        return points
    result=[]
    bucket=[]
    index=None
    def flush():
        if bucket:
            selected={0,len(bucket)-1,
                      min(range(len(bucket)),key=lambda i:bucket[i][1]),
                      max(range(len(bucket)),key=lambda i:bucket[i][1])}
            result.extend(bucket[i] for i in sorted(selected))
            bucket.clear()
    for stamp,value in points:
        if value is None:
            flush()
            result.append((stamp,None))
            index=None
            continue
        current=int((stamp-start)*pixels/(end-start))
        if current!=index:
            flush()
            index=current
        bucket.append((stamp,value))
    flush()
    return result
