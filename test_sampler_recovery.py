import unittest
from unittest.mock import patch
from ecmc_fast_sampler import FastSampler

class Client:
    def __init__(self):
        self.session=7; self.state=2; self.excitation=6
        self.writes=[]; self.stop_works=True; self.replace_on_stop=False
    def get(self,pv,**kwargs):
        if 'MCU-Excite-State' in pv: return self.excitation
        return {'State':self.state,'Session':self.session}[pv.rsplit('-',1)[-1]]
    def put(self,pv,value,**kwargs):
        self.writes.append((pv,value))
        if pv.endswith('Sampler-Cmd'):
            if value==0:
                if self.stop_works: self.state=4
                if self.replace_on_stop: self.session+=1
            if value==2: self.state=0
    def commands(self): return [v for p,v in self.writes if p.endswith('Sampler-Cmd')]

class RecoveryTests(unittest.TestCase):
    def test_orphaned_stream_stop_reset_and_idle(self):
        c=Client(); FastSampler(c,'IOC').recover(7)
        self.assertEqual(c.commands(),[0,2]); self.assertEqual(c.state,0)
        self.assertFalse(any(p.endswith(('Excite-Execute','Excite-Stop','EnaCmd')) for p,v in c.writes))
    def test_active_excitation_never_stopped(self):
        for state in (1,2,3,5,7,-1):
            c=Client(); c.excitation=state
            with self.assertRaisesRegex(RuntimeError,'excitation'):
                FastSampler(c,'IOC').recover(7)
            self.assertEqual(c.commands(),[])
    def test_changed_session_not_touched(self):
        c=Client()
        with self.assertRaisesRegex(RuntimeError,'session changed'):
            FastSampler(c,'IOC').recover(6)
        self.assertEqual(c.commands(),[])
    def test_replacement_session_not_reset(self):
        c=Client(); c.replace_on_stop=True
        with self.assertRaisesRegex(RuntimeError,'session changed'):
            FastSampler(c,'IOC').recover(7)
        self.assertEqual(c.commands(),[0])
    def test_stop_timeout_does_not_reset(self):
        c=Client(); c.stop_works=False
        with patch('ecmc_fast_sampler.ACK_TIMEOUT',0):
            with self.assertRaisesRegex(TimeoutError,'not reset'):
                FastSampler(c,'IOC').recover(7)
        self.assertEqual(c.commands(),[0])
    def test_idle_needs_no_command(self):
        c=Client(); c.state=0
        FastSampler(c,'IOC').recover(7)
        self.assertEqual(c.commands(),[])
