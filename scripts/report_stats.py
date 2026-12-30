"""Paired statistics for `lattora report`, with every choice fixed before a result is seen (stdlib only).

One value is one independent workload. Two methods are compared workload by workload, as the difference in percent
of the baseline. A result is LOWER or HIGHER only if all rules in RULES hold; everything else is NO_CLAIM with a
reason. The interval is the BCa bootstrap of the frozen research analysis, from statistics_validator.
"""
import math

from statistics_validator import JavaRandom, bca, endpoint, mean, quantile, sd, seed

SEED = 18
ALPHA = 0.05
RESAMPLES, LARGE_SAMPLE, LARGE_RESAMPLES = 10_000, 1000, 2000
MIN_WORKLOADS = 10
MIN_EFFECT_PERCENT = 1.0
# A tenth of the smallest claim: a larger difference in the work done could explain part of an energy difference.
MAX_WORK_DIFFERENCE_PERCENT = 0.1
# The tolerance of the validators: two placements with the same power may differ in the last digits.
REL_TOL, ABS_TOL = 2e-12, 1e-10

REASONS = {
    'CLAIM_RULES_MET': 'All rules for a claim are met.',
    'NO_PAIRS': 'No workload has a value for both.',
    'SAME_WORKLOAD': 'All replications are the same workload, so there is only one independent observation.',
    'MISSING_PAIRS': 'At least one workload has no value for one of the two, so the rest is not a fair sample.',
    'UNEQUAL_WORK': 'Not every VM ended the same way under both in every replication, so energy and delay are not comparable.',
    'ALL_EQUAL': 'Both have the same value on every workload.',
    'SMALL_SAMPLE': f'Fewer than {MIN_WORKLOADS} independent workloads.',
    'ZERO_VARIANCE': 'The difference is the same on every workload, so no interval can be calculated.',
    'INTERVAL_UNDEFINED': 'The bootstrap interval cannot be calculated for these values.',
    'INTERVAL_INCLUDES_ZERO': 'The interval includes zero.',
    'SIGN_TEST': 'The sign test does not support the direction of the mean.',
    'BELOW_PRACTICAL_SIZE': f'The mean difference, before rounding, is below {MIN_EFFECT_PERCENT:g} %.',
    'UNEQUAL_PROGRESS': 'Every VM ended the same way, but VMs that still ran at the horizon had got further under one of the two, so part of '
                        'the energy difference comes from unequal work.',
}
FIXED_BASELINE = 'The baseline, the measures and these rules are fixed before the results are read. No test is chosen by its result.'
CHOSEN_BASELINE = ('The baseline was chosen with --baseline and replaces the default, {default}. The measures and these rules are fixed. A claim is only '
                   'fair if the baseline was chosen before the results were known.')
RULES = (
    f'At least {MIN_WORKLOADS} independent workloads, and a value for both sides on every one of them.',
    f'The bootstrap interval of the mean difference (BCa, {RESAMPLES:,} resamples, {LARGE_RESAMPLES:,} above {LARGE_SAMPLE:,} '
    'workloads, fixed seed) does not include zero. It is widened so that all comparisons of the report together keep '
    f'{100 * (1 - ALPHA):.0f} % (Bonferroni).',
    f'The two-sided exact sign test, Holm-corrected over all comparisons of the report, gives at most {ALPHA:g} and points '
    'the same way as the mean.',
    f'The mean difference is at least {MIN_EFFECT_PERCENT:g} % of the baseline.',
)
WORK_RULE = (f'For energy: the work done differs by at most {MAX_WORK_DIFFERENCE_PERCENT:g} % of that under the baseline, as the mean of the '
             'differences without their sign.')
ASSUMPTIONS = (
    'Generated workloads are independent draws from one configuration, so each replication counts, also if two draws are equal. If all '
    'replications have the same workload, they count as one observation and their values are averaged first.',
    'The interval assumes that the drawn workloads represent the configuration. With few workloads it tends to be too narrow.',
    'The sign test ignores ties and uses only the direction of each difference.',
)


def settings():
    return {'seed': SEED, 'family_alpha': ALPHA, 'bootstrap': 'BCa of the mean paired difference in percent',
            'resamples': RESAMPLES, 'resamples_above_1000_workloads': LARGE_RESAMPLES, 'min_workloads': MIN_WORKLOADS,
            'min_effect_percent': MIN_EFFECT_PERCENT, 'max_work_difference_percent': MAX_WORK_DIFFERENCE_PERCENT,
            'tie_relative_tolerance': REL_TOL, 'tie_absolute_tolerance': ABS_TOL,
            'quantile': 'type 7 (linear interpolation)', 'interval_correction': 'Bonferroni', 'sign_test_correction': 'Holm'}


def average(values):
    """The exactly rounded mean, or None without values."""
    return math.fsum(values) / len(values) if values else None


def describe(values):
    """Count, mean, spread and quartiles; the standard deviation needs two values."""
    ordered = sorted(values)
    quartiles = [quantile(ordered, q) if ordered else None for q in (0, 0.25, 0.5, 0.75, 1)]
    return {'n': len(ordered), 'mean': average(ordered), 'sd': sd(ordered),
            **dict(zip(('min', 'q1', 'median', 'q3', 'max'), quartiles))}


def difference(value, base):
    """(difference, percent of the baseline), with a rounding difference as exactly zero; None if undefined."""
    if value is None or base is None:
        return None, None
    if math.isclose(value, base, rel_tol=REL_TOL, abs_tol=ABS_TOL):
        return 0.0, 0.0
    return value - base, 100 * (value - base) / base if base else None


