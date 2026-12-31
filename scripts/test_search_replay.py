"""Search replay contracts: Java's random numbers, real engine traces, tampering, and honest doubt."""
import hashlib
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import unittest
from unittest.mock import patch

import run_validation
import scenario_runner as runner
import scenario_validator as validator
import search_replay as replay
import test_scenario_validator as fixtures

SCORES = ('objective_score', 'predicted_power_w', 'predicted_reserved_peak_utilization', 'normalized_power',
          'normalized_utilization', 'best_objective_score', 'best_power_w')
WEIGHTED = {'kind': 'weighted', 'weights': {'power': 0.3, 'utilization': 0.7}}
OBJECTIVES = ({'kind': 'power'}, {'kind': 'utilization'}, WEIGHTED)


# A workload on which HO, GA and RandomRepair end without a placement under the power objective.
SCARCE_SEED = 300287


def scarce(objective):
    """Eleven hosts that only just hold 22 VMs: some searches never find a feasible placement."""
    config = runner.preset_config('order-sensitive')
    config.update(name='scarce', master_seed=SCARCE_SEED, objective=objective, algorithms=list(runner.SEARCH_ALGORITHMS),
                  optimizer={'population': 2, 'iterations': 1})
    config['hosts'][0]['count'], config['vms']['count'] = 11, 22
    return config


def mixed(objective):
    config = runner.preset_config('heterogeneous-hosts')
    config.update(algorithms=list(runner.SEARCH_ALGORITHMS), objective=objective, optimizer={'population': 6, 'iterations': 10})
    return config


def tiny(objective):
    config = runner.preset_config('provable-optimum')
    config.update(algorithms=list(runner.SEARCH_ALGORITHMS), objective=objective, replications=3)
    return config


def idle(objective):
    """Unused hosts stay on, which changes every rule's costs and the start of RuleStartHO."""
    config = mixed(objective)
    config.update(name='idle', unused_hosts='idle')
    return config


def listed(objective):
    config = runner.preset_config('known-answer-inventory')
    config.update(algorithms=list(runner.SEARCH_ALGORITHMS), objective=objective)
    config['hosts'][0]['count'] = 3
    return config


def shared(objective):
    """Hosts that have promised more cores than they have, and VMs larger than the smallest host."""
    config = mixed(objective)
    config.update(name='shared', replications=1, overcommit={'cpu': 1.45}, workload={**config['workload'], 'utilization': 0.92})
    config['hosts'] = [{**host, 'count': 1} for host in config['hosts']]
    config['vms'].update(count=16, pes=[1, 2, 10], mips_per_pe=[1000, 1400])
    return config


RUNS = {'shared': shared, 'scarce': scarce, 'mixed': mixed, 'tiny': tiny, 'idle': idle, 'listed': listed}
# SHA-256 over every scientific trace field and final placement of a real engine run (JDK 21, Linux x86-64).
ENGINE_DIGESTS = {
    ('shared', 'power'): '05c9197864bf7b351e046b506afa2200cc9b3f33fa057f94cab0fb81398cf11d',
    ('shared', 'utilization'): '86534f6c5b531c8f39e05c5ed259ee6760f5c1f3f082655351d58e26f2c64671',
    ('shared', 'weighted'): '57a27b9bdb134623e07e486c3e9e646d19600f472473780e0f1a9d80a701df93',
    ('scarce', 'power'): 'fc11b046d9715a21470bc00cd7e85bab74ddf34f02589cefce9f6d28f6f11500',
    ('scarce', 'utilization'): '7652e398d416d55dc2622a8f2e1e8a2943b785cb08fae8e08850ffb9c0976e02',
    ('scarce', 'weighted'): 'd2271d4368e4007489cfae93ed361d4fa01b79eef7861e7729fd49021f02c729',
    ('mixed', 'power'): '1febdcee9ceda4e369e075a4e656ee9f76825897634a58718c883ca781c4fd1e',
    ('mixed', 'utilization'): 'a6bc71c055907656cf324b7836c1afd0a18223e6dfd6d77aae1c978246830678',
    ('mixed', 'weighted'): '4f09af7a684d7238cec49017093bad9bf2520c7747244b66e76960582f105425',
    ('tiny', 'power'): '731d29141d5de1779090ca0fcd9e18b7097fca750590de486af905390e7eec18',
    ('tiny', 'utilization'): '2213210dab2dc4dd52def97fdb3c0be5f5eac1bfcefb54e72bc83cc03402f2e2',
    ('tiny', 'weighted'): 'f05532eb235289e7471906212a8797c07e83f5cc4cd8a5a8820d4a82ac10c5b5',
    ('idle', 'power'): 'b15a0b94bf5e617ca2eab9aaaeaffea885bb452335f720a522267ffa249d972e',
    ('idle', 'utilization'): '3974ea3c3bbf0b788f73af32f16ec7f25f12cedc05dff47b92bf794dd50666ba',
    ('idle', 'weighted'): '0560ccb848c1497f2f975d6b43f815a6cc82b3e127caa8b72c0abde9f2580a02',
    ('listed', 'power'): '849e18e4c7fd1b8670bcade07834c2a55e163d8af2782b64497e0cd0d91ec728',
    ('listed', 'utilization'): 'a1d161333896cc5a2380421d3ed02f098dc32ef9420c7c97f3214a25d957d07f',
    ('listed', 'weighted'): '2abd39722f96436cd89673009f090bcb7e8901ca9653d30771ca19b90e4d33b0'}


