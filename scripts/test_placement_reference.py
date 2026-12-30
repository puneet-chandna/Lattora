"""Independent references: declared constructive rules, proven optimums and honest unknowns."""
from contextlib import redirect_stderr, redirect_stdout
import io
from itertools import product
import random
import tempfile
import unittest

import placement_comparison as comparison
import placement_reference as reference
import scenario_runner as runner

POWER = {'kind': 'power', 'weights': {'power': 1.0, 'utilization': 0.0}}
WEIGHTED = {'kind': 'weighted', 'weights': {'power': 0.4, 'utilization': 0.6}}
UTILIZATION = {'kind': 'utilization', 'weights': {'power': 0.0, 'utilization': 1.0}}


def host(index, pes=4, mips=1000, ram=100, idle=100, top=200):
    return {'id': index, 'pes': pes, 'mipsPerPe': mips, 'ramMiB': ram, 'bwMbps': 100, 'storageMiB': 100, 'idleW': idle, 'maxW': top}


def vm(index, pes=1, mips=1000, ram=10):
    return {'id': index, 'pes': pes, 'mipsPerPe': mips, 'ramMiB': ram, 'bwMbps': 1, 'storageMiB': 1}


def preset(name, replication=0):
    resolved = runner.resolve_config(runner.preset_config(name))
    return runner.generated_spec(resolved, replication)['inputs'], resolved['objective']


def brute_force(inputs, objective, unused_idle=False):
    """The declared formula in plain floats over every assignment; shares no code with the reference."""
    hosts, vms = inputs['hosts'], inputs['vms']
    ceiling, best = sum(h['maxW'] for h in hosts), None
    for plan in product(range(len(hosts)), repeat=len(vms)):
        watts = peak = 0.0
        for h in hosts:
            mine = [v for v, target in zip(vms, plan) if target == h['id']]
            if (any(v['mipsPerPe'] > h['mipsPerPe'] for v in mine) or sum(v['pes'] for v in mine) > h['pes']
                    or sum(v['ramMiB'] for v in mine) > h['ramMiB']):
                break
            load = sum(v['pes'] * v['mipsPerPe'] for v in mine) / (h['pes'] * h['mipsPerPe'])
            peak = max(peak, load)
            watts += (h['idleW'] + (h['maxW'] - h['idleW']) * load) if mine or unused_idle else 0
        else:
            score = objective['weights']['power'] * watts / ceiling + objective['weights']['utilization'] * peak
            best = score if best is None else min(best, score)
    return best


class ConstructiveRules(unittest.TestCase):
    def test_rules_choose_the_hosts_worked_out_by_hand(self):
        # Host 0 is large and costly, host 1 small and cheap. BestFit wants the tightest host, Greedy the fewest watts.
        inputs = {'hosts': [host(0, pes=8), host(1, pes=2, ram=100, idle=10, top=20)], 'vms': [vm(0), vm(1), vm(2, pes=2)]}
        for rule, expected in [('FirstFit', [0, 0, 0]), ('BestFit', [1, 1, 0]), ('Greedy', [1, 1, 0]),
                               ('GreedyDecreasing', [0, 0, 1])]:
            with self.subTest(rule=rule):
                self.assertEqual(reference.constructive_placement(rule, inputs, POWER), expected)

    def test_decreasing_order_uses_mips_then_ram_then_id(self):
        # Two 100 MiB hosts: ids 0 and 1 are the smallest, so in id order they block the 60 MiB VMs.
        inputs = {'hosts': [host(0), host(1)], 'vms': [vm(0, ram=40), vm(1, ram=40), vm(2, ram=60), vm(3, ram=60)]}
        self.assertIsNone(reference.constructive_placement('Greedy', inputs, POWER))
        self.assertEqual(reference.constructive_placement('GreedyDecreasing', inputs, POWER), [0, 1, 0, 1])

    def test_an_unknown_rule_is_not_taken_for_another_one(self):
        for name in ('Given', 'HO', 'greedy'):
            with self.subTest(rule=name), self.assertRaisesRegex(ValueError, f'No independent check for the rule {name}'):
                reference.constructive_placement(name, {'hosts': [host(0)], 'vms': []}, POWER)

    def test_order_sensitive_preset_separates_the_orders(self):
        inputs, objective = preset('order-sensitive')
        self.assertEqual([v['ramMiB'] for v in inputs['vms']], [4096, 4096, 6144, 6144])
        placed = {rule for rule in reference.CONSTRUCTIVE if reference.constructive_placement(rule, inputs, objective)}
        self.assertEqual(placed, {'GreedyDecreasing'})


