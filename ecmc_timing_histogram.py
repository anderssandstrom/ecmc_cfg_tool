"""Bounded GUI-only timing histograms. All input values are microseconds."""
from collections import deque
import math

class TimingHistory:
    def __init__(self, capacity=600):
        self.capacity=capacity
        self.samples={}
        self.last={}

    def clear(self):
        self.samples.clear()
        self.last.clear()

    def add(self,key,value,stamp):
        try:
            value=float(value)
            if not math.isfinite(value) or stamp is None:
                return
        except (TypeError,ValueError,OverflowError):
            return
        if self.last.get(key)==stamp:
            return
        self.last[key]=stamp
        self.samples.setdefault(key,deque(maxlen=self.capacity)).append(value)

def histogram(series,bins=24):
    values=[v for samples in series for v in samples]
    if not values:
        return None,[[] for _ in series]
    low,high=min(values),max(values)
    if low==high:
        delta=max(abs(low)*0.05,0.001)
        low,high=low-delta,high+delta
    width=(high-low)/bins
    counts=[]
    for samples in series:
        row=[0]*bins
        for value in samples:
            row[min(bins-1,max(0,int((value-low)/width)))]+=1
        counts.append(row)
    return (low,high),counts