def digest(trace_rows, placements):
    """Platform-neutral digest: doubles by value, so Java and Python spellings agree."""
    result = hashlib.sha256()
    for row in trace_rows:
        fields = [str(row[key]) for key in ('evaluation', 'iteration', 'stage', 'candidate_index', 'feasible', 'accepted')]
        fields += ['' if row[key] in ('', None) else repr(float(row[key])) for key in SCORES]
        result.update((','.join(fields) + '\n').encode())
    result.update(json.dumps(placements).encode())
    return result.hexdigest()


def replayed(algorithm, resolved, spec, replication=0):
    """One search as (final plan, CSV-like rows), from its derived seed alone."""
    rows, best = [], [None, None]
    optimizer = resolved['optimizer']

    def record(evaluation, iteration, stage, member, dominant, candidate, finite, accepted):
        power, peak, normalized, objective = candidate.score or ('',) * 4
        if accepted and candidate.score:
            best[:] = [value if old is None else min(old, value) for old, value in zip(best, (objective, power))]
        rows.append({'evaluation': evaluation, 'iteration': iteration, 'stage': stage, 'candidate_index': member,
                     'feasible': str(candidate.plan is not None).lower(), 'objective_score': objective, 'predicted_power_w': power,
                     'predicted_reserved_peak_utilization': peak, 'normalized_power': normalized, 'normalized_utilization': peak,
                     'accepted': str(accepted).lower(), 'best_objective_score': '' if best[0] is None else best[0],
                     'best_power_w': '' if best[1] is None else best[1]})
    seed = fixtures.seed(resolved['master_seed'], 'scenario', resolved['name'], replication, 'optimizer', algorithm)
    final = replay.run(algorithm, optimizer['population'], optimizer['iterations'], runner.vm_count(resolved),
                       replay.SearchRandom(seed), replay.Placements(spec['inputs'], resolved['objective'], runner.unused_idle(resolved)), record)
    return final.plan, rows


