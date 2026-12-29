#!/usr/bin/env python3
"""Independent stdlib equation/placement oracle; fixed draw tape, no Java invocation.

Run without arguments for reference self-checks; pass JUnit JSON to compare every
objective call and final population best. Java fitness is never reference truth.
The searches themselves live in search_replay, which validation also runs on real
seeds; this file supplies fixed draws and its own feasibility, power and repair.
"""
import itertools
import json
import math
import sys

import search_replay

GAUSSIANS = (0, -1.25, .5, 0, 2, -.75, 1.5, -2, .25)


class Tape:
    def __init__(self, offset):
        self.u_index = self.g_index = 0
        self.offset = offset

    def uniform(self):
        result = ((37 * self.u_index + 11 + self.offset) % 101) / 101
        self.u_index += 1
        return result

    def integer(self, limit):
        return int(limit * self.uniform())

    def gaussian(self):
        result = GAUSSIANS[self.g_index % len(GAUSSIANS)]
        self.g_index += 1
        return result


# Fixture hosts: capacity in VM units, idle power, full power. Each VM is
# 1 PE/3000MIPS/10 RAM/10 BW/10 disk, so all cumulative constraints agree here.
HOSTS = ((2, 175, 250), (4, 175, 250), (4, 210, 300))


def feasible(mapping):
    return all(mapping.count(h) <= host[0] for h, host in enumerate(HOSTS))


def power(mapping):
    return sum(idle + (full - idle) * mapping.count(h) / pes
               for h, (pes, idle, full) in enumerate(HOSTS) if h in mapping)


def repair(genes, choose=None):
    """choose(count) replaces the cheapest-host fallback by an index into the feasible hosts."""
    if not all(map(math.isfinite, genes)):
        return None
    mapping = []
    for gene in genes:
        decoded = min(2, math.floor(min(1, max(0, gene)) * 3))
        choices = [h for h in range(3) if feasible(mapping + [h])]
        if not choices:
            return None
        if decoded in choices:
            selected = decoded
        elif choose is not None:
            selected = choices[choose(len(choices))]
        else:
            selected = min(choices, key=lambda h: (power(mapping + [h]) - power(mapping), h))
        mapping.append(selected)
    return mapping


def defense_equation(predator, incumbent, levy, f, c, d, g, noise=None):
    distances = [abs(a-b) for a, b in zip(predator, incumbent)]
    divisor = c-d*math.cos(2*math.pi*g)
    factor = f/divisor if divisor != 0 else math.copysign(math.inf, divisor)
    reciprocal_divisors = distances if noise is None else [2*a+b for a, b in zip(distances, noise)]
    return [jump*p + factor*(1/(distance or sys.float_info.min))
            for jump, p, distance in zip(levy, predator, reciprocal_divisors)]


def rule_members():
    """FirstFit, BestFit, Greedy and GreedyDecreasing on the fixture as genes; None where a rule repeats an earlier one."""
    rules = (lambda mapping, h: h,
             lambda mapping, h: ((HOSTS[h][0] - mapping.count(h) - 1) / HOSTS[h][0], h),
             lambda mapping, h: (power(mapping + [h]) - power(mapping), h))
    placements = []
    for cost in (*rules, rules[2]):  # Equal VMs: largest first is VM id order, so both greedy rules agree here.
        mapping = []
        for _ in range(4):
            mapping.append(min((h for h in range(3) if feasible(mapping + [h])), key=lambda h: cost(mapping, h)))
        placements.append(None if mapping in placements else mapping)
    return [mapping and [(h + .5) / 3 for h in mapping] for mapping in placements]


class Fixture:
    """Placement model of the fixture hosts, in the form the shared searches expect."""
    by_power = True
    hosts = HOSTS

    def place(self, low, high, choose=None):
        assert low is high or repair(low) == repair(high), 'Fixture genes must decode the same on every platform'
        return repair(low, choose)

    def score(self, plan):
        return power(plan), None, None, power(plan)

    def rule_starts(self):
        return rule_members()


def reference(algorithm, n, iterations, offset):
    tape, rows, coverage = Tape(offset), [], set()

    def record(evaluation, iteration, stage, member, dominant, candidate, finite, accepted):
        assert not finite or all(low <= gene <= high for low, gene, high in zip(candidate.low, candidate.genes, candidate.high))
        rows.append(dict(evaluation=evaluation, iteration=iteration, phase=stage, member=member, dominant=dominant,
                         genes=candidate.genes if finite else None, plan=candidate.plan,
                         watts=None if candidate.plan is None else candidate.power, accepted=accepted))

    best = search_replay.run(algorithm, n, iterations, 4, tape, Fixture(), record, coverage.add)
    coverage.update((row['phase'], row['accepted']) for row in rows)
    return rows, best, (tape.u_index, tape.g_index), coverage


def compare(actual, expected, location='root'):
    if isinstance(expected, dict):
        assert actual.keys() == expected.keys(), (location, actual.keys(), expected.keys())
        for k in expected:
            compare(actual[k], expected[k], location+'.'+k)
    elif isinstance(expected, list):
        assert len(actual) == len(expected), location
        for i, (a, b) in enumerate(zip(actual, expected)):
            compare(a, b, location+f'[{i}]')
    elif isinstance(expected, float):
        assert math.isclose(actual, expected, rel_tol=2e-13, abs_tol=2e-13), (location, actual, expected)
    else:
        assert actual == expected, (location, actual, expected)


