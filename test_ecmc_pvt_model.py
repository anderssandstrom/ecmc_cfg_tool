import unittest
from sequencer.ecmc_pvt_model import encode, preview, startup_commands

class PVTModelTests(unittest.TestCase):
    def test_encoding(self):
        d=dict(version=1,id=2,axes=[dict(axis=5,relative=1,samples=100,points=[[0,0,0],[1000,.1,0]])])
        self.assertEqual(encode(d),[2,1,5,1,100,2,0,0,0,1000,.1,0])
        self.assertIn("Cfg.CompilePVTProfile(2)",startup_commands(d))
        d["axes"][0]["points"][1][0]=0
        with self.assertRaises(ValueError): encode(d)
    def test_preview(self):
        rows=preview([[0,0,0],[1000,1,0]])
        self.assertAlmostEqual(rows[0][1],0)
        self.assertAlmostEqual(rows[-1][1],1)
        self.assertAlmostEqual(rows[len(rows)//2][2],1.5)
