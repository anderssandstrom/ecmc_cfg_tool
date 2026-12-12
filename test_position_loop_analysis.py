import unittest
import numpy as np
from autotune.position_loop import outer_loop_response, position_response_metrics


class PositionLoopTests(unittest.TestCase):
    def test_reconstruction(self):
        f = np.array([1., 10., 100.])
        loop = 10/(1j*f)
        measured = loop/(1+loop)
        estimated, valid = outer_loop_response(f, measured, .01)
        self.assertTrue(valid.all())
        np.testing.assert_allclose(estimated, loop)

    def test_ill_conditioned(self):
        estimated, valid = outer_loop_response([1, 2], [1, .5])
        self.assertFalse(valid[0])
        self.assertTrue(np.isnan(estimated[0]))
        self.assertAlmostEqual(estimated[1], 1)

    def test_metrics(self):
        m = position_response_metrics([1, 2], [1, -1j*.5])
        self.assertEqual(m["peak_frequency"], 1)
        self.assertAlmostEqual(m["phase_deg"][1], -90)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            outer_loop_response([2, 1], [.5, .5])


if __name__ == "__main__":
    unittest.main()
