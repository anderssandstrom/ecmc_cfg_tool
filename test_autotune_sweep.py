import unittest
from threading import Event
from unittest.mock import patch
from autotune.sweep import sweep_plan, run_sweep
from autotune.excitation_suggestion import waveform_bounds

LIMITS=dict(MinPos=-1,MaxPos=1,MaxVel=.2,MaxAcc=.5,MaxLag=.1,RampTime=0)

class Client:
    def __init__(self):
        self.axis=1
        self.writes=[]
        self.reason=0
        self.state=0
        self.executed=0
    def get(self,name,**kw):
        if name.endswith("-Axis"): return self.axis
        if name.endswith("AbortReason"): return self.reason
        if name.endswith("State"): return self.state
        return 0
    def put(self,name,value,**kw):
        self.writes.append((name,value))
        if name.endswith("-Axis"): self.axis=value
        if name.endswith("-Execute"):
            self.executed+=1
            self.state=1
    def optional_write_access(self,name):
        return True

class SweepTests(unittest.TestCase):
    def plan(self):
        return sweep_plan(LIMITS,1,40,8,.05,1,5,0,1000)

    def test_plan(self):
        plan=self.plan()
        self.assertEqual(len(plan),8)
        for p in plan:
            self.assertAlmostEqual(p["Duration"]*1000,round(p["Duration"]*1000))
            self.assertAlmostEqual(p["Duration"]*p["Freq"],round(p["Duration"]*p["Freq"]))
            v,a=waveform_bounds(p["Freq"],p["Amp"],p["RampTime"],1000)
            self.assertLessEqual(v,.1000000001)
            self.assertLessEqual(a,.2500000001)
        self.assertLess(plan[-1]["Amp"],plan[0]["Amp"])

    def run_case(self,client,stop,results,lose=False,stop_after_first=False):
        clock=[0.]
        def stream(sources,**kw):
            rows={s:[] for s in sources}
            phase=0
            executed=0
            for i in range(1000):
                if kw["cancel"].is_set(): return
                clock[0]+=.1
                if executed!=client.executed:
                    executed=client.executed
                    phase=0
                if executed and client.state!=4:
                    client.state=(1,2,3,4)[min(phase,3)]
                    phase+=1
                for s in sources:
                    rows[s].append((clock[0],client.state if s.endswith("exc.state") else 0.))
                missing=2+int(lose and executed>0)
                kw["on_update"](rows,dict(rate=1000,missing=missing,dropped=1))
            self.fail("Sampler did not finish")
        def result(value):
            results.append(value)
            if stop_after_first: stop.set()
        with patch("autotune.sweep.FastSampler") as sampler, \
             patch("autotune.sweep.time.monotonic",side_effect=lambda:clock[0]), \
             patch("autotune.sweep.measurement_response",side_effect=lambda *a,**k:{"gain":1,"quality":"Good","r2_actual":1}) as fit:
            sampler.return_value.streaming_available.return_value=True
            sampler.return_value.stream.side_effect=stream
            run_sweep(client,"SIMIOC",1,"SIMIOC:M1",self.plan(),0,stop,lambda *a:None,result)
            self.assertEqual(sampler.return_value.stream.call_count,1)
            return fit.call_count

    def test_success(self):
        client=Client()
        results=[]
        self.assertEqual(self.run_case(client,Event(),results),8)
        self.assertEqual(client.executed,8)
        self.assertEqual(len(results),8)

    def test_rejected(self):
        client=Client()
        client.reason=21
        with self.assertRaisesRegex(RuntimeError,"validation rejected"):
            self.run_case(client,Event(),[])
        self.assertEqual(client.executed,0)

    def test_stop_between_points(self):
        client=Client()
        self.assertEqual(self.run_case(client,Event(),[],stop_after_first=True),1)
        self.assertEqual(client.executed,1)

    def test_loss_after_execute_stops_motion(self):
        client=Client()
        with self.assertRaisesRegex(RuntimeError,"RT stream lost samples"):
            self.run_case(client,Event(),[],lose=True)
        self.assertEqual(client.executed,1)
        self.assertTrue(any(name.endswith("-Stop") for name,value in client.writes))

if __name__=="__main__":
    unittest.main()
