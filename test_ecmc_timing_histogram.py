import unittest
from ecmc_timing_histogram import TimingHistory, histogram

class TimingHistogramTest(unittest.TestCase):
    def test_bounded_and_unique(self):
        h=TimingHistory(2)
        h.add("a",1,1)
        h.add("a",99,1)
        h.add("a",2,2)
        h.add("a",3,3)
        self.assertEqual(list(h.samples["a"]),[2,3])
        h.add("a",float("nan"),4)
        h.add("a",5,None)
        self.assertEqual(list(h.samples["a"]),[2,3])
    def test_histogram(self):
        bounds,counts=histogram([[1,2,3],[2,4]],4)
        self.assertEqual(bounds,(1,4))
        self.assertEqual([sum(c) for c in counts],[3,2])
        self.assertEqual(histogram([[]])[0],None)
        self.assertEqual(sum(histogram([[7,7]])[1][0]),2)
    def test_negative_latency(self):
        bounds,counts=histogram([[-2,0,1]],3)
        self.assertEqual(bounds,(-2,1))
        self.assertEqual(sum(counts[0]),3)
