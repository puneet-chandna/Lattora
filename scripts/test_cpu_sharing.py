"""CPU overcommit: its limits, its messages and what the placements cost. CpuSharingTest gives the same cases to the engine."""
from itertools import product
import json
from random import Random
import re
import unittest

import cpu_sharing
import placement_file
import placement_reference as reference
import scenario_runner as runner
import scenario_validator as validator

CASES = json.loads((runner.ROOT/'src/test/resources/overcommit.json').read_text(encoding='utf-8'))
POWER = {'kind': 'power', 'weights': {'power': 1.0, 'utilization': 0.0}}


def resolve(case, config=CASES['config']):
    """The numbers go in as text, so that every way to write them is tested."""
    config = json.loads(json.dumps(config))
    config.update({key: case[key] for key in ('hosts', 'vms') if key in case})
    if 'mips_per_pe' in case:
        config['vms'][0]['mips_per_pe'] = case['mips_per_pe']
    if 'length_seconds' in case:        # The VMs are drawn.
        config['workload']['length_seconds'] = case['length_seconds']
    config['workload']['utilization'], config['overcommit'] = 'UTILIZATION', 'OVERCOMMIT'
    text = json.dumps(config).replace('"UTILIZATION"', case['utilization']).replace('"OVERCOMMIT"', case['overcommit'])
    return runner.resolve_config(runner.parse_request(text.encode()))