def sign_test(below, above):
    """Two-sided exact probability of a split at least this uneven if both directions are equally likely."""
    n = below + above
    tail = sum(math.comb(n, k) for k in range(min(below, above) + 1))
    return min(1.0, 2 * tail / 2 ** n)


def holm(probabilities):
    """Holm-adjusted probabilities in the given order. An untested comparison stays None but still counts."""
    order = sorted((p, index) for index, p in enumerate(probabilities) if p is not None)
    adjusted, previous = [None] * len(probabilities), 0.0
    for rank, (p, index) in enumerate(order):
        previous = max(previous, min(1.0, (len(probabilities) - rank) * p))
        adjusted[index] = previous
    return adjusted


def interval(values, name, family):
    """((low, high) at 95 %, the same widened for the family, problem)."""
    if len(values) < 2:
        return (None, None), (None, None), 'SMALL_SAMPLE'
    draws = RESAMPLES if len(values) <= LARGE_SAMPLE else LARGE_RESAMPLES
    result = bca(values, JavaRandom(seed(SEED, 'report', name[0], 0, 'bootstrap', name[1])), draws)
    if result['reason']:
        return (None, None), (None, None), 'ZERO_VARIANCE' if result['reason'] == 'ZERO_VARIANCE' else 'INTERVAL_UNDEFINED'
    # Python versions differ in the last digits of the normal distribution; 9 digits keep the report the same everywhere.
    plain, wide = (tuple(None if limit is None else float(f'{limit:.9g}')
                         for limit in (endpoint(result, alpha / 2), endpoint(result, 1 - alpha / 2)))
                   for alpha in (ALPHA, ALPHA / family))
    return plain, wide, 'INTERVAL_UNDEFINED' if None in (*plain, *wide) else None


def observations(hashes):
    """What counts as one independent workload, per replication: each draw, or all together if there is only one workload."""
    return [0] * len(hashes) if len(set(hashes)) == 1 else list(range(len(hashes)))


def compare(pairs, name, family, *, blocked=None, caution=None):
    """One comparison of [(workload, value, baseline value)]; `finish` adds the corrected test and the decision.

    `name` is (measure, method). `blocked` is a reason why the differences must not be summed up at all: then only the
    counts of replications, workloads and pairs are given. `caution` is a reason against a claim that is used only if all other rules hold.
    """
    groups = {}
    for workload, value, base in pairs:
        groups.setdefault(workload, []).append((value, base))
    differences, percents = [], []
    for values in groups.values():
        if any(value is None or base is None for value, base in values):
            continue
        absolute, percent = difference(average([value for value, _ in values]), average([base for _, base in values]))
        if percent is not None:
            differences.append(absolute)
            percents.append(percent)
    if percents and all(math.isclose(value, percents[0], rel_tol=1e-9) for value in percents):
        percents = percents[:1] * len(percents)     # rounding is not variation
    counts = {'replications': len(pairs), 'workloads': len(groups), 'pairs': len(percents)}
    if blocked:
        return {**counts, **dict.fromkeys(('lower', 'ties', 'higher', 'mean_difference', 'mean_percent', 'median_percent', 'effect_dz',
                'ci95_low_percent', 'ci95_high_percent', 'low_percent', 'high_percent', 'sign_test_p', 'sign_test_p_holm',
                'decision')), 'reason': blocked, 'caution': None}
    below, above = sum(value < 0 for value in percents), sum(value > 0 for value in percents)
    plain, wide, problem = interval(percents, name, family)
    spread = sd(percents)
    centre = average(percents)
    reason = (('NO_PAIRS' if not percents else None)
              or ('MISSING_PAIRS' if len(percents) < len(groups) else None)
              or ('ALL_EQUAL' if not below + above else None)
              or ('SAME_WORKLOAD' if len(groups) == 1 and len(pairs) > 1 else None)
              or ('SMALL_SAMPLE' if len(percents) < MIN_WORKLOADS else None) or problem)
    return {**counts, 'lower': below, 'ties': len(percents) - below - above, 'higher': above,
            'mean_difference': average(differences),
            'mean_percent': centre, 'median_percent': describe(percents)['median'],
            'effect_dz': mean(percents) / spread if spread else None, 'ci95_low_percent': plain[0], 'ci95_high_percent': plain[1],
            'low_percent': wide[0], 'high_percent': wide[1], 'sign_test_p': sign_test(below, above) if below + above else None,
            'sign_test_p_holm': None, 'decision': None, 'reason': reason, 'caution': caution}


def finish(comparisons):
    """Correct the sign tests of all comparisons together and decide each one."""
    for row, p in zip(comparisons, holm([row['sign_test_p'] for row in comparisons])):
        row['sign_test_p_holm'] = p
        if row['reason'] is None:
            centre = row['mean_percent']
            if row['low_percent'] <= 0 <= row['high_percent']:
                row['reason'] = 'INTERVAL_INCLUDES_ZERO'
            elif p > ALPHA or (row['lower'] > row['higher']) != (centre < 0):
                row['reason'] = 'SIGN_TEST'
            elif abs(centre) < MIN_EFFECT_PERCENT:
                row['reason'] = 'BELOW_PRACTICAL_SIZE'
            else:
                row['reason'] = row['caution'] or 'CLAIM_RULES_MET'
        row['decision'] = ('LOWER' if row['mean_percent'] < 0 else 'HIGHER') if row['reason'] == 'CLAIM_RULES_MET' else 'NO_CLAIM'
    return comparisons
