import math
import unittest
from autotune.excitation_suggestion import suggest_sine


class ExcitationSuggestionTests(unittest.TestCase):
    def test_conservative_bounds(self):
        for room, vel, acc in [(1, .5, 4), (.001, 10, 100),
                               (10, .001, 100), (10, 10, .001)]:
            result = suggest_sine(room, vel, acc)
            a = result["amplitude"]
            w = 2 * math.pi * result["frequency"]
            self.assertGreater(a, 0)
            self.assertLessEqual(a, .1 * room + 1e-12)
            self.assertLessEqual(a * (w + 1.875), .5 * vel + 1e-12)
            self.assertLessEqual(a * (w*w + 3.75*w + 6), .5 * acc + 1e-12)
            self.assertEqual(result["duration"], 10)

    def test_invalid_limits(self):
        for args in [(0, 1, 1), (1, -1, 1), (1, 1, float("nan"))]:
            with self.assertRaises(ValueError):
                suggest_sine(*args)


if __name__ == "__main__":
    unittest.main()
