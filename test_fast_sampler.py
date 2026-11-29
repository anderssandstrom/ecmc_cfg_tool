import unittest
from ecmc_fast_sampler import FastSampler

class Fake:
    def __init__(self): self.state=0; self.session=0; self.writes=[]
    def get_optional(self,pv,**kw): return self.state
    def get(self,pv,**kw):
        name=pv.rsplit("-",1)[-1]
        return {"State":self.state,"Session":self.session,"Count":3,"Rate":500}[name]
    def put_char_waveform(self,pv,value): self.writes.append((pv,value))
    def put(self,pv,value,**kw):
        self.writes.append((pv,value))
        if pv.endswith("-Cmd"):
            if value==1: self.session+=1; self.state=3
            if value==2: self.state=0
    def get_numeric_waveform(self,pv): return [1.,2.,3.]

class TestSampler(unittest.TestCase):
    def test_capture(self):
        client=Fake(); sampler=FastSampler(client,"IOC")
        self.assertTrue(sampler.available())
        result=sampler.capture(["ax1.enc.actpos"],3,2)
        self.assertEqual(result["ax1.enc.actpos"],[(0.,1.),(.002,2.),(.004,3.)])
        self.assertEqual(client.state,0)
        self.assertEqual(len([p for p,v in client.writes if "-Source" in p]),32)
    def test_busy(self):
        client=Fake(); client.state=2
        with self.assertRaises(RuntimeError): FastSampler(client,"IOC").capture(["ax1.enc.actpos"],3)
    def test_invalid(self):
        with self.assertRaises(ValueError): FastSampler(Fake(),"IOC").capture(["bad"],3)
if __name__=="__main__": unittest.main()