class ProvenOptimums(unittest.TestCase):
    def test_idle_unused_hosts_change_the_score_and_can_change_the_best_host(self):
        # tradeoff: the 10-20 W host is full and the 100-200 W host is unused, so idling adds its 100 W.
        inputs, objective = preset('known-answer-tradeoff')
        for unused_idle, watts in ((False, 20), (True, 120)):
            result, _ = reference.optimum(inputs, objective, unused_idle=unused_idle)
            self.assertEqual((result['status'], result['placement'], result['objective_score']), ('PROVEN', [0, 0], watts / 220))
        # Host 0 costs 60 W to open and 10 W to load fully, host 1 costs 10 W and 40 W. Off: host 1, 10+40*0.25 = 20 W.
        # Idle: both already draw 70 W, so host 0 is best at 70+10*0.25 = 72.5 W. Greedy sees the same change.
        inputs = {'hosts': [host(0, idle=60, top=70), host(1, idle=10, top=50)], 'vms': [vm(0)]}
        for unused_idle, plan, watts in ((False, [1], 20), (True, [0], 72.5)):
            result, _ = reference.optimum(inputs, POWER, unused_idle=unused_idle)
            self.assertEqual((result['placement'], result['objective_score']), (plan, watts / 120))
            self.assertEqual(reference.constructive_placement('Greedy', inputs, POWER, unused_idle), plan)

    def test_known_answer_fixtures(self):
        # tight: both hosts full, 400 of 400 W. feasible: one host opened at half load. tradeoff: the 20 W host.
        for name, score, status in [('known-answer-tight', 1.0, 'PROVEN'), ('known-answer-tradeoff', 20 / 220, 'PROVEN'),
                                    ('known-answer-inventory', 26 / 31, 'PROVEN'), ('known-answer-infeasible', None, 'INFEASIBLE')]:
            with self.subTest(preset=name):
                inputs, objective = preset(name)
                result, _ = reference.optimum(inputs, objective)
                self.assertEqual((result['status'], result['objective_score']), (status, score))
        for name in ('known-answer-feasible', 'order-sensitive'):
            with self.subTest(preset=name):
                inputs, objective = preset(name)
                result, _ = reference.optimum(inputs, objective)
                self.assertEqual(result['proof'], 'branch_and_bound+enumeration')
                self.assertAlmostEqual(result['objective_score'], brute_force(inputs, objective), places=12)

    def test_random_small_instances_match_independent_enumeration(self):
        draw, proven = random.Random(19), 0
        for _ in range(150):
            hosts = [host(i, draw.choice((2, 4, 8)), draw.choice((1000, 2000)), draw.choice((40, 80)),
                          idle := draw.choice((0, 10, 100)), idle + draw.choice((10, 100))) for i in range(draw.randint(1, 3))]
            vms = [vm(i, draw.choice((1, 2)), draw.choice((500, 1000, 2000)), draw.choice((10, 20, 40)))
                   for i in range(draw.randint(1, 5))]
            inputs = {'hosts': hosts, 'vms': vms}
            for objective, unused_idle in product((POWER, WEIGHTED, UTILIZATION), (False, True)):
                result, model = reference.optimum(inputs, objective, unused_idle=unused_idle)
                expected = brute_force(inputs, objective, unused_idle)
                if expected is None:
                    self.assertEqual(result['status'], 'INFEASIBLE')
                    continue
                proven += 1
                self.assertEqual(result['status'], 'PROVEN')
                self.assertAlmostEqual(result['objective_score'], expected, places=12)
                self.assertEqual(model.scaled(result['placement']), result['scaled'])
                for rule in reference.CONSTRUCTIVE:
                    plan = reference.constructive_placement(rule, inputs, objective, unused_idle)
                    if plan is not None:
                        self.assertGreaterEqual(model.scaled(plan), result['scaled'])
        self.assertGreater(proven, 100)

    def test_a_limit_or_a_large_instance_is_unknown_never_an_optimum(self):
        inputs, objective = preset('provable-optimum')
        limited, _ = reference.optimum(inputs, objective, state_limit=2)
        large = {'hosts': [host(i) for i in range(201)], 'vms': [vm(i) for i in range(100)]}
        for result in (limited, reference.optimum(large, POWER)[0]):
            self.assertEqual(result['status'], 'UNKNOWN')
            self.assertEqual([result[key] for key in ('proof', 'placement', 'scaled', 'objective_score')], [None] * 4)
        proven, _ = reference.optimum(inputs, objective)
        self.assertLessEqual(limited['lower_bound'], proven['objective_score'])


class CompareCommand(unittest.TestCase):
    def test_rejects_other_directories_and_limits(self):
        with tempfile.TemporaryDirectory() as empty:
            with self.assertRaises((OSError, ValueError)):
                comparison.main([empty])
            for limit in ('0', '-1', 'many', '10000001'):
                with self.subTest(limit=limit), redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()), \
                        self.assertRaises(SystemExit):
                    comparison.main([empty, '--state-limit', limit])


if __name__ == '__main__':
    unittest.main()