class JavaRandomTest(unittest.TestCase):
    """Values printed by JDK 21.0.12 java.util.Random and StrictMath."""
    DRAWS = [
        (0, (0, 1, 1, 2, 5, 53, 251269761, 1283218719), (0.7815346320453048, 0.2527761665759859),
         (0.04149657813263134, 0.1772479500434377, -1.4441041919519002)),
        (-1, (0, 0, 0, 4, 4, 438, 894294477, 857465478), (0.8261659004768312, 0.8060372517968333),
         (1.6999200838250526, 0.4522041234427653, 0.1584891839707202)),
        (123456, (0, 1, 1, 0, 8, 983, 658072096, 157707804), (0.9562614341983872, 0.15720429137637015),
         (-0.8635971852821631, -0.4364945444132689, 0.7585090810984128)),
        (-(1 << 63), (0, 1, 1, 2, 5, 53, 251269761, 1283218719), (0.7815346320453048, 0.2527761665759859),
         (0.04149657813263134, 0.1772479500434377, -1.4441041919519002)),
        (-4962768465676381896, (0, 0, 1, 4, 3, 286, 163237836, 1947934295), (0.3386396863143959, 0.7575986759615795),
         (-0.2181423433186258, -0.31192126293237293, 1.2390424587989053))]
    LOGS = {2.2250738585072014E-308: -708.3964185322641, 1.0E-300: -690.7755278982137, 2.0 ** -104: -72.0873067782343,
            0.5: -0.6931471805599453, 0.7071067811865475: -0.34657359027997275, 0.7071067811865476: -0.3465735902799726,
            0.9999999: -1.0000000494736474E-7, 0.99999999: -1.0000000100247594E-8,
            0.9999999999999999: -1.1102230246251565E-16, 1.0: 0.0, 1.0000000000000002: 2.2204460492503128E-16,
            1.0000001: 9.999999505838704E-8, 1.4142135623730951: 0.3465735902799727, 2.0: 0.6931471805599453,
            math.e: 1.0, 1.0E10: 23.025850929940457, 1.0E300: 690.7755278982137}

    def test_every_draw_kind_matches_the_jdk(self):
        for seed, integers, doubles, gaussians in self.DRAWS:
            random = replay.SearchRandom(seed)
            with self.subTest(seed=seed):
                self.assertEqual(tuple(map(random.integer, (1, 2, 3, 5, 10, 1000, (1 << 30) + 1, (1 << 31) - 1))), integers)
                self.assertEqual((random.uniform(), random.uniform()), doubles)
                self.assertEqual((random.gaussian(), random.gaussian(), random.gaussian()), gaussians)

    def test_strict_log_and_many_gaussians_match_bit_for_bit(self):
        for value, expected in self.LOGS.items():
            with self.subTest(value=value): self.assertEqual(replay.java_log(value), expected)
        random, folded = replay.SearchRandom(987654321), 0
        for _ in range(20000):
            folded = (folded * 31 + struct.unpack('>Q', struct.pack('>d', random.gaussian()))[0]) % (1 << 64)
        self.assertEqual(folded, -4475973156577763639 % (1 << 64))


class EngineTraceTest(unittest.TestCase):
    def test_every_search_and_objective_reproduces_real_engine_runs(self):
        for name, make in RUNS.items():
            for objective in OBJECTIVES:
                resolved = runner.resolve_config(make(objective))
                rows, plans = [], []
                for replication in range(resolved['replications']):
                    spec = runner.generated_spec(resolved, replication)
                    for algorithm in runner.SEARCH_ALGORITHMS:
                        plan, trace = replayed(algorithm, resolved, spec, replication)
                        plans.append(plan)
                        rows.extend(trace)
                with self.subTest(run=name, objective=objective['kind']):
                    self.assertEqual(digest(rows, plans), ENGINE_DIGESTS[name, objective['kind']])
                    if name == 'scarce': self.assertIn(None, plans)

    def test_every_recorded_search_algorithm_has_a_replay(self):
        self.assertEqual(set(replay.SEARCHES), set(runner.SEARCH_ALGORITHMS))


