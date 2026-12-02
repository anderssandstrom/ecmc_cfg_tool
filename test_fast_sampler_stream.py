import unittest
from ecmc_fast_sampler import StreamHistory

class TestStreamHistory(unittest.TestCase):
    def test_staggered_channels_and_cycle_time(self):
        h=StreamHistory(["a","b"],7)
        self.assertFalse(h.feed(1,[7,0,100,500,2,0,3,4]))
        self.assertTrue(h.feed(0,[7,0,100,500,2,0,1,2]))
        self.assertEqual(h.snapshot(),{"a":[(0.,1.),(.002,2.)],"b":[(0.,3.),(.002,4.)]})
        self.assertFalse(h.feed(0,[7,2,108,500,2,1,5,6]))
        self.assertTrue(h.feed(1,[7,2,108,500,2,1,7,8]))
        self.assertEqual(h.info()["missing"],1)
        self.assertEqual(h.info()["dropped"],1)
        self.assertAlmostEqual(h.snapshot()["a"][-1][0],.01)
    def test_reject_stale_and_mismatched_frames(self):
        h=StreamHistory(["a","b"],7)
        self.assertFalse(h.feed(0,[6,0,100,500,2,0,1]))
        self.assertFalse(h.feed(0,[7,0,100,500,2,0,1]))
        self.assertFalse(h.feed(1,[7,0,101,500,2,0,2]))
        self.assertTrue(h.feed(1,[7,0,100,500,2,0,2]))
        self.assertFalse(h.feed(0,[7,0,100,500,2,0,1]))
    def test_bounded_history(self):
        h=StreamHistory(["a"],1,seconds=.02,max_points=3)
        for i in range(10):
            self.assertTrue(h.feed(0,[1,i,i,100,1,0,i]))
        self.assertLessEqual(len(h.snapshot()["a"]),3)
    def test_malformed_frame(self):
        h=StreamHistory(["a"],1)
        for frame in ([1,0,0,0,1,0,1],[1,0,0,100,1,0,float("nan")],[1,0,0,100,0,0,1]):
            self.assertFalse(h.feed(0,frame))

if __name__=="__main__": unittest.main()