def seeded(fixture):
    """Real engine searches: everything recorded must match exactly, and genes must lie in their declared ranges."""
    evaluations = differing = 0
    for search in fixture['searches']:
        rows = iter(search['trace'])

        def check(evaluation, iteration, stage, member, dominant, candidate, finite, accepted):
            nonlocal evaluations, differing
            row = next(rows)
            assert row[:6] == [evaluation, iteration, stage, member, dominant, accepted], (search['algorithm'], row[:6])
            assert row[7] == candidate.plan and (row[8] and tuple(row[8])) == candidate.score, (search['algorithm'], evaluation)
            assert (row[6] is not None) == finite
            for low, gene, high, actual in zip(candidate.low, candidate.genes, candidate.high, row[6] or ()):
                assert low <= actual <= high, (search['algorithm'], evaluation, low, actual, high)
                differing += actual != gene
            evaluations += 1

        best = search_replay.run(search['algorithm'], search['n'], search['t'], len(fixture['inputs']['vms']),
                                 search_replay.SearchRandom(search['seed']),
                                 search_replay.Placements(fixture['inputs'], search['objective']), check)
        assert next(rows, None) is None and search['best'] == (-1 if best.plan is None else best.creation)
    return (f'{len(fixture["searches"])} seeded searches, {evaluations} evaluations PASS; '
            f'{differing} genes differ from this Python in their last bits')


def self_check():
    mappings = [list(m) for m in itertools.product(range(3), repeat=4)]
    valid = [m for m in mappings if feasible(m)]
    assert len(valid) == 72
    assert min(map(power, valid)) == 250
    for mapping in mappings:
        repaired = repair([(h+.5)/3 for h in mapping])
        assert repaired in valid
        if feasible(mapping):
            assert mapping == repaired
    assert repair([float('nan'), 0, 0, 0]) is None
    assert repair([-1, 1, 2, 0]) == [0, 2, 2, 0]
    assert repair([0, 0, 0, 0]) == [0, 0, 1, 1]
    assert repair([0]*11) is None
    # Zero reciprocal denominator is finite with factor -2, invalid on overflow;
    # zero scalar denominator has no epsilon and produces IEEE nonfinite output.
    assert math.isfinite(defense_equation([0], [0], [1], 2, 1, 2, 0, [0])[0])
    assert not math.isfinite(defense_equation([0], [0], [1], 4, 1.5, 2, 0, [0])[0])
    g = 2*(5/12)-1
    assert not math.isfinite(defense_equation([.5], [0], [1], 2, 2*math.cos(2*math.pi*g), 2, g)[0])
    # The shared searches must agree with the plain equation, and must not guess where a last bit decides.
    beta = 1.5
    sigma = (math.gamma(1+beta)*math.sin(math.pi*beta/2)/(math.gamma((1+beta)/2)*beta*2**((beta-1)/2)))**(1/beta)
    assert math.isclose(search_replay.LEVY_SCALE[0], .05*sigma, rel_tol=1e-15)
    still = search_replay.Candidate([0.0], [0.0], [0.0], None, None, 0)
    assert all(map(math.isfinite, sum(search_replay.defense([0.0], still, [(1, 1)], 2, 1, 2, 0, [0.0]), [])))
    assert not any(map(math.isfinite, sum(search_replay.defense([0.0], still, [(1, 1)], 4, 1.5, 2, 0, [0.0]), [])))
    try:
        search_replay.defense([.5], still, [(1, 1)], 2, 2*math.cos(2*math.pi*g), 2, g)
        raise AssertionError('A divisor of zero must stay open')
    except search_replay.Inconclusive:
        pass
    for noise in (None, [.25]):
        genes, low, high = search_replay.defense([.5], still, [(-1.5, .7)], 3, 1.25, 2.5, .3, noise)
        expected = defense_equation([.5], [0], [.05*sigma*-1.5/.7**(1/beta)], 3, 1.25, 2.5, .3, noise)
        assert low[0] < genes[0] < high[0] and math.isclose(genes[0], expected[0], rel_tol=1e-15)
    assert repair([0, 0, 0, 0], lambda count: count-1) == [0, 0, 2, 2]
    coverage = set()
    for algo in ('HO', 'GA', 'RandomSearch', 'RandomRepair', 'RuleStartHO'):
        for offset in (0, 17, 49):
            rows, best, _, covered = reference(algo, 4, 4, offset)
            coverage.update(covered)
            assert best.plan in valid and best.power >= 250
            assert not any(r['accepted'] for r in rows if r['phase'] == 'PREDATOR')
            assert algo == 'RuleStartHO' or 'repeat' not in covered
            if algo == 'RuleStartHO':
                assert (rows[0]['plan'], rows[2]['plan']) == ([0, 0, 1, 1], [1, 1, 1, 1]) and best.power == 250
    required = {'warm', 'cool-near', 'cool-restart', 'gaussian-redraw', 'repeat',
                ('predator-better', True), ('predator-better', False)}
    required.update(('h', k) for k in range(5))
    required.update(('escape', k) for k in range(3))
    required.update((phase, acceptance) for phase in ('RIVER_MALE', 'RIVER_FEMALE', 'DEFENSE', 'ESCAPE')
                    for acceptance in (True, False))
    assert required <= coverage, required - coverage
    print('Independent equations, repair, exhaustive 81 mappings (72 feasible): PASS')


if __name__ == '__main__':
    self_check()
    for path in sys.argv[1:]:
        with open(path, encoding='utf-8') as stream:
            fixture = json.load(stream)
        if 'searches' in fixture:
            print(f'{path}: {seeded(fixture)}')
            continue
        rows, best, counts, _ = reference(fixture['algorithm'], fixture['n'], fixture['t'], fixture['offset'])
        compare(fixture['trace'], rows)
        compare(fixture['best'], dict(genes=best.genes, plan=best.plan, watts=best.power, creation=best.creation))
        assert fixture['draws'] == list(counts), (fixture['draws'], counts)
        print(f'{path}: {len(rows)} complete evaluation rows, best and draw counts PASS')
