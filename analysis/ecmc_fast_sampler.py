"""Finite and continuous synchronous ECMC sampling. No Qt or motion writes."""
import math
import re
import time
from collections import deque
from queue import Queue, Empty, Full

MAX_CHANNELS=32
MAX_SAMPLES=65536
TERMINAL={3,4,5}
ACK_TIMEOUT=3

# The IOC exports these read-only central excitation diagnostics. Keep generic
# MCU parameters out of the sampler namespace.
CENTRAL_EXCITATION_SOURCES = frozenset(
    "mcu.exc." + field for field in
    ("state", "progress", "pos", "vel", "acc", "abortreason"))


def validate_sources(sources):
    sources = tuple(sources)
    if not 1 <= len(sources) <= MAX_CHANNELS or len(set(sources)) != len(sources):
        raise ValueError("Select 1–32 distinct sources")
    for slot, source in enumerate(sources, 1):
        if not isinstance(source, str) or len(source) > 95 or not (
                source in CENTRAL_EXCITATION_SOURCES or re.fullmatch(
                    r"(?:ax[0-9]+|plcs|ec[0-9]+\.s[0-9]+)\.[a-zA-Z0-9_.]+", source)):
            raise ValueError(f"Source {slot} ({source}) has an invalid sampler name")
    return sources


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

    def fresh(self, name):
        self.write(name+".PROC",1)
        return self.read(name)

    def recover(self, expected_session):
        """Explicit operator recovery, never an automatic takeover on start."""
        from autotune.central import pv_prefix, ACTIVE
        def check():
            pv=pv_prefix(self.prefix[:-len(":MCU-Sampler-")])+"State"
            self.client.put(pv+".PROC",1,wait=True)
            state=int(self.client.get(pv,as_string=False,use_monitor=False))
            if state in ACTIVE or state not in (0,4,6):
                raise RuntimeError("Cannot recover sampler while excitation is active or unavailable")
            if int(self.fresh("Session"))!=expected_session:
                raise RuntimeError("Sampler session changed; recovery cancelled")
        check()
        state=int(self.fresh("State"))
        if state in (1,2):
            check()
            self.write("Cmd",0)
            deadline=time.monotonic()+ACK_TIMEOUT
            while int(self.fresh("State")) in (1,2):
                check()
                if time.monotonic()>=deadline:
                    raise TimeoutError("Sampler did not acknowledge stop; not reset")
                time.sleep(.05)
        check()
        if int(self.fresh("State")) in TERMINAL:
            self.write("Cmd",2)
        check()
        if int(self.fresh("State"))!=0:
            raise RuntimeError("Sampler did not return to idle")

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
        sources=validate_sources(sources)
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


    def streaming_available(self):
        return self.client.get_optional(self.pv("FrameMode"),as_string=False) is not None

    def stream(self,sources,divisor=1,publish_rate=20,cancel=None,on_update=None,
               history_seconds=10,subscribe=None):
        """Monitor framed waveforms and report bounded, synchronized snapshots.

        The callback only queues data; processing, IOC commands and snapshots
        happen on the caller's worker thread. One client owns the IOC sampler.
        """
        sources=validate_sources(sources)
        if not isinstance(divisor,int) or not 1<=divisor<=65536:
            raise ValueError("Invalid cycle divisor")
        if not isinstance(publish_rate,int) or not 1<=publish_rate<=100:
            raise ValueError("Invalid publication rate")
        if not math.isfinite(history_seconds) or history_seconds<=0:
            raise ValueError("Invalid history duration")
        if subscribe is None:
            from ecmc_pv_subscriptions import shared_subscriptions
            subscribe=shared_subscriptions.acquire
        def cancelled():
            return cancel is not None and cancel.is_set()
        def check_cancelled():
            if cancelled(): raise CaptureCancelled("Capture cancelled")
        def fresh(name):
            self.write(name+".PROC",1)
            return self.read(name)
        check_cancelled()
        if int(fresh("State")) in (1,2):
            raise RuntimeError("Sampler already running — stop its owning capture or use Recover sampler after a GUI crash")
        previous=int(fresh("Session"))
        leases=[]
        incoming=Queue(maxsize=512)
        # If overloaded, discard the newest event. Sequence gaps are reported
        # by the assembler rather than silently inventing samples.
        def callback(slot):
            def receive(value=None,**kwargs):
                if value is None: return
                try: incoming.put_nowait((slot,tuple(value)))
                except (Full,TypeError): pass
            return receive
        session=None
        history=None
        try:
            for i in range(MAX_CHANNELS):
                check_cancelled()
                self.client.put_char_waveform(self.pv(f"Source{i+1}"),
                    sources[i] if i<len(sources) else "")
            self.write("Divisor",divisor)
            self.write("PublishRate",publish_rate)
            self.write("FrameMode",1)
            for i in range(len(sources)):
                check_cancelled()
                leases.append(subscribe(self.pv(f"Frame{i+1}"),callback=callback(i)))
            check_cancelled()
            self.write("Cmd",1)
            deadline=time.monotonic()+ACK_TIMEOUT
            while time.monotonic()<deadline:
                current=int(fresh("Session"))
                if current!=previous:
                    session=current
                    break
                if cancelled(): break
                time.sleep(.05)
            if session is None:
                slot=self._invalid_source(sources)
                if slot:
                    raise InvalidSamplerSource(slot,sources[slot-1],"was rejected by the IOC sampler")
                raise TimeoutError("IOC did not acknowledge sampler start")
            history=StreamHistory(sources,session,history_seconds)
            last_check=last_update=0.
            last_frame=time.monotonic()
            while not cancelled():
                try:
                    slot,frame=incoming.get(timeout=.05)
                    if history.feed(slot,frame):
                        last_frame=time.monotonic()
                except Empty: pass
                now=time.monotonic()
                if now-last_check>=.5:
                    last_check=now
                    if int(fresh("Session"))!=session:
                        raise RuntimeError("Sampler session changed")
                    state=int(fresh("State"))
                    if state==5:
                        slot=self._invalid_source(sources)
                        if slot: raise InvalidSamplerSource(slot,sources[slot-1],"became invalid")
                        raise RuntimeError("Sampler source became invalid")
                    if state in TERMINAL: break
                    if now-last_frame>max(5.,3./publish_rate):
                        raise TimeoutError("No complete sampler blocks received")
                if on_update and history.dirty and now-last_update>=.05:
                    on_update(history.snapshot(),history.info())
                    last_update=now
            return history.snapshot()
        finally:
            try:
                if session is not None and int(fresh("Session"))==session:
                    if int(fresh("State")) in (1,2):
                        self.write("Cmd",0)
                        deadline=time.monotonic()+ACK_TIMEOUT
                        while time.monotonic()<deadline and int(fresh("State")) in (1,2):
                            time.sleep(.05)
            finally:
                for lease in leases: lease.close()


