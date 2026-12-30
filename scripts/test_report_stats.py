"""Report statistics: known answers, pairing, repeated workloads, missing data, no variance and small samples."""
import math
import unittest

import report_stats as stats

SPREAD = [-9, -8, -10, -7, -11, -9, -8, -10, -9, -9, -8, -10]


def compared(percents, *, family=1, base=100.0):
    """One finished comparison with these differences in percent of `base`, one workload each."""
    pairs = [(index, base * (1 + percent / 100), base) for index, percent in enumerate(percents)]
    return stats.finish([stats.compare(pairs, ('m', 'x'), family)])[0]


class CalculationTest(unittest.TestCase):
    def test_describe_with_known_quartiles(self):
        found = stats.describe([4, 1, 3, 2])
        self.assertEqual((4, 2.5, 1, 1.75, 2.5, 3.25, 4), tuple(found[key] for key in ('n', 'mean', 'min', 'q1', 'median', 'q3', 'max')))
        self.assertAlmostEqual(math.sqrt(5 / 3), found['sd'])
        self.assertEqual((1, 7, None), tuple(stats.describe([7])[key] for key in ('n', 'mean', 'sd')))
        self.assertEqual({None}, set(list(stats.describe([]).values())[1:]))

    def test_difference_and_rounding(self):
        self.assertEqual((-25, -25), stats.difference(75, 100))
        self.assertEqual((0.0, 0.0), stats.difference(0.1 + 0.2, 0.3))
        self.assertEqual((5, None), stats.difference(5, 0))
        self.assertEqual((None, None), stats.difference(None, 1))

    def test_sign_test_counts_both_tails(self):
        self.assertEqual(2 / 1024, stats.sign_test(0, 10))
        self.assertEqual(22 / 1024, stats.sign_test(9, 1))
        self.assertEqual(1.0, stats.sign_test(5, 5))

    def test_holm_counts_untested_comparisons(self):
        self.assertEqual([0.03, 0.06, 0.06], [round(p, 12) for p in stats.holm([0.01, 0.04, 0.03])])
        self.assertEqual([0.02, None], stats.holm([0.01, None]))


class DecisionTest(unittest.TestCase):
    def reason(self, percents, **options):
        row = compared(percents, **options)
        self.assertEqual('NO_CLAIM' if row['reason'] != 'CLAIM_RULES_MET' else row['decision'], row['decision'])
        return row['reason']

    def test_a_clear_difference_in_both_directions(self):
        row = compared(SPREAD)
        self.assertEqual(('LOWER', 12, 0, 0), tuple(row[key] for key in ('decision', 'lower', 'ties', 'higher')))
        self.assertAlmostEqual(-9, row['mean_percent'])
        self.assertAlmostEqual(-9 / math.sqrt(14 / 11), row['effect_dz'])
        self.assertTrue(-11 < row['low_percent'] < -9 < row['high_percent'] < -7)
        self.assertEqual('HIGHER', compared([-value for value in SPREAD])['decision'])

    def test_a_larger_family_widens_the_interval_and_raises_p(self):
        one, many = compared(SPREAD), compared(SPREAD, family=20)
        self.assertEqual((one['ci95_low_percent'], one['ci95_high_percent']), (one['low_percent'], one['high_percent']))
        self.assertLess(many['low_percent'], one['low_percent'])
        self.assertGreater(many['high_percent'], one['high_percent'])

    def test_every_reason_for_no_claim(self):
        self.assertEqual('SMALL_SAMPLE', self.reason(SPREAD[:9]))
        self.assertEqual('ALL_EQUAL', self.reason([0] * 12))
        self.assertEqual('ZERO_VARIANCE', self.reason([-9] * 12))
        self.assertEqual('INTERVAL_INCLUDES_ZERO', self.reason([-3, 3, -2, 2, -1, 1, -4, 4, -5, 5]))
        self.assertEqual('BELOW_PRACTICAL_SIZE', self.reason([value / 20 for value in SPREAD]))
        self.assertEqual('SIGN_TEST', self.reason([-9, -8, -10, -7, -11, -9, -8, 1, 1, 1, 0, 0]))
        self.assertEqual('NO_PAIRS', stats.finish([stats.compare([(1, None, 2.0)], ('m', 'x'), 1)])[0]['reason'])

    def test_a_missing_value_leaves_no_fair_sample(self):
        pairs = [(index, 100.0 + value, 100.0) for index, value in enumerate(SPREAD)] + [(99, None, 100.0)]
        row = stats.finish([stats.compare(pairs, ('m', 'x'), 1)])[0]
        self.assertEqual((13, 12, 'NO_CLAIM', 'MISSING_PAIRS'), tuple(row[key] for key in ('workloads', 'pairs', 'decision', 'reason')))

    def test_a_repeated_workload_is_one_observation(self):
        """Twelve optimizer seeds on one workload are averaged first and never become twelve workloads."""
        pairs = [('same', 100.0 + value, 100.0) for value in SPREAD]
        row = stats.finish([stats.compare(pairs, ('m', 'x'), 1)])[0]
        self.assertEqual((12, 1, 1, 'SAME_WORKLOAD'), tuple(row[key] for key in ('replications', 'workloads', 'pairs', 'reason')))
        self.assertAlmostEqual(-9, row['mean_percent'])

    def test_equal_draws_keep_their_weight(self):
        """Ten equal draws of one workload are ten observations; only a run with a single workload counts once."""
        hashes = ['often'] * 10 + ['rare', 'other']
        self.assertEqual(list(range(12)), stats.observations(hashes))
        self.assertEqual([0, 0, 0], stats.observations(['same'] * 3))
        values = [110.0] * 10 + [50.0, 40.0]
        row = stats.finish([stats.compare(list(zip(stats.observations(hashes), values, [100.0] * 12)), ('m', 'x'), 1)])[0]
        self.assertEqual((12, 10), (row['pairs'], row['higher']))
        self.assertAlmostEqual((10 * 10 - 50 - 60) / 12, row['mean_percent'])

    def test_a_caution_only_stops_a_claim(self):
        pairs = [(index, 100.0 + value, 100.0) for index, value in enumerate(SPREAD)]
        row = stats.finish([stats.compare(pairs, ('m', 'x'), 1, caution='UNEQUAL_PROGRESS')])[0]
        self.assertEqual(('NO_CLAIM', 'UNEQUAL_PROGRESS'), (row['decision'], row['reason']))
        self.assertAlmostEqual(-9, row['mean_percent'])
        row = stats.finish([stats.compare(pairs[:9], ('m', 'x'), 1, caution='UNEQUAL_PROGRESS')])[0]
        self.assertEqual('SMALL_SAMPLE', row['reason'])

    def test_unequal_work_gives_counts_only(self):
        row = stats.finish([stats.compare([(1, 50.0, 100.0)] * 2, ('m', 'x'), 1, blocked='UNEQUAL_WORK')])[0]
        self.assertEqual(('NO_CLAIM', 'UNEQUAL_WORK', None, None), tuple(row[key] for key in ('decision', 'reason', 'mean_percent', 'low_percent')))

    def test_the_same_values_give_the_same_interval(self):
        self.assertEqual(compared(SPREAD), compared(SPREAD))


if __name__ == '__main__':
    unittest.main()