class CpuSharing(unittest.TestCase):
    def test_good_values_and_their_record(self):
        plain = runner.resolve_config(CASES['config'])
        for case in CASES['good']:
            with self.subTest(case):
                found = resolve(case)
                cpu = runner.cpu_of(found)
                self.assertEqual(cpu and list(cpu.values()), case['cpu'])
                if case['cpu'] is None:
                    self.assertEqual(json.dumps(found), json.dumps(plain))
                self.assertEqual('overcommit' in found, bool(cpu) and case['cpu'][0] > 100)

    def test_wrong_values(self):
        for case in CASES['wrong']:
            with self.subTest(case), self.assertRaises(runner.ConfigError) as caught:
                resolve(case)
            self.assertEqual(str(caught.exception), case['error'])

    def test_the_used_speed_is_rounded_up(self):
        """Every use works with every speed, and what a VM uses is never too low and never above what it was promised."""
        for speed, use, used in CASES['speeds']:
            self.assertEqual(used, cpu_sharing.needed_speed(speed, cpu_sharing.of(100, use)), (speed, use))
        for speed in range(8, 4001, 8):
            for use in range(1, 101):
                used = cpu_sharing.needed_speed(speed, cpu_sharing.of(100, use))
                self.assertTrue(used % 8 == 0 and used <= speed and 0 <= 100 * used - speed * use < 800, (speed, use))

    def test_the_largest_numbers(self):
        for case in CASES['largest']:
            resolved = resolve(case)
            inputs, objective = runner.generated_spec(resolved, 0)['inputs'], resolved['objective']
            self.assertEqual((case['needed_mips'], case['allowed_pes'], case['length_mi']), (cpu_sharing.demand(inputs['vms'][0], inputs['cpu'])[1],
                             cpu_sharing.allowed_cores(inputs['hosts'][0], inputs['cpu']), inputs['cloudlets'][0]['lengthMi']))
            self.assertEqual('CONSTRUCTIBLE', runner.feasibilities(resolved)[0]['kind'])
            self.assertEqual(case['power_w'], validator.placement_metrics(runner.generated_spec(resolved, 0), [0], objective)['power'])

    def test_greedy_counts_the_cpu_that_the_vms_use(self):
        for case in CASES['greedy']:
            spec = runner.generated_spec(resolve(case), 0)
            for rule in ('Greedy', 'GreedyDecreasing'):
                self.assertEqual(case['place'], reference.constructive_placement(rule, spec['inputs'], POWER))
            self.assertEqual(case['power_w'], validator.placement_metrics(spec, case['place'], POWER)['power'])

    def test_a_part_of_a_core_is_never_promised(self):
        for cores, percent, allowed in CASES['allowed']:
            self.assertEqual(cpu_sharing.allowed_cores({'pes': cores}, cpu_sharing.of(percent, 50)), allowed, (cores, percent))

    def test_what_is_proven_before_a_run(self):
        for case in CASES['feasibility']:
            found = runner.feasibilities(resolve(case))
            self.assertEqual(found, [{'replication': 0, **{key: case[key] for key in ('kind', 'reason', 'witness')}}])

    def test_known_answers(self):
        for case in CASES['known']:
            with self.subTest(case):
                spec = runner.generated_spec(resolve(case), 0)
                best, _ = reference.optimum(spec['inputs'], POWER)
                self.assertEqual(best['status'], 'PROVEN')
                for placement in (best['placement'], *(reference.constructive_placement(rule, spec['inputs'], POWER) for rule in reference.CONSTRUCTIVE)):
                    found = validator.placement_metrics(spec, placement, POWER)
                    self.assertAlmostEqual(found['power'], case['power_w'], 9)
                    self.assertAlmostEqual(found['energy'], case['energy_j'], 6)
                    self.assertEqual(len(set(placement)), case['hosts_in_use'])

    def test_the_proven_optimum_is_the_best_of_all_placements(self):
        """Every placement of small random cases, with the two rules for the CPU written once more and in exact numbers."""
        random, placeable, overcommitted = Random(20261231), 0, 0
        for _ in range(150):
            ratio, use = random.choice((100, 115, 133, 150, 200, 275, 400, 1600)), random.choice((10, 25, 40, 50, 65, 80, 100))
            config = json.loads(json.dumps(CASES['config'])) | {'algorithms': ['FirstFit'], 'overcommit': {'cpu': ratio / 100}, 'workload': {'utilization': use / 100, 'release_seconds': 0.0}}
            del config['optimizer']
            config['hosts'] = [{'count': 1, 'pes': random.randint(1, 8), 'mips_per_pe': random.choice((800, 1600, 2400)), 'ram_mib': random.randint(4, 12), 'bw_mbps': 100, 'storage_mib': 100,
                                'idle_w': (idle := random.randint(1, 90)), 'max_w': idle + random.randint(0, 90)} for _ in range(3)]
            largest, fastest = (max(host[key] for host in config['hosts']) for key in ('pes', 'mips_per_pe'))
            config['vms'] = [{'pes': random.randint(1, largest), 'mips_per_pe': random.choice([speed for speed in (800, 1600, 2400) if speed <= fastest]), 'ram_mib': random.randint(1, 4), 'bw_mbps': 1,
                              'storage_mib': 1, 'length_seconds': random.randint(1, 60)} for _ in range(5)]
            idle, kind = random.random() < .3, random.choice((POWER, {'kind': 'weighted', 'weights': {'power': 0.5, 'utilization': 0.5}}))
            spec = runner.generated_spec(runner.resolve_config(config), 0)
            best = None
            for places in product(range(3), repeat=5):
                watts = peak = 0
                for index, host in enumerate(config['hosts']):
                    own = [vm for vm, place in zip(config['vms'], places) if place == index]
                    used = sum(vm['pes'] * vm['mips_per_pe'] * use for vm in own) / (100 * host['pes'] * host['mips_per_pe'])
                    if (100 * sum(vm['pes'] for vm in own) > ratio * host['pes'] or used > 1 or sum(vm['ram_mib'] for vm in own) > host['ram_mib']
                            or any(vm['pes'] > host['pes'] or vm['mips_per_pe'] > host['mips_per_pe'] for vm in own)):
                        break
                    watts, peak = watts + (host['idle_w'] + (host['max_w'] - host['idle_w']) * used if own or idle else 0), max(peak, used)
                    overcommitted += sum(vm['pes'] for vm in own) > host['pes']
                else:
                    score = kind['weights']['power'] * watts / sum(host['max_w'] for host in config['hosts']) + kind['weights']['utilization'] * peak
                    best = score if best is None else min(best, score)
            found, _ = reference.optimum(spec['inputs'], kind, unused_idle=idle)
            self.assertEqual(found['status'], 'INFEASIBLE' if best is None else 'PROVEN')
            if best is not None:
                self.assertAlmostEqual(found['objective_score'], best, 12)
                validator.placement_metrics(spec, found['placement'], kind, idle)
                placeable += 1
        self.assertGreater(min(placeable, 150 - placeable, overcommitted), 20)

    def test_every_advice_works(self):
        """Take each number that a message recommends, and look again. Memory, network and disk are limits too."""
        random, followed = Random(7), {'ratio': 0, 'use': 0, 'both': 0, 'calculate': 0, 'plan': 0, 'none': 0}
        for case in range(2400):
            size = lambda most: {'ram_mib': random.randint(1, most), 'bw_mbps': random.randint(1, most), 'storage_mib': random.randint(1, most)}
            speeds = random.choice(((8, 16, 24), (800, 1000, 2200), (2296, 2904, 3000)))
            roomy = random.choice((1, 40))
            hosts = [{'count': 1, 'pes': random.randint(1, 6), 'mips_per_pe': max(speeds) + random.randint(0, 9), 'idle_w': 1, 'max_w': 2, **{key: 9 + roomy * value for key, value in size(30).items()}} for _ in range(random.randint(1, 3))]
            vms = [{'pes': random.randint(1, min(host['pes'] for host in hosts)), 'mips_per_pe': random.choice(speeds), 'length_seconds': 1, **size(9)} for _ in range(random.randint(1, 9))]
            document = {'config_version': 1, 'name': 'a', 'master_seed': 1, 'replications': 1, 'algorithms': ['FirstFit', 'Given'], 'placement': {'file': 'x', **({'cpu_overload': random.choice((1.01, 1.5, 4))} if random.random() < .3 else {})},
                        'hosts': hosts, 'vms': vms, 'overcommit': {'cpu': random.choice((1, 1, 1.3, 2))},
                        'workload': {'utilization': random.choice((1, 1, 0.37, 0.8)), 'release_seconds': 0.0}}
            rows = 'vm_id,host_id\n' + ''.join(f'{vm},{random.randrange(len(hosts))}\n' for vm in range(len(vms)))

            def look(document):
                resolved = runner.resolve_config(document)
                return placement_file.parse(rows.encode(), resolved, runner.generated_spec(resolved, 0)['inputs'])
            try:
                look(document)
            except ValueError as error:
                advice, _, calculate = str(error).partition('Hosts that are too full')[2].partition('To only calculate')
                if calculate:       # The other way: allow the overload.
                    ratio, load = (re.search(pattern, calculate) for pattern in (r'overcommit\.cpu to at least ([\d.]+)', r'placement\.cpu_overload to at least (\d+(?:\.\d+)?)'))
                    followed['calculate'] += 1
                    allowed = {**document, 'overcommit': {'cpu': float(ratio[1])} if ratio else document['overcommit'], 'placement': {'file': 'x', 'cpu_overload': float(load[1])}}
                    look(allowed)
                    if float(load[1]) > 1.01:       # It is the smallest one.
                        with self.assertRaises(ValueError):
                            look({**allowed, 'placement': {'file': 'x', 'cpu_overload': round(float(load[1]) - 0.01, 2)}})
                ratio, use, part = (re.search(pattern, advice) for pattern in (r'et overcommit\.cpu to at least ([\d.]+)', r'at most ([\d.]+) of it', 'workload.utilization to the part'))
                better = {**document, 'overcommit': {'cpu': float(ratio[1])} if ratio else document['overcommit'], 'workload': {**document['workload'], **({'utilization': float(use[1])} if use else {})}}
                followed['both' if ratio and part else 'ratio' if ratio else 'use' if use else 'none'] += 1
                if ratio or use:
                    look(better)
                    if use and not (document['placement'].get('cpu_overload')):     # It is the greatest one.
                        with self.assertRaises(ValueError):
                            look({**better, 'workload': {**document['workload'], 'utilization': round(float(use[1]) + 0.01, 2)}})
            resolved = runner.resolve_config(document)
            if runner.feasibilities(resolved)[0]['kind'] == 'INFEASIBLE_PROVED':
                advice = runner.infeasible_fix('', resolved)
                ratio, use = (re.search(pattern, advice) for pattern in (r'overcommit\.cpu to ([\d.]+) or more', r'at most ([\d.]+) of'))
                self.assertEqual(bool(advice), bool(ratio))
                if ratio:
                    followed['plan'] += 1
                    better = {**document, 'overcommit': {'cpu': float(ratio[1])}, 'workload': {**document['workload'], **({'utilization': float(use[1])} if use else {})}}
                    self.assertEqual('CONSTRUCTIBLE', runner.feasibilities(runner.resolve_config(better))[0]['kind'])
        self.assertGreater(min(followed.values()), 20, followed)


    def test_a_ratio_is_a_solution_only_if_it_works_in_every_replication(self):
        """One host, and three VMs that need 1 or 10 MiB each: with this seed only the replications 20 and 31 need more memory than there is."""
        def advice(replications, ram=(1, 10)):
            resolved = runner.resolve_config({
                'config_version': 1, 'name': 'replication-cap', 'master_seed': 4, 'replications': replications, 'algorithms': ['FirstFit'],
                'hosts': [{'count': 1, 'pes': 2, 'mips_per_pe': 1000, 'ram_mib': 21, 'bw_mbps': 100, 'storage_mib': 100, 'idle_w': 100, 'max_w': 200}],
                'vms': {'count': 3, 'pes': [1], 'mips_per_pe': [1000], 'ram_mib': list(ram), 'bw_mbps': [1], 'storage_mib': [1]},
                'workload': {'length_seconds': [60], 'utilization': 0.5, 'release_seconds': 0.0}})
            return runner.infeasible_fix('', resolved)
        self.assertEqual(' Or set overcommit.cpu to 1.5 or more: only the CPU cores are too few.', advice(20))
        self.assertEqual('', advice(21))
        self.assertEqual('', advice(32))
        self.assertEqual(' More CPU overcommit may help: overcommit.cpu of at least 1.5 is needed, but it is not known if that is enough.', advice(10_000, (1, 1)))

if __name__ == '__main__':
    unittest.main()
