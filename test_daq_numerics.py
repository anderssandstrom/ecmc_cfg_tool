"""Numerical regression tests for offline DAQ analysis (no IOC required)."""
import math
import unittest

from ecmc_daq_qt import (
    _analyze_signal, _resample_uniform, derive_motion_signal,
    estimate_frf, motion_sample_metrics, move_response_metrics, spectrum_peaks,
)


class DaqNumericsTest(unittest.TestCase):
    def test_fft_at_100_hz(self):
        fs=100.0
        n=1024
        f=fs*64/n
        samples=[(i/fs,2*math.sin(2*math.pi*f*i/fs)) for i in range(n)]
        result=_analyze_signal(samples)
        self.assertAlmostEqual(result["sample_rate_hz"],fs,places=6)
        self.assertAlmostEqual(result["peak_freq_hz"],f,places=5)
        self.assertAlmostEqual(result["peak_amplitude"],2,places=2)
        self.assertEqual(result["fft_size"],n)

    def test_uniform_grid_and_large_gap(self):
        samples=[(i*.01,float(i)) for i in range(100)]
        samples += [(10+i*.01,float(i)) for i in range(20)]
        result=_resample_uniform(samples)
        grid=result["uniform"]
        self.assertGreater(len(grid),90)
        self.assertLess(grid[-1][0],2)
        for a,b in zip(grid,grid[1:]):
            self.assertAlmostEqual(b[0]-a[0],result["median_dt_s"],places=10)

    def test_scaled_encoder_difference(self):
        a=[(i*.01,2*i+3) for i in range(50)]
        b=[(i*.01,float(i)) for i in range(50)]
        result=derive_motion_signal(a,"difference",b,2,3)
        self.assertEqual(len(result),50)
        self.assertTrue(all(abs(v)<1e-10 for _,v in result))

    def test_velocity_acceleration(self):
        points=[(i*.01,(i*.01)**2) for i in range(100)]
        velocity=derive_motion_signal(points,"velocity")
        acceleration=derive_motion_signal(points,"acceleration")
        self.assertTrue(velocity and acceleration)
        for t,v in velocity:
            self.assertAlmostEqual(v,2*t,places=8)
        for _,a in acceleration:
            self.assertAlmostEqual(a,2,places=7)

    def test_noise_and_sampling(self):
        points=[(i*.01,2+(-1)**i) for i in range(100)]
        m=motion_sample_metrics(points)
        self.assertAlmostEqual(m["mean"],2)
        self.assertAlmostEqual(m["std"],1)
        self.assertAlmostEqual(m["rms"],math.sqrt(5))
        self.assertAlmostEqual(m["pp"],2)
        self.assertAlmostEqual(m["rate"],100)
        self.assertEqual(m["gaps"],0)

    def test_frf_gain(self):
        points=[(i*.01,math.sin(2*math.pi*6.25*i*.01)) for i in range(1024)]
        result,segments,fs=estimate_frf(points,[(t,2*v) for t,v in points],256)
        self.assertGreaterEqual(segments,2)
        self.assertAlmostEqual(fs,100)
        f,gain=min(result["Magnitude"],key=lambda p:abs(p[0]-6.25))
        self.assertAlmostEqual(f,6.25)
        self.assertAlmostEqual(gain,20*math.log10(2),places=6)
        _,coherence=min(result["Coherence"],key=lambda p:abs(p[0]-6.25))
        self.assertAlmostEqual(coherence,1,places=6)

    def test_frf_inverting_gain_and_phase(self):
        points=[(i*.01,math.sin(2*math.pi*6.25*i*.01)) for i in range(1024)]
        result,_,_=estimate_frf(points,[(t,-3*v) for t,v in points],256)
        _,gain=min(result["Magnitude"],key=lambda p:abs(p[0]-6.25))
        _,phase=min(result["Phase"],key=lambda p:abs(p[0]-6.25))
        _,coherence=min(result["Coherence"],key=lambda p:abs(p[0]-6.25))
        self.assertAlmostEqual(gain,20*math.log10(3),places=6)
        self.assertAlmostEqual(abs(phase),180,places=6)
        self.assertAlmostEqual(coherence,1,places=6)

    def test_frf_unexcited_input(self):
        points=[(i*.01,0.) for i in range(1024)]
        result,_,_=estimate_frf(points,points,256)
        self.assertEqual(result["Magnitude"],[])
        self.assertEqual(result["Phase"],[])
        self.assertEqual(result["Coherence"],[])

    def test_frf_rejects_discontinuous_segments(self):
        points=[(j*10+i*.01,math.sin(i*.1)) for j in range(10) for i in range(32)]
        with self.assertRaises(ValueError):
            estimate_frf(points,points,128)

    def test_fft_nyquist_not_doubled(self):
        points=[(i/128,3.*(-1)**i) for i in range(1024)]
        result=_analyze_signal(points)
        self.assertAlmostEqual(result["spectrum"][-1][0],64.)
        self.assertAlmostEqual(result["spectrum"][-1][1],3.,places=8)

    def test_fft_constant_after_mean_removal(self):
        points=[(i/128,12.) for i in range(1024)]
        result=_analyze_signal(points)
        self.assertTrue(result["spectrum"])
        self.assertTrue(all(abs(amplitude)<1e-12 for _,amplitude in result["spectrum"]))

    def test_spectral_peaks(self):
        spectrum=[(i,10 if i==8 else 5 if i==22 else .01) for i in range(51)]
        self.assertEqual(spectrum_peaks(spectrum),[(8,10),(22,5)])

    def test_move_response(self):
        command=[(i*.01,min(1,max(0,(i-10)/20))) for i in range(100)]
        actual=[(t,1.05 if i==31 else v) for i,(t,v) in enumerate(command)]
        m=move_response_metrics(command,actual)
        self.assertAlmostEqual(m["overshoot_pct"],5)
        self.assertAlmostEqual(m["final_error"],0)
        self.assertIsNotNone(m["settling"])


if __name__=="__main__":
    unittest.main()
