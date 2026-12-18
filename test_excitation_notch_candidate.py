import unittest

from autotune.notch import notch_candidate


class NotchCandidateTests(unittest.TestCase):
    def row(self, frequency, gain, quality=.99):
        return dict(frequency=frequency, gain=gain,
                    r2_set=quality, r2_actual=quality)

    def test_resolved_peak_returns_frequency_and_q(self):
        rows = [self.row(10, .8), self.row(20, 1.0), self.row(30, 2.0),
                self.row(40, 1.0), self.row(50, .8)]
        result = notch_candidate(rows)
        self.assertEqual(result["frequency"], 30)
        self.assertGreater(result["q"], 1)

    def test_does_not_guess_from_flat_or_poor_data(self):
        flat = [self.row(f, 1) for f in (10, 20, 30, 40, 50)]
        poor = [self.row(10, .8), self.row(20, 1), self.row(30, 2, .5),
                self.row(40, 1), self.row(50, .8)]
        self.assertIsNone(notch_candidate(flat))
        self.assertIsNone(notch_candidate(poor))


if __name__ == "__main__":
    unittest.main()
