"""Finite synchronous ECMC capture. No Qt or motion writes."""
import math
import re
import time

MAX_CHANNELS=32
MAX_SAMPLES=65536
TERMINAL={3,4,5}

class FastSampler:
    def __init__(self, client, prefix):
        self.client=client
        self.prefix=prefix.rstrip(":")+":MCU-Sampler-"

    def pv(self, name):
        return self.prefix+name

    def available(self):
        return self.client.get_optional(self.pv("State"),as_string=False) is not None

    def read(self,name):
        return float(self.client.get(self.pv(name),as_string=False))

    def write(self,name,value):
        self.client.put(self.pv(name),value,wait=True)

    def capture(self,sources,samples,divisor=1,cancel=None,timeout=610):
        sources=tuple(sources)
        if not 1<=len(sources)<=MAX_CHANNELS or len(set(sources))!=len(sources):
            raise ValueError("Select 1–32 distinct sources")
        if any(not re.fullmatch(r"ax[0-9]+\.[a-zA-Z0-9_.]+",s) or len(s)>95 for s in sources):
            raise ValueError("Invalid native axis source")
        if not isinstance(samples,int) or not 1<=samples<=MAX_SAMPLES or not isinstance(divisor,int) or not 1<=divisor<=65536:
            raise ValueError("Invalid sample count or divisor")
        if self.read("State")!=0:
            raise RuntimeError("Sampler busy or previous capture not released")
        previous=int(self.read("Session"))
        for i in range(MAX_CHANNELS):
            self.client.put_char_waveform(self.pv(f"Source{i+1}"),sources[i] if i<len(sources) else "")
        self.write("Samples",samples)
        self.write("Divisor",divisor)
        self.write("Cmd",1)
        session=None
        stopped=False
        try:
            deadline=time.monotonic()+timeout
            while time.monotonic()<deadline:
                current=int(self.read("Session"))
                state=int(self.read("State"))
                if current!=previous:
                    if session is None: session=current
                    if current!=session: raise RuntimeError("Sampler session changed")
                    if state in TERMINAL: break
                    if cancel is not None and cancel.is_set() and not stopped:
                        self.write("Cmd",0)
                        stopped=True
                time.sleep(.1)
            else:
                raise TimeoutError("Sampler did not complete")
            if state==5: raise RuntimeError("Invalid sampler source")
            count=int(self.read("Count"))
            rate=self.read("Rate")
            if not 0<=count<=samples or not math.isfinite(rate) or rate<=0 or (state==3 and count!=samples):
                raise RuntimeError("Invalid capture metadata")
            result={}
            for i,source in enumerate(sources,1):
                if count:
                    pv=self.pv(f"Data{i}")
                    self.client.put(pv+".PROC",1,wait=True)
                    values=self.client.get_numeric_waveform(pv)
                    if len(values)!=count or not all(math.isfinite(v) for v in values):
                        raise RuntimeError("Invalid waveform length or value")
                else: values=[]
                result[source]=[(j/rate,v) for j,v in enumerate(values)]
            if int(self.read("Session"))!=session:
                raise RuntimeError("Sampler session changed during readout")
            return result
        finally:
            # Never release a capture known to belong to another client.
            if session is not None and int(self.read("Session"))==session:
                state=int(self.read("State"))
                if state in (1,2):
                    self.write("Cmd",0)
                    deadline=time.monotonic()+3
                    while time.monotonic()<deadline and int(self.read("State")) in (1,2):
                        time.sleep(.1)
                if int(self.read("Session"))==session and int(self.read("State")) in TERMINAL:
                    self.write("Cmd",2)
