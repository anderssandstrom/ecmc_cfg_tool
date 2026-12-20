import unittest
from threading import Event
from unittest.mock import patch
from types import SimpleNamespace

from ecmc_fast_sampler import CaptureCancelled, FastSampler

class Fake:
    def __init__(self): self.state=0; self.session=0; self.writes=[]
    def get_optional(self,pv,**kw): return self.state
    def get(self,pv,**kw):
        name=pv.rsplit("-",1)[-1]
        return {"State":self.state,"Session":self.session,"Count":3,"Rate":500,"Data1.NORD":3}[name]
    def put_char_waveform(self,pv,value): self.writes.append((pv,value))
    def put(self,pv,value,**kw):
        self.writes.append((pv,value))
        if pv.endswith("-Cmd"):
            if value==1: self.session+=1; self.state=3
            if value==2: self.state=0
    def get_numeric_waveform(self,pv,*,count=None):
        return ([1.,2.,3.]+[0.]*65533)[:count]

class TestSampler(unittest.TestCase):
    def test_capture(self):
        client=Fake(); sampler=FastSampler(client,"IOC")
        self.assertTrue(sampler.available())
        result=sampler.capture(["ax1.enc.actpos"],3,2)
        self.assertEqual(result["ax1.enc.actpos"],[(0.,1.),(.002,2.),(.004,3.)])
        self.assertEqual(client.state,0)
        self.assertEqual(len([p for p,v in client.writes if "-Source" in p]),32)
    def test_capture_native_sources(self):
        for source in ("plcs.ax12.mon.lowsoftlim", "ec0.s2.sm2.p0.e0", "ec0.s2.status.3"):
            with self.subTest(source=source):
                client = Fake()
                result = FastSampler(client, "IOC").capture([source], 3)
                self.assertIn(("IOC:MCU-Sampler-Source1", source), client.writes)
                self.assertEqual(len(result[source]), 3)

    def test_central_excitation_capture_sources(self):
        for field in ("state", "progress", "pos", "vel", "acc", "abortreason"):
            source = "mcu.exc." + field
            with self.subTest(source=source):
                client = Fake()
                result = FastSampler(client, "IOC").capture([source], 3)
                self.assertEqual(len(result[source]), 3)
                self.assertIn(("IOC:MCU-Sampler-Source1", source), client.writes)

    def test_central_excitation_stream_with_axis_feedback(self):
        sources = tuple("ax2."+field for field in
                        ("traj.setpos", "enc.actpos", "traj.setvel", "enc.actvel", "cntrl.error")) + ("mcu.exc.state",)
        cancel = Event()
        callbacks, closed, snapshots = [], [], []
        def subscribe(pv, callback):
            callbacks.append(callback)
            return SimpleNamespace(close=lambda: closed.append(pv))
        class Streaming(Fake):
            def put(self, pv, value, **kw):
                super().put(pv, value, **kw)
                if pv.endswith("-Cmd"):
                    if value == 1:
                        self.state = 2
                        for callback in callbacks:
                            callback(value=[self.session, 0, 100, 1000, 2, 0, 1, 2])
                    elif value == 0:
                        self.state = 4
        def update(snapshot, metadata):
            snapshots.append(snapshot)
            cancel.set()
        client = Streaming()
        result = FastSampler(client, "IOC").stream(sources, cancel=cancel,
                            subscribe=subscribe, on_update=update)
        self.assertTrue(snapshots)
        self.assertEqual(set(result), set(sources))
        self.assertEqual(result["mcu.exc.state"], [(0., 1.), (.001, 2.)])
        self.assertIn(("IOC:MCU-Sampler-Source6", "mcu.exc.state"), client.writes)
        self.assertEqual(len(closed), 6)
        self.assertEqual(client.state, 4)

    def test_unknown_central_sources_rejected_before_writes(self):
        for source in ("mcu.exc.execute", "mcu.exc.axis", "mcu.exc.state.0", "mcu.other", "mcu.exc.state\n"):
            for streaming in (False, True):
                with self.subTest(source=source, streaming=streaming):
                    client = Fake()
                    sampler = FastSampler(client, "IOC")
                    with self.assertRaisesRegex(ValueError, "invalid sampler name"):
                        if streaming:
                            sampler.stream([source], subscribe=lambda *a, **k: None)
                        else:
                            sampler.capture([source], 3)
                    self.assertEqual(client.writes, [])

    def test_waveform_count_mismatch_releases_session(self):
        class ShortWaveform(Fake):
            def get(self, pv, **kw):
                if pv.endswith(".NORD"):
                    return 2
                return super().get(pv, **kw)

        client = ShortWaveform()
        with self.assertRaisesRegex(RuntimeError, "IOC waveform contains 2 samples, expected 3"):
            FastSampler(client, "IOC").capture(["ax1.enc.actpos"], 3)
        self.assertEqual(client.state, 0)

    def test_busy(self):
        client=Fake(); client.state=2
        with self.assertRaises(RuntimeError): FastSampler(client,"IOC").capture(["ax1.enc.actpos"],3)
    def test_invalid(self):
        with self.assertRaises(ValueError): FastSampler(Fake(),"IOC").capture(["bad"],3)
    def test_stop_during_configuration_does_not_start_ioc(self):
        cancel = Event()

        class CancelDuringSetup(Fake):
            def put_char_waveform(self, pv, value):
                super().put_char_waveform(pv, value)
                cancel.set()

        client = CancelDuringSetup()
        with self.assertRaises(CaptureCancelled):
            FastSampler(client, "IOC").capture(["ax1.enc.actpos"], 3, cancel=cancel)
        self.assertEqual(client.writes, [("IOC:MCU-Sampler-Source1", "ax1.enc.actpos")])

    def test_unacknowledged_start_times_out_without_stopping_another_session(self):
        class RejectStart(Fake):
            def put(self, pv, value, **kw):
                self.writes.append((pv, value))

        client = RejectStart()
        with patch("ecmc_fast_sampler.ACK_TIMEOUT", 0):
            with self.assertRaisesRegex(TimeoutError, "did not acknowledge sampler start"):
                FastSampler(client, "IOC").capture(["ax1.enc.actpos"], 3)
        self.assertEqual([v for pv, v in client.writes if pv.endswith("-Cmd")], [1])

    def test_stop_returns_partial_data_and_releases_session(self):
        cancel = Event()

        class StopDuringCapture(Fake):
            def put(self, pv, value, **kw):
                super().put(pv, value, **kw)
                if pv.endswith("-Cmd"):
                    if value == 1:
                        self.state = 2
                        cancel.set()
                    elif value == 0:
                        self.state = 4

        client = StopDuringCapture()
        result = FastSampler(client, "IOC").capture(["ax1.enc.actpos"], 10, cancel=cancel)
        self.assertEqual(len(result["ax1.enc.actpos"]), 3)
        self.assertEqual([v for pv, v in client.writes if pv.endswith("-Cmd")], [1, 0, 2])
        self.assertEqual(client.state, 0)

    def test_rejected_start_names_the_bad_source(self):
        class RejectSecondSource(Fake):
            def put(self, pv, value, **kw):
                self.writes.append((pv, value))

            def get(self, pv, **kw):
                if pv.endswith("-InvalidChannel"):
                    return 2
                return super().get(pv, **kw)

        with patch("ecmc_fast_sampler.ACK_TIMEOUT", 0):
            with self.assertRaisesRegex(RuntimeError, r"Source 2 \(ax1.unknown\) was rejected"):
                FastSampler(RejectSecondSource(), "IOC").capture(["ax1.enc.actpos", "ax1.unknown"], 3)

if __name__=="__main__": unittest.main()