class PlatformRangeTest(unittest.TestCase):
    """Another Java platform may round Math.pow, sin and cos differently; its genes must stay inside the ranges."""
    @staticmethod
    def genes(resolved, scale=1):
        found = []
        spec = runner.generated_spec(resolved, 0)
        seed = fixtures.seed(resolved['master_seed'], 'scenario', resolved['name'], 0, 'optimizer', 'HO')
        cosine = math.cos

        class Shifted:
            """The math module of a platform whose cosine is off by one unit in the last place."""
            def __getattr__(self, name): return getattr(math, name)
            def cos(self, value): return cosine(value) + (scale != 1) * math.ulp(cosine(value))
        levy = tuple(value * scale for value in replay.LEVY_SCALE)
        with patch.object(replay, 'math', Shifted()), patch.object(replay, 'LEVY_SCALE', levy):
            replay.run('HO', 10, 20, resolved['vms']['count'], replay.SearchRandom(seed),
                       replay.Placements(spec['inputs'], resolved['objective']),
                       lambda *row: found.append(row[5]))
        return found

    def test_other_last_bits_stay_in_range_and_keep_every_placement(self):
        differing = 0
        for objective in OBJECTIVES:
            resolved = runner.resolve_config(mixed(objective))
            here, there = self.genes(resolved), self.genes(resolved, 1 + 2 ** -52)
            self.assertEqual([candidate.plan for candidate in here], [candidate.plan for candidate in there])
            for candidate, other in zip(here, there):
                for low, gene, high, elsewhere in zip(candidate.low, candidate.genes, candidate.high, other.genes):
                    self.assertTrue(low <= gene <= high and low <= elsewhere <= high)
                    differing += gene != elsewhere
        self.assertGreater(differing, 0)

    def test_a_search_without_ranges_keeps_the_same_genes_and_goes_on(self):
        resolved = runner.resolve_config(mixed({'kind': 'power'}))
        placements = replay.Placements(runner.generated_spec(resolved, 0)['inputs'], resolved['objective'])

        def genes(**options):
            found = []
            replay.run('HO', 10, 20, resolved['vms']['count'], replay.SearchRandom(5), placements,
                       lambda *row: found.append((row[5].genes, row[5].plan)), **options)
            return found
        expected = genes()
        with patch.object(replay, 'ULPS', 1 << 40):
            with self.assertRaises(replay.Inconclusive): genes()
            self.assertEqual(expected, genes(ranges=False))

    def test_a_range_across_a_host_boundary_or_a_tie_is_never_guessed(self):
        inputs = runner.generated_spec(runner.resolve_config(runner.preset_config('known-answer-feasible')), 0)['inputs']
        placements = replay.Placements(inputs, {'kind': 'power', 'weights': {'power': 1.0, 'utilization': 0.0}})
        below = math.nextafter(0.5, 0)
        self.assertEqual((placements.place([below, 0.5], [below, 0.5]), placements.place([0.6, 0.0], [0.7, 0.1])), ([0, 1], [1, 0]))
        with self.assertRaises(replay.Inconclusive): placements.place([below, 0.0], [0.5, 0.0])
        candidate = lambda low, high, creation: replay.Candidate(low, low, high, [0, 0], (1.0, 1.0, 1.0, 1.0), creation)
        exact, wide, apart = candidate([0.5], [0.5], 1), candidate([0.4], [0.6], 2), candidate([0.7], [0.8], 3)
        self.assertTrue(replay.before(exact, candidate([0.5], [0.5], 2)) and replay.before(wide, apart))
        with self.assertRaises(replay.Inconclusive): replay.before(exact, wide)


