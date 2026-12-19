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


    def test_dense_sweep(self):
        rows = [self.row(f, 2 / (1 + ((f-30)/5)**2)**.5)
                for f in range(15, 46)]
        result = notch_candidate(rows)
        self.assertEqual(result["frequency"], 30)
        self.assertAlmostEqual(result["q"], 3)

    def test_rejects_invalid_or_unresolved_data(self):
        rows = [self.row(f, g) for f, g in
                ((10, .8), (20, 1), (30, 2), (40, 1), (50, .8))]
        for invalid in (
            rows + [self.row(30, 2)],
            rows + [self.row(60, float("nan"))],
            rows + [self.row(60, 3)],
            [dict(r, r2_actual=.5) if r["frequency"] == 40 else r for r in rows],
            [dict(r, gain=2) if r["frequency"] == 40 else r for r in rows],
        ):
            with self.subTest(rows=invalid):
                self.assertIsNone(notch_candidate(invalid))


if __name__ == "__main__":
    unittest.main()
