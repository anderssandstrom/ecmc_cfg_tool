"""Exercise the real acquisition orchestration without a running IOC."""
import unittest
from unittest.mock import patch
from threading import Event
from autotune.live import run_sine

BASE = "SIMIOC:M1"
SETTINGS = dict(MinPos=-1, MaxPos=1, MaxVel=.2, MaxAcc=.5, MaxLag=.1,
                Amp=.05, Freq=.5, Duration=10, RampTime=0)

class Client:
    def __init__(self):
        self.axis=1
        self.writes=[]
        self.reason=6
        self.state=0
    def get(self, name, **kw):
        if name.endswith(".SEVR"): return 0
        if name.endswith("-Axis"): return self.axis
        return self.reason if name.endswith("AbortReason") else self.state
    def optional_write_access(self, name):
        return True
    def put(self, name, value, **kw):
        self.writes.append((name,value))
        if name.endswith("-Axis"): self.axis=value

class LiveTests(unittest.TestCase):
    def setUp(self):
        self.client=Client()
        self.stop=Event()
        self.progress=[]
        self.clock=0.
        self.states=[]
        self.loss=False
        self.result={}

    def stream(self, sources, **kw):
        rows={s:[] for s in sources}
        for i,state in enumerate(self.states):
            if kw["cancel"].is_set(): break
            self.clock+=1.
            for s in sources:
                rows[s].append((self.clock,state if s.endswith("exc.state") else 0.))
            kw["on_update"](rows,dict(rate=1000,missing=int(self.loss and i==1),dropped=0))
        return rows

    def run_case(self, **overrides):
        with patch("autotune.live.FastSampler") as sampler, \
             patch("autotune.live.time.monotonic",side_effect=lambda:self.clock), \
             patch("autotune.live.measurement_response",return_value=self.result):
            sampler.return_value.streaming_available.return_value=True
            sampler.return_value.stream.side_effect=self.stream
            return run_sine(self.client,"SIMIOC",1,BASE,dict(SETTINGS,**overrides),
                            self.stop,lambda *args:None,self.progress.append)

    def commands(self):
        return [name.rsplit("-",1)[-1] for name,value in self.client.writes
                if name.endswith(("-Execute","-Stop"))]

    def test_invalid_acceleration_before_any_write(self):
        with self.assertRaisesRegex(ValueError,"acceleration"):
            self.run_case(Amp=.75,Freq=1,MaxVel=10,MaxAcc=10)
        self.assertEqual(self.client.writes,[])

    def test_invalid_velocity_before_any_write(self):
        with self.assertRaisesRegex(ValueError,"velocity"):
            self.run_case(Amp=.75,Freq=1)
        self.assertEqual(self.client.writes,[])

    def test_execute_only_after_complete_first_block(self):
        self.states=[]
        with self.assertRaisesRegex(RuntimeError,"completion"):
            self.run_case()
        self.assertEqual(self.commands(),[])

    def test_rejected_execute_reports_reason_and_stops(self):
        self.states=[0]*6
        with self.assertRaisesRegex(RuntimeError,"Execute not accepted.*reason=6"):
            self.run_case()
        self.assertEqual(self.commands(),["Execute","Stop"])

    def test_ioc_preparation_then_success(self):
        self.states=[0,7,7,7,7,1,2,2,3,4,4]
        self.assertIs(self.run_case(),self.result)
        self.assertEqual(self.result['amplitude'],SETTINGS['Amp'])
        self.assertEqual(self.commands(),["Execute"])

    def test_preparation_abort(self):
        self.states=[0,7,6]
        with self.assertRaisesRegex(RuntimeError,"preparation aborted"):
            self.run_case()
        self.assertEqual(self.commands(),["Execute","Stop"])

    def test_lost_stream_stops_excitation(self):
        self.states=[0,1]
        self.loss=True
        with self.assertRaisesRegex(RuntimeError,"lost samples"):
            self.run_case()
        self.assertEqual(self.commands(),["Execute","Stop"])

    def test_lost_stream_and_failed_stop_preserve_both_errors(self):
        self.states=[0,1]
        self.loss=True
        original_put=self.client.put
        def failing_put(name,value,**kw):
            original_put(name,value,**kw)
            if name.endswith("-Stop"):
                raise ConnectionError("IOC disconnected")
        with patch.object(self.client,"put",side_effect=failing_put):
            with self.assertRaisesRegex(RuntimeError,
                    "lost samples.*Stop could not be confirmed.*IOC disconnected") as error:
                self.run_case()
        self.assertIn("lost samples",str(error.exception.__cause__))
        self.assertEqual(self.commands(),["Execute","Stop"])

    def test_uncertain_execute_attempts_guarded_stop(self):
        self.states=[0]
        original_put=self.client.put
        def failing_put(name,value,**kw):
            original_put(name,value,**kw)
            if name.endswith("-Execute"):
                raise TimeoutError("Execute acknowledgement lost")
        with patch.object(self.client,"put",side_effect=failing_put):
            with self.assertRaisesRegex(TimeoutError,"Execute acknowledgement lost"):
                self.run_case()
        self.assertEqual(self.commands(),["Execute","Stop"])

    def test_stop_before_execute(self):
        self.stop.set()
        self.assertIsNone(self.run_case())
        self.assertEqual(self.commands(),[])

    def test_stale_active_sample_does_not_acknowledge(self):
        self.states=[4,4,4,4,4,4]
        with self.assertRaisesRegex(RuntimeError,"Execute not accepted"):
            self.run_case()
        self.assertEqual(self.commands(),["Execute","Stop"])

if __name__=="__main__":
    unittest.main()