class ReplayedRunTest(unittest.TestCase):
    """A complete run whose traces come from the searches themselves."""
    def setUp(self):
        self.fixture = fixtures.ScenarioValidatorTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.build('order-sensitive', replayed=replayed)
        self.directory = self.fixture.directory

    def rewrite_rejected(self, algorithm):
        """Raise one losing candidate's power and everything derived from it, then rehash the run."""
        normalizer = self.fixture.resolved['objective']['normalization']['power_max_w_sum']

        def change(rows):
            column = rows[0].index
            # The last candidate that never became an incumbent: a rejected one, or a child of the final generation.
            row = [row for row in rows[1:] if row[column('algorithm')] == algorithm and row[column('feasible')] == 'true'
                   and (row[column('accepted')] == 'false' or row[column('stage')] == 'CHILD')][-1]
            power = float(row[column('predicted_power_w')]) + 1
            row[column('predicted_power_w')] = repr(power)
            row[column('normalized_power')] = row[column('objective_score')] = repr(power / normalizer)
        self.fixture.mutate_csv('raw/evaluations.csv', change)

    def test_a_replayed_run_says_so(self):
        self.assertRegex(validator.validate(self.directory, replay=True), r'^REPLAYED: all 5 searches \(650 evaluations\)')
        with patch.object(replay, 'STEP_LIMIT', 50_000_000):
            self.assertRegex(validator.validate(self.directory), '^REPLAYED: ')

    def test_a_rehashed_losing_candidate_passes_every_other_check_but_not_the_replay(self):
        for algorithm in runner.SEARCH_ALGORITHMS:
            self.fixture.build('order-sensitive', replayed=replayed)
            self.rewrite_rejected(algorithm)
            with self.subTest(algorithm=algorithm):
                self.assertRegex(validator.validate(self.directory), '^CHECKED, NOT REPLAYED')
                with self.assertRaisesRegex(ValueError, f'{algorithm} in replication 0 evaluation .* not produced by its recorded seed'):
                    validator.validate(self.directory, replay=True)

    def test_an_equivalent_final_placement_is_not_the_searched_one(self):
        # Both hosts are identical, so swapping them keeps every recorded metric.
        def swap(rows):
            for row in rows[1:]:
                if row[5] == 'GA': row[-1] = str(1 - int(row[-1]))
        self.fixture.mutate_csv('raw/placements.csv', swap)
        self.assertRegex(validator.validate(self.directory), '^CHECKED, NOT REPLAYED')
        with self.assertRaisesRegex(ValueError, 'GA in replication 0 did not end with the placement'):
            validator.validate(self.directory, replay=True)

    def test_an_open_search_is_reported_and_the_others_are_still_replayed(self):
        def undecided(search):
            search.initial()
            raise replay.Inconclusive('a last bit decides')
        with patch.dict(replay.SEARCHES, HO=undecided):
            status = validator.validate(self.directory, replay=True)
            self.assertRegex(status, '^CHECKED, NOT FULLY REPLAYED: 4 of 5 .*HO in replication 0 from evaluation 11 .a last bit decides')
            self.rewrite_rejected('RandomRepair')
            with self.assertRaisesRegex(ValueError, 'RandomRepair'): validator.validate(self.directory, replay=True)
        self.fixture.build('order-sensitive', replayed=replayed)
        with patch.dict(replay.SEARCHES):
            del replay.SEARCHES['GA']
            self.assertRegex(validator.validate(self.directory, replay=True), 'NOT FULLY REPLAYED: 4 of 5 .*GA.*no replay exists')

    def test_the_rows_of_an_overloaded_placement_belong_to_no_search(self):
        self.fixture.build({**fixtures.ScenarioValidatorTest.EXAMPLE, **fixtures.ScenarioValidatorTest.CROWDED, 'algorithms': ['GA', 'Given'], 'optimizer': {'population': 2, 'iterations': 1}},
                           replayed=replayed, given=b'vm_id,host_id\n' + b''.join(b'%d,0\n' % vm for vm in range(7)))
        self.assertRegex(validator.validate(self.directory, replay=True), '^REPLAYED: all 1 searches')

        def given_first(rows):      # As in a second replication, where searches follow it.
            rows[1:] = sorted(rows[1:], key=lambda row: row[5] != 'Given')
        for file in ('raw/cases.csv', 'raw/placements.csv'):
            self.fixture.mutate_csv(file, given_first)
        self.assertRegex(replay.replay_run(self.directory, self.fixture.resolved, True), '^REPLAYED: all 1 searches')

    def test_the_status_reaches_the_command_line_and_the_validation_result(self):
        logs = Path(self.fixture.temp.name) / 'logs'

        class Control:
            def run(self, command, log, stage, **kwargs):
                self.command = command
                with log.open('wb') as output:
                    return subprocess.run(command, stdout=output, stderr=subprocess.STDOUT, cwd=kwargs['cwd']).returncode
        control = Control()
        result = run_validation.validate_existing(self.directory, control, logs, True)
        self.assertEqual((control.command[0], control.command[-1]), (sys.executable, '--replay'))
        self.assertRegex(result['limitations'], '^REPLAYED: all 5 searches')
        text = (logs / 'validation-1.log').read_text()
        self.assertTrue(text.startswith('VALID static_scenario scenario_schema_version=3; REPLAYED: '))
        self.assertNotIn(validator.EVIDENCE_LIMIT, text)
        (logs / 'other.log').write_text('VALID\n')
        with self.assertRaisesRegex(ValueError, 'replay status'): runner.replay_status(logs / 'other.log')


if __name__ == '__main__':
    unittest.main()
