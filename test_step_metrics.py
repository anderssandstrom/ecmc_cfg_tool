import json
import unittest
import numpy as np
from autotune.broadband import broadband_response

class StepMetricsTests(unittest.TestCase):
    def response(self, kind='second', gain=1., damping=.3, delay=.1):
        rate=1000; t=np.arange(4001)/rate; amp=.05
        command=np.where((t>=1)&(t<3),amp,0.)
        state=np.where(t<1,1,np.where(t<3,2,np.where(t<4,3,4)))
        x=np.maximum(t-1-delay,0)
        if kind=='second':
            w=20; wd=w*np.sqrt(1-damping*damping)
            actual=gain*amp*(1-np.exp(-damping*w*x)*(np.cos(wd*x)+damping/np.sqrt(1-damping*damping)*np.sin(wd*x)))
        elif kind=='first': actual=gain*amp*(1-np.exp(-x/.1))
        elif kind=='drift': actual=amp*x
        elif kind=='noisy': actual=np.where(t>=1,amp,0)+np.random.default_rng(42).normal(0,.02*amp,len(t))
        else: actual=np.zeros(len(t))
        raw={k:list(zip(t,v)) for k,v in (('mcu.exc.state',state),('ax1.traj.setpos',command),('ax1.enc.actpos',actual))}
        return broadband_response(raw,dict(rate=rate,missing=0,dropped=0),1,dict(Mode=3,Amp=amp)),actual
    def test_known_damping_and_final_gain_error(self):
        result,actual=self.response(gain=.8)
        m=result['metrics']
        self.assertAlmostEqual(m['damping_ratio_estimate'],.3,delta=.005)
        self.assertAlmostEqual(m['steady_state_error_egu'],.01,delta=1e-5)
        self.assertAlmostEqual(m['steady_state_error_percent'],20,delta=.02)
        expected=np.flatnonzero(actual>=.001)[0]/1000-1
        self.assertAlmostEqual(m['response_delay_s'],expected)
        self.assertGreater(m['response_delay_s'],.1)
        json.dumps(result,allow_nan=False)
    def test_monotonic_response_does_not_imply_critical_damping(self):
        result,_=self.response('first')
        self.assertIsNone(result['metrics']['damping_ratio_estimate'])
        self.assertAlmostEqual(result['metrics']['steady_state_error_egu'],0,delta=1e-7)
    def test_drifting_or_noisy_tail_has_no_steady_state_estimate(self):
        for kind in ('drift','noisy'):
            result,_=self.response(kind)
            self.assertIsNone(result['metrics']['steady_state_error_egu'])
            self.assertIsNone(result['metrics']['damping_ratio_estimate'])
            self.assertIn('steady_state_error',result['metric_unresolved_reasons'])
    def test_no_motion_has_full_error_but_no_delay_or_damping(self):
        result,_=self.response('none')
        self.assertEqual(result['metrics']['steady_state_error_percent'],100)
        self.assertIsNone(result['metrics']['response_delay_s'])
        self.assertIsNone(result['metrics']['damping_ratio_estimate'])

    def test_isolated_peak_does_not_identify_damping(self):
        from autotune.step_metrics import additional_step_metrics
        t=np.arange(4000)/1000
        command=np.where((t>=1)&(t<3),.05,0.)
        actual=command.copy(); actual[1200]=.08
        metrics,_=additional_step_metrics(t,command,actual,np.arange(1000,3000),1000,.05,1000,True)
        self.assertIsNone(metrics['damping_ratio_estimate'])

    def test_positive_final_gain_has_negative_error(self):
        result,_=self.response('first',gain=1.1)
        self.assertAlmostEqual(result['metrics']['steady_state_error_percent'],-10,delta=.01)
