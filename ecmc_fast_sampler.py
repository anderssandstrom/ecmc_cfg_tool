"""Finite synchronous ECMC capture. No Qt or motion writes."""
import math
import re
import time

MAX_CHANNELS=32
MAX_SAMPLES=65536
TERMINAL={3,4,5}
ACK_TIMEOUT=3

class CaptureCancelled(Exception):
    pass

class InvalidSamplerSource(RuntimeError):
    def __init__(self, slot, source, reason):
        self.source = source
        super().__init__(f"Source {slot} ({source}) {reason}")

class FastSampler:
    def __init__(self, client, prefix):
        self.client=client
        self.prefix=prefix.rstrip(":")+":MCU-Sampler-"

    def pv(self, name):
        return self.prefix+name

    def available(self):
        return self.client.get_optional(self.pv("State"),as_string=False) is not None

    def read(self,name):
        return float(self.client.get(self.pv(name),as_string=False,use_monitor=False))

    def write(self,name,value):
        self.client.put(self.pv(name),value,wait=True)

    def _invalid_source(self, sources):
        try:
            self.write("InvalidChannel.PROC", 1)
            slot = int(self.read("InvalidChannel"))
        except Exception:
            return None
        if 1 <= slot <= len(sources):
            return slot
        return None

    def capture(self,sources,samples,divisor=1,cancel=None,timeout=610):
        sources=tuple(sources)
        if not 1<=len(sources)<=MAX_CHANNELS or len(set(sources))!=len(sources):
            raise ValueError("Select 1–32 distinct sources")
        for slot, source in enumerate(sources, 1):
            if len(source) > 95 or not re.fullmatch(
                r"(?:ax[0-9]+|plcs|ec[0-9]+\.s[0-9]+)\.[a-zA-Z0-9_.]+", source
            ):
                raise ValueError(f"Source {slot} ({source}) has an invalid sampler name")
        if not isinstance(samples,int) or not 1<=samples<=MAX_SAMPLES or not isinstance(divisor,int) or not 1<=divisor<=65536:
            raise ValueError("Invalid sample count or divisor")
        def check_cancelled():
            if cancel is not None and cancel.is_set():
                raise CaptureCancelled("Capture cancelled")

        check_cancelled()
        if self.read("State")!=0:
            raise RuntimeError("Sampler busy or previous capture not released")
        previous=int(self.read("Session"))
        for i in range(MAX_CHANNELS):
            check_cancelled()
            self.client.put_char_waveform(self.pv(f"Source{i+1}"),sources[i] if i<len(sources) else "")
        check_cancelled()
        self.write("Samples",samples)
        check_cancelled()
        self.write("Divisor",divisor)
        check_cancelled()
        self.write("Cmd",1)
        session=None
        stopped=False
        try:
            deadline=time.monotonic()+timeout
            start_deadline=time.monotonic()+ACK_TIMEOUT
            while time.monotonic()<deadline:
                state=int(self.read("State"))
                current=int(self.read("Session"))
                now=time.monotonic()
                if session is None:
                    if current!=previous:
                        session=current
                    elif now>=start_deadline:
                        check_cancelled()
                        slot = self._invalid_source(sources)
                        if slot:
                            raise InvalidSamplerSource(
                                slot, sources[slot - 1],
                                "was rejected by the IOC sampler. Check the name and value type.",
                            )
                        raise TimeoutError("IOC did not acknowledge sampler start. Check that ECMC is running and the native sources are valid.")
                elif current!=session:
                    raise RuntimeError("Sampler session changed")
                if session is not None:
                    if state in TERMINAL:
                        break
                    if cancel is not None and cancel.is_set() and not stopped:
                        self.write("Cmd",0)
                        stopped=True
                        deadline=time.monotonic()+ACK_TIMEOUT
                time.sleep(.1)
            else:
                if stopped:
                    raise TimeoutError("IOC did not acknowledge sampler stop")
                raise TimeoutError("Sampler did not complete")
            if state==5:
                slot = self._invalid_source(sources)
                if slot:
                    raise InvalidSamplerSource(slot, sources[slot - 1], "became invalid during capture")
                raise RuntimeError("A sampler source became invalid during capture")
            # State, Count and Rate are independently scanned IOC records.
            self.write("Count.PROC",1)
            self.write("Rate.PROC",1)
            count=int(self.read("Count"))
            rate=self.read("Rate")
            if not 0<=count<=samples or not math.isfinite(rate) or rate<=0 or (state==3 and count!=samples):
                raise RuntimeError("Invalid capture metadata")
            result={}
            for i,source in enumerate(sources,1):
                if not stopped:
                    check_cancelled()
                if count:
                    pv=self.pv(f"Data{i}")
                    self.client.put(pv+".PROC",1,wait=True)
                    # CA can pad a fixed-size read. Verify the IOC's actual
                    # element count before requesting exactly that many values.
                    stored=int(self.read(f"Data{i}.NORD"))
                    if stored!=count:
                        raise RuntimeError(f"{source}: IOC waveform contains {stored} samples, expected {count} ({pv})")
                    values=self.client.get_numeric_waveform(pv,count=count)
                    if len(values)!=count:
                        raise RuntimeError(f"{source}: received {len(values)} samples, expected {count} ({pv})")
                    for j,value in enumerate(values):
                        if not math.isfinite(value):
                            raise RuntimeError(f"{source}: non-finite value at sample {j+1} ({pv})")
                else: values=[]
                result[source]=[(j/rate,v) for j,v in enumerate(values)]
            if int(self.read("Session"))!=session:
                raise RuntimeError("Sampler session changed during readout")
            return result
        finally:
            # Never release a capture known to belong to another client.
            if session is not None and int(self.read("Session"))==session:
                state=int(self.read("State"))
                if state in (1,2) and not stopped:
                    self.write("Cmd",0)
                    deadline=time.monotonic()+3
                    while time.monotonic()<deadline and int(self.read("State")) in (1,2):
                        time.sleep(.1)
                if int(self.read("Session"))==session and int(self.read("State")) in TERMINAL:
                    self.write("Cmd",2)
