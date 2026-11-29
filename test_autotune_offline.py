import unittest
import numpy as np
from autotune.excitation import stepped_sine
from autotune.identification import frequency_response, fit_mechanical_model, velocity_pi_from_JB

class AutotuneOfflineTests(unittest.TestCase):
    def test_known_gain_phase(self):
        t,u,segments=stepped_sine(1000,[2,10,40],.2)
        y=np.zeros_like(u)
        for a,b,f in segments:
            y[a:b]=.4*np.sin(2*np.pi*f*(t[a:b]-t[a])-np.pi/6+np.angle(np.sum(u[a:b]*np.exp(-2j*np.pi*f*(t[a:b]-t[a]))))+np.pi/2)
        results=frequency_response(t,u,y,segments)
        self.assertEqual(len(results),3)
        for _,h,_,_ in results:
            self.assertAlmostEqual(abs(h),2.,places=2)
            self.assertAlmostEqual(np.angle(h),-np.pi/6,places=2)
    def test_model(self):
        t=np.arange(4000)/1000
        v=np.sin(2*np.pi*t)+.3*np.sin(6*np.pi*t)
        a=2*np.pi*np.cos(2*np.pi*t)+.3*6*np.pi*np.cos(6*np.pi*t)
        result=fit_mechanical_model(t,.2*a+.4*v+.1*np.sign(v),v,smooth_hz=None,deriv_hz=None)
        for key,value in (("J",.2),("B",.4),("Tc",.1)):
            self.assertAlmostEqual(result[key],value,places=3)
        kp,ki=velocity_pi_from_JB(.2,.4,10)
        self.assertAlmostEqual(ki,.2*(2*np.pi*10)**2)
    def test_reject_invalid(self):
        for freqs in ([0],[101],[1e-12]):
            with self.assertRaises(ValueError): stepped_sine(1000,freqs,1)
        with self.assertRaises(ValueError): velocity_pi_from_JB(-1,0)

    def test_waveforms(self):
        from autotune.excitation import waveform
        for mode in ("step","sine","chirp","prbs"):
            t,u=waveform(mode,1000,.2,2,5,40)
            self.assertEqual(len(t),2000)
            self.assertLessEqual(np.max(np.abs(u)),.200000001)
        _,u=waveform("step",1000,.2,2)
        self.assertEqual(u[0],0.)
        self.assertEqual(u[1000],.2)
        with self.assertRaises(ValueError): waveform("chirp",1000,.2,2,5,200)