class StreamHistory:
    """Assemble whole blocks across independently staggered channel monitors."""
    def __init__(self,sources,session,seconds=10,max_points=200000):
        self.sources=tuple(sources)
        self.session=session
        self.seconds=seconds
        self.rows={s:deque(maxlen=max_points) for s in self.sources}
        self.pending={}
        self.last=-1
        self.origin=None
        self.rate=0.
        self.divisor=0
        self.dropped=0
        self.missing=0
        self.dirty=False

    def feed(self,slot,frame):
        if not 0<=slot<len(self.sources) or not 7<=len(frame)<=4102:
            return False
        try:
            session,seq,cycle,rate,divisor,dropped=map(float,frame[:6])
            values=tuple(map(float,frame[6:]))
            if not all(math.isfinite(v) for v in (*frame[:6],*values)):
                return False
            if any(v<0 or v!=int(v) for v in (session,seq,cycle,divisor,dropped)):
                return False
            if session!=self.session or seq<=self.last or rate<=0 or divisor<1:
                return False
            seq,cycle,divisor,dropped=map(int,(seq,cycle,divisor,dropped))
        except (TypeError,ValueError,OverflowError):
            return False
        meta=(cycle,rate,divisor,dropped,len(values))
        entry=self.pending.setdefault(seq,(meta,{}))
        if entry[0]!=meta:
            return False
        entry[1][slot]=values
        # Bound incomplete blocks, even if one channel disconnects.
        while len(self.pending)>8:
            del self.pending[min(self.pending)]
        if len(entry[1])!=len(self.sources):
            return False
        if self.origin is None:
            self.origin=cycle
            self.rate=rate
            self.divisor=divisor
        if rate!=self.rate or divisor!=self.divisor or cycle<self.origin:
            return False
        start=(cycle-self.origin)/(rate*divisor)
        end=start+(len(values)-1)/rate
        if self.last>=0:
            self.missing+=max(0,seq-self.last-1)
        else:
            self.missing+=seq
        self.last=seq
        self.dropped=dropped
        for i,source in enumerate(self.sources):
            rows=self.rows[source]
            rows.extend((start+j/rate,v) for j,v in enumerate(entry[1][i]))
            while rows and rows[0][0]<end-self.seconds: rows.popleft()
        for old in tuple(self.pending):
            if old<=seq: del self.pending[old]
        self.dirty=True
        return True

    def snapshot(self):
        self.dirty=False
        return {source:list(rows) for source,rows in self.rows.items()}

    def info(self):
        return dict(rate=self.rate,sequence=self.last,dropped=self.dropped,
                    missing=self.missing)
