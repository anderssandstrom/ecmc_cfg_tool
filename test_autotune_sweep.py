import unittest
from threading import Event
from unittest.mock import patch
from autotune.sweep import sweep_plan, run_sweep
from autotune.excitation_suggestion import waveform_bounds

LIMITS=dict(MinPos=-1,MaxPos=1,MaxVel=.2,MaxAcc=.5,MaxLag=.1,RampTime=0)

class Client:
    def __init__(self):
        self.writes=[]
        self.reason=0
    def get(self,name,**kw):
        return self.reason if name.endswith("AbortReason") else 0
    def put(self,name,value,**kw):
        self.writes.append((name,value))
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
    def test_success(self):
        client=Client()
        results=[]
        with patch("autotune.sweep.run_sine",return_value={"gain":1}) as run:
            run_sweep(client,"SIMIOC",1,"SIMIOC:M1",self.plan(),0,Event(),lambda *a:None,results.append)
            self.assertEqual(run.call_count,8)
            self.assertEqual(len(results),8)
    def test_rejected(self):
        client=Client()
        client.reason=21
        with patch("autotune.sweep.run_sine") as run:
            with self.assertRaisesRegex(RuntimeError,"validation rejected"):
                run_sweep(client,"SIMIOC",1,"SIMIOC:M1",self.plan(),0,Event(),lambda *a:None,lambda *a:None)
            run.assert_not_called()
    def test_stop_between_points(self):
        client=Client()
        stop=Event()
        with patch("autotune.sweep.run_sine",return_value={"gain":1}) as run:
            run_sweep(client,"SIMIOC",1,"SIMIOC:M1",self.plan(),0,stop,lambda *a:None,lambda r:stop.set())
            self.assertEqual(run.call_count,1)

if __name__=="__main__":
    unittest.main()
