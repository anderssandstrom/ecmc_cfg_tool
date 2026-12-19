import unittest
import numpy as np
from autotune.stream_capture import measurement_response

class StreamCaptureTests(unittest.TestCase):
    def setUp(self):
        self.t = np.arange(6000)/1000
        self.state = np.zeros(len(self.t))
        self.state[500:1000] = 1
        self.state[1000:5000] = 2
        self.state[5000:5500] = 3
        self.state[5500:] = 4
        self.u = .1*np.sin(2*np.pi*5*self.t)
        self.y = .08*np.sin(2*np.pi*5*self.t-.3)+10
        self.meta = dict(rate=1000, missing=0, dropped=0)
        self.data = {name:list(zip(self.t,v)) for name,v in
                     (("ax1.exc.state", self.state), ("ax1.traj.setpos", self.u),
                      ("ax1.enc.actpos", self.y))}

    def test_response(self):
        f,h,ru,ry = measurement_response(self.data,self.meta,1,5)
        self.assertEqual(f,5)
        self.assertAlmostEqual(abs(h),.8)
        self.assertAlmostEqual(np.angle(h),-.3)
        self.assertGreater(min(ru,ry),.99)

    def test_detailed_response(self):
        r=measurement_response(self.data,self.meta,1,5,detailed=True)
        self.assertAlmostEqual(r["gain"],.8)
        self.assertAlmostEqual(r["gain_db"],20*np.log10(.8))
        self.assertAlmostEqual(r["phase_deg"],np.degrees(-.3))
        error=self.u[1000:5000]-self.y[1000:5000]
        self.assertAlmostEqual(r["error_rms"],np.sqrt(np.mean(error**2)))
        self.assertAlmostEqual(r["error_peak"],np.max(np.abs(error)))
        self.assertEqual(r["samples"],4000)

    def test_raw_capture_preserves_full_resolution(self):
        import json
        self.data['ax1.enc.actvel']=list(zip(self.t,np.gradient(self.y)*1000))
        r=measurement_response(self.data,self.meta,1,5,detailed=True)
        restored=json.loads(json.dumps(r,allow_nan=False))
        self.assertEqual(set(restored['raw_capture']),set(self.data))
        for name,samples in self.data.items():
            np.testing.assert_array_equal(restored['raw_capture'][name],samples)
        self.assertEqual(len(restored['raw_capture']['ax1.enc.actpos']),6000)

    def test_low_quality_retained(self):
        self.data["ax1.enc.actpos"] = list(zip(self.t, self.y+.05*np.sin(2*np.pi*10*self.t)))
        with self.assertRaises(ValueError):
            measurement_response(self.data,self.meta,1,5)
        r=measurement_response(self.data,self.meta,1,5,detailed=True,retain_low_quality=True,settling_cycles=3)
        self.assertAlmostEqual(r["gain"],.8)
        self.assertEqual(r["quality"],"Poor")
        self.assertAlmostEqual(r["residual_peak_hz"],10)
        self.assertEqual(r["samples"],3400)

    def test_missing(self):
        for field in ("missing","dropped"):
            with self.assertRaises(ValueError):
                measurement_response(self.data,dict(self.meta,**{field:1}),1,5)

    def test_gap(self):
        for rows in self.data.values():
            del rows[2000]
        with self.assertRaises(ValueError):
            measurement_response(self.data,self.meta,1,5)

    def test_aborted(self):
        self.data["ax1.exc.state"][-1]=(self.t[-1],6)
        with self.assertRaises(ValueError):
            measurement_response(self.data,self.meta,1,5)

    def test_truncated(self):
        for name in self.data:
            self.data[name]=self.data[name][1000:]
        with self.assertRaises(ValueError):
            measurement_response(self.data,self.meta,1,5)

if __name__ == "__main__":
    unittest.main()
