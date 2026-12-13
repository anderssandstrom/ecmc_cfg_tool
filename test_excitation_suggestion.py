import math
import unittest
from autotune.excitation_suggestion import suggest_sine, waveform_bounds


class ExcitationSuggestionTests(unittest.TestCase):
    def test_conservative_bounds(self):
        for room, vel, acc in [(1, .5, 4), (.001, 10, 100),
                               (10, .001, 100), (10, 10, .001)]:
            result = suggest_sine(room, vel, acc)
            a = result["amplitude"]
            w = 2 * math.pi * result["frequency"]
            self.assertGreater(a, 0)
            self.assertLessEqual(a, .1 * room + 1e-12)
            vb, ab = waveform_bounds(result['frequency'], a)
            self.assertLessEqual(vb, .5 * vel + 1e-12)
            self.assertLessEqual(ab, .5 * acc + 1e-12)
            self.assertEqual(result["duration"], 10)

    def test_frequency_scaling(self):
        low = suggest_sine(1, .2, .5, 1)
        high = suggest_sine(1, .2, .5, 10)
        self.assertEqual(high["frequency"],10)
        self.assertAlmostEqual(high["amplitude"],low["amplitude"]/100)
        for f in (1,2,5,10,50,100):
            for ramp in (0,.013,.1,.37,1):
                v,a=waveform_bounds(f,.01,ramp,1000)
                T=math.ceil(1000*(ramp or 1/f))/1000
                w=2*math.pi*f
                for i in range(1001):
                    x=i/1000
                    env=x**3*(10+x*(-15+6*x))
                    d=30*x*x*(1-x)**2/T
                    dd=60*x*(1-x)*(1-2*x)/T**2
                    self.assertLessEqual(.01*math.hypot(env*w,d),v+1e-12)
                    self.assertLessEqual(.01*math.hypot(dd-env*w*w,2*d*w),a+1e-12)

    def test_invalid_limits(self):
        for args in [(0, 1, 1), (1, -1, 1), (1, 1, float("nan"))]:
            with self.assertRaises(ValueError):
                suggest_sine(*args)


if __name__ == "__main__":
    unittest.main()
