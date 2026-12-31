"""`lattora placement`: which case is shown, names that are unique, how full each host is, and short answers for big runs."""
import csv
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import unittest

import cloudsim
from lattora_json import command
import lattora_placement as placement
import lattora_runs as runs
import placement_file
import research_runner as shared
import scenario_runner as scenario
import scenario_validator
import test_lattora_json
import test_lattora_runs

SMALL = {'pes': 8, 'mips_per_pe': 2000, 'ram_mib': 16384, 'bw_mbps': 1000, 'storage_mib': 100000, 'idle_w': 100, 'max_w': 200}
LARGE = {**SMALL, 'pes': 16, 'ram_mib': 65536, 'idle_w': 150, 'max_w': 350}
VM = {'pes': 2, 'mips_per_pe': 1000, 'ram_mib': 2048, 'bw_mbps': 100, 'storage_mib': 1000}


def config(vms, algorithms=('FirstFit', 'BestFit'), hosts=({'count': 2, **SMALL}, {'count': 2, **LARGE}), **more):
    """A scenario with these VMs: a list, or a number of VMs that are drawn."""
    listed = isinstance(vms, list)
    return {'config_version': 1, 'name': 'own', 'master_seed': 1, 'replications': 1, 'algorithms': list(algorithms), 'hosts': list(hosts),
            'vms': [{**VM, 'length_seconds': 60, **vm} for vm in vms] if listed else {'count': vms, **{key: [value] for key, value in VM.items()}, 'pes': [1, 2]},
            'workload': {'utilization': 1.0, 'release_seconds': 0.0, **({} if listed else {'length_seconds': [60]})}, **more}


class PlacementTest(test_lattora_json.Call):
    def make(self, document, places):
        """A finished run with these placements: {(replication, algorithm): host of each VM, or None}. The numbers come from the validator."""
        self.folder = self.folder_for_files()/'results/scenario-1-own'
        run = self.folder/'production/artifacts/scenario-1'
        resolved = scenario.resolve_config(document)
        means, specs, placed = {}, [scenario.generated_spec(resolved, replication) for replication in range(resolved['replications'])], []
        cases, loads = [], []
        for (replication, algorithm), place in places.items():
            case = {'run_id': 'scenario-1', 'phase': 'scenario', 'scenario': 'own', 'replication': replication, 'algorithm': algorithm, 'status': 'NO_PLACEMENT', 'evaluations': 1,
                    'objective_kind': resolved['objective']['kind'], 'objective_version': 1, 'allocation_wall_ns': 1000, 'objective_score': '', 'predicted_power_w': '',
                    'predicted_reserved_peak_utilization': '', 'observed_energy_j': '', 'observed_sla_rate': ''}
            means.setdefault(algorithm, [])
            crowded = placement_file.overloads(place, specs[replication]['inputs']) if algorithm == 'Given' else {}
            if crowded:
                case['status'] = 'OVERLOADED'
                placed += [{'replication': replication, 'algorithm': algorithm, 'vm_id': vm, 'host_id': host} for vm, host in enumerate(place)]
                loads = [{'host_id': host, 'needed_mips': load[0], 'capacity_mips': load[1], 'exact_need_hundredths': load[2]} for host, load in crowded.items()]
            elif place is not None:
                found = scenario_validator.placement_metrics(specs[replication], place, resolved['objective'], scenario.unused_idle(resolved))
                case.update(status='RUN_OK', objective_score=found['objective'], predicted_power_w=found['power'],
                            predicted_reserved_peak_utilization=found['reserved_peak_utilization'], observed_energy_j=found['energy'], observed_sla_rate=0)
                means[algorithm].append(found)
                placed += [{'replication': replication, 'algorithm': algorithm, 'vm_id': vm, 'host_id': host} for vm, host in enumerate(place)]
            cases.append(case)
        mean = lambda found, key: sum(row[key] for row in found) / len(found) if found else ''
        summary = [{'run_id': 'scenario-1', 'scenario': 'own', 'algorithm': name, 'n': len(found), 'predicted_power_mean_w': mean(found, 'power'),
                    'observed_energy_mean_j': mean(found, 'energy'), 'observed_sla_mean': 0 if found else '', 'allocation_mean_ns': 1000 if found else ''} for name, found in means.items()]
        for name, rows in (('raw/cases.csv', cases), ('raw/placements.csv', placed), ('analysis/summary.csv', summary), *([('analysis/overloaded_hosts.csv', loads)] if loads else [])):
            (run/name).parent.mkdir(parents=True, exist_ok=True)
            with (run/name).open('w', newline='') as file:
                writer = csv.DictWriter(file, rows[0] if rows else ['replication', 'algorithm', 'vm_id', 'host_id'], lineterminator='\n')
                writer.writeheader()
                writer.writerows(rows)
        (run/'scenarios').mkdir()
        (run/'config').mkdir()
        (run/'config/resolved.json').write_text(json.dumps(resolved))
        kept = {}
        if 'placement' in resolved:
            file = run/'config/placement.csv'
            file.write_text('vm_id,host_id\n' + ''.join(f'{vm},{host}\n' for vm, host in enumerate(places[0, 'Given'])))
            kept['placement_sha256'] = shared.sha256(file)
        for replication, spec in enumerate(specs):
            (run/f'scenarios/replication-{replication}.json').write_text(json.dumps(spec))
        missing = sum(place is None for place in places.values())
        (run/'run.json').write_text(json.dumps({
            'experiment_kind': 'static_scenario', 'scenario_schema_version': scenario.schema_version(resolved), 'protocol': scenario.PROTOCOL, 'profile': 'scenario', 'run_id': 'scenario-1', 'state': 'COMPLETE',
            'error': None, 'objective': resolved['objective'], 'artifact_sha256': '0' * 64, 'effective_config': scenario.effective(resolved, '0' * 64), 'expected_cases': len(cases),
            'successful_cases': len(cases) - missing - (crowded := sum(case['status'] == 'OVERLOADED' for case in cases)), 'no_placement_cases': missing,
            **({'overloaded_cases': crowded} if placement_file.allowed_load(resolved) > 100 else {}), 'failed_cases': 0, 'expected_evaluations': len(cases), 'completed_evaluations': len(cases),
            'files': {path.relative_to(run).as_posix(): shared.sha256(path) for path in run.rglob('*') if path.is_file()}}))
        (self.folder/'runner.json').write_text(json.dumps({
            'profile': 'scenario', 'status': 'complete', 'exit_code': 0, 'validation': 'PASS', 'output_directory': str(self.folder), 'run_directory': str(run),
            'artifact_sha256': '0' * 64, 'resolved_config': resolved, **kept, 'effective_config': {}, 'arguments': [], 'production': {}, 'execution': {},
            'started_at': '2026-12-30T10:00:00+00:00', 'finished_at': '2026-12-30T10:00:01+00:00'}))
        return run

    def change(self, **values):
        """Change runner.json, which has no hash."""
        path = self.folder/'runner.json'
        path.write_text(json.dumps({**json.loads(path.read_text()), **values}))

    def shown(self, *options):
        return self.frame('placement', self.folder, *options)[1]['data']

    def test_names_hosts_and_power(self):
        vms = [{'label': 'db', 'mips_per_pe': 2000}, {'label': 'web', 'count': 2}, {}, {'label': 'web-1'}, {'label': 'db'}, {'count': 2}]
        names = ['db (id 0)', 'web-1 (id 1)', 'web-2', 'vm-3', 'web-1 (id 4)', 'db (id 5)', 'vm-6', 'vm-7']
        place = [2, 0, 0, 2, 0, 2, 2, 2]
        for unused, watts in (('off', 0), ('idle', 100 + 150)):
            with self.subTest(unused=unused):
                self.make(config(vms, ['FirstFit'], unused_hosts=unused), {(0, 'FirstFit'): place})
                data = self.shown()
                self.assertEqual((4, 2, 2, '1,3'), tuple(data[key] for key in ('hosts_total', 'hosts_in_use', 'hosts_empty', 'empty_hosts')))
                self.assertEqual([(0, 'hosts.0'), (2, 'hosts.1')], [(host['id'], host['class']) for host in data['hosts']])
                self.assertEqual([('hosts.0', 2, 1), ('hosts.1', 2, 1)], [tuple(row.values()) for row in data['host_classes']])
                self.assertEqual({(vm, names[vm], host) for vm, host in enumerate(place)},
                                 {(vm['id'], vm['name'], host['id']) for host in data['hosts'] for vm in host['vms']})
                first = data['hosts'][0]
                self.assertEqual([{'used': 6, 'total': 8}, {'used': 6144, 'total': 16384}, {'used': 300, 'total': 1000}, {'used': 3000, 'total': 100000}],
                                 [first[key] for key in ('pes', 'ram_mib', 'bw_mbps', 'storage_mib')])
                self.assertEqual((37.5, 137.5), (first['cpu_percent'], first['power_w']), 'six cores at half the speed of the host')
                self.assertAlmostEqual(data['predicted_power_w'], sum(host['power_w'] for host in data['hosts']) + watts)
                text = self.call('placement', self.folder)[1]
                self.assertIn('2 of 4 hosts in use, 2 empty (' + ('switched off' if unused == 'off' else 'on'), text)
                self.assertIn('web-1 (id 1), web-2, web-1 (id 4)\n', text)
                self.assertLessEqual(max(len(line) for line in text.splitlines() if str(self.folder) not in line), 100)

    def test_an_overloaded_host_in_the_placement_of_the_user(self):
        # Two VMs with 6 cores at 2000 MIPS need 24,000 MIPS of a small host, which has 16,000.
        shared = {'overcommit': {'cpu': 1.5}, 'placement': {'file': 'now.csv', 'cpu_overload': 1.5}}
        vms, names = [{'pes': 6, 'mips_per_pe': 2000}] * 2, ({'count': 2, **SMALL, 'names': ['esx1', 'esx2']}, {'count': 2, **LARGE, 'names': ['big1', 'big2']})
        self.make(config(vms, ['FirstFit', 'Given'], names, **shared), {(0, 'FirstFit'): [0, 1], (0, 'Given'): [1, 1]})
        overload = ('Your placement (Given) overloads 1 of 4 hosts: the VMs on esx2 need 150 % of its CPU. They get 66 % of what they need, and work that runs all the time takes up to 1.5 times as long, '
                    'if all of them slow down equally. ')
        best = 'The best placement without overload that was found, by FirstFit, uses 2 hosts and 350.0 W. It is not proven that this is the best possible one.'
        found = self.frame('results', 'show', self.folder)[1]
        own = found['data']['your_placement']
        self.assertTrue(own['text'].startswith(overload + 'The watts and energy of this placement are not calculated, because an overloaded host would look cheaper than it is. ' + best), own['text'])
        self.assertEqual([{'id': 1, 'name': 'esx2', 'class': 'hosts.0', 'needed_mips': 24000, 'capacity_mips': 16000, 'cpu_percent': 150, 'vms_get_percent': 66}], own['overloaded_hosts'])
        self.assertEqual((1, None, None, False), (own['overloaded_hosts_total'], own['power_w'], own['objective_value'], own['proven']))
        self.assertEqual(own['text'], found['data']['notes'][0])
        rows = {row['name']: row for row in found['data']['algorithms']}
        self.assertEqual((0, 0, 1, None, {'min': 1, 'max': 1}), tuple(rows['Given'][key] for key in ('cases', 'without_placement', 'overloaded_cases', 'energy_kj_mean', 'hosts_in_use')))
        self.assertNotIn('overloaded_cases', rows['FirstFit'])
        claims = found['data']['claims']
        self.assertIn('Which hosts Given overloads', ' '.join(claims['say']))
        self.assertIn('Watts, energy or a saving of Given', ' '.join(claims['do_not_say']))
        self.assertNotIn('could not place', ' '.join(claims['say']))
        text = self.call('results', 'show', self.folder)[1]
        self.assertRegex(text, r'Given +1 +overloaded +- +- +-')
        self.assertNotIn('found no feasible placement', text)
        self.assertEqual(claims, self.frame('explain', self.folder)[1]['data']['claims'])
        # It is shown if somebody asks for it. The best case is another one.
        self.assertEqual('FirstFit', self.shown()['algorithm'])
        data = self.shown('--algorithm', 'Given')
        self.assertEqual((None, None, 150, own), tuple(data[key] for key in ('predicted_power_w', 'objective_value', 'highest_cpu_percent', 'your_placement')))
        self.assertEqual(([None], [150]), ([host['power_w'] for host in data['hosts']], [host['cpu_percent'] for host in data['hosts']]))
        text = self.call('placement', self.folder, '--algorithm', 'Given')[1]
        self.assertRegex(text, r'esx2 +hosts\.0 +12/8( \(150 %\))? +150 % .* -\n')
        self.assertIn('The overloaded hosts come first. With more than 100 % of CPU USE, the VMs of a host together get\nless than they need.', text)
        self.assertEqual([], [line for line in text.splitlines() if len(line) > 100 and str(self.folder) not in line and not line.startswith('Warning: ')])
        # A run with nothing else still has an answer and a next step.
        self.make(config(vms, ['Given'], names, **shared), {(0, 'Given'): [1, 1]})
        self.assertEqual('Given', self.shown()['algorithm'])
        found = self.frame('results', 'show', self.folder)[1]
        self.assertIn('This run has no other algorithm. Add one, such as FirstFit or HO, to see what a placement without overload needs.', found['data']['your_placement']['text'])
        self.assertTrue(any(' placement ' in line for line in found['next']))
        self.assertNotIn('Zero SLA', ' '.join(found['data']['notes']))
        # The numbers of the hosts have a hash.
        table = self.folder/'production/artifacts/scenario-1/analysis/overloaded_hosts.csv'
        table.write_text(table.read_text().replace('24000', '16008'))
        self.assertIn('overloaded_hosts.csv', self.refused('VALIDATION_FAILED', 'results', 'show', self.folder)['error']['message'])

    def test_a_host_at_its_limit_is_nowhere_called_overloaded(self):
        shared = {'overcommit': {'cpu': 4}, 'placement': {'file': 'now.csv', 'cpu_overload': 2}, 'workload': {'utilization': 0.5, 'release_seconds': 0.0}}
        vms = [{'pes': 4, 'mips_per_pe': speed, 'ram_mib': 16, 'bw_mbps': 1} for speed in (1000, 1000, 1000, 992)]
        self.make(config(vms, ['FirstFit', 'Given'], ({'count': 2, **SMALL, 'pes': 4},), **shared), {(0, 'FirstFit'): [0, 0, 0, 1], (0, 'Given'): [0] * 4})
        found = self.frame('results', 'show', self.folder)[1]['data']
        self.assertEqual((0, 1), (found['your_placement']['overloaded_hosts_total'], found['your_placement']['hosts_at_limit_total']))
        self.assertIn('Which hosts are at their limit with Given only through the rounding, and what their VMs really need', found['claims']['say'])
        self.assertIn('Watts, energy or a saving of Given, or that it is better or worse in them: it was not simulated', found['claims']['do_not_say'])
        self.assertEqual(found['claims'], self.frame('explain', self.folder)[1]['data']['claims'])
        shown, placed = self.call('results', 'show', self.folder)[1], self.call('placement', self.folder, '--algorithm', 'Given')[1]
        self.assertRegex(shown, r'Given +1 +at its limit +- +- +-')
        self.assertIn('The VMs on host 0 really need 99.8 % of its CPU.', shown)
        self.assertIn('The hosts at their limit come first. CPU USE is without the rounding', placed)
        for text in (shown, placed, json.dumps(found['claims'])):
            self.assertNotRegex(text, r'overloads (?!no host)|(?<!cpu_)overloaded')

    def test_overloaded_hosts_are_shown_first(self):
        """40 hosts are more than one answer shows. Host 37 has 170 %, host 35 has 100.2 % and is shown as 101 %, and host 33 is above its CPU only because of the rounding."""
        hosts = ({'count': 40, **SMALL, 'pes': 4},)      # 8000 MIPS
        shared = {'overcommit': {'cpu': 16}, 'placement': {'file': 'now.csv', 'cpu_overload': 2}, 'workload': {'utilization': 0.5, 'release_seconds': 0.0}}
        speeds = {37: [2000] * 3 + [800], 35: [2000] * 2 + [8], 33: [1000, 1000, 1000, 992]}
        vms, place = [], []
        for host in range(40):
            for speed in speeds.get(host, [400]):
                vms.append({'pes': 4, 'mips_per_pe': speed, 'ram_mib': 16, 'bw_mbps': 1})
                place.append(host)
        self.make(config(vms, ['FirstFit', 'Given'], hosts, **shared), {(0, 'FirstFit'): None, (0, 'Given'): place})
        data = self.shown('--algorithm', 'Given')
        self.assertEqual(([37, 35, 33, 0, 1], 30, 40), ([host['id'] for host in data['hosts'][:5]], data['hosts_shown'], data['hosts_in_use']))
        self.assertEqual([170, 101, 100, 10], [host['cpu_percent'] for host in data['hosts'][:4]])
        self.assertEqual(([37, 35], [33]), tuple([host['id'] for host in data['your_placement'][key]] for key in ('overloaded_hosts', 'hosts_at_limit')))
        text = self.call('placement', self.folder, '--algorithm', 'Given')[1]
        rows = re.findall(r'^(\d+) +hosts\.0 +\d+/4 \(\d+ %\) +(\d+) %', text, re.MULTILINE)
        self.assertEqual([('37', '170'), ('35', '101'), ('33', '100'), ('0', '10')], rows[:4])
        self.assertEqual(170, data['highest_cpu_percent'])
        # One MIPS too much of a billion is an overload everywhere.
        big = ({'count': 1, **SMALL, 'pes': 1, 'mips_per_pe': 1_000_000_007},)
        self.make(config([{'pes': 1, 'mips_per_pe': 1_000_000_000}, {'pes': 1, 'mips_per_pe': 8}], ['Given'], big, overcommit={'cpu': 2}, placement={'file': 'now.csv', 'cpu_overload': 2}), {(0, 'Given'): [0, 0]})
        found = self.shown()
        self.assertEqual((101, 101, 101), (found['highest_cpu_percent'], found['hosts'][0]['cpu_percent'], self.frame('results', 'show', self.folder)[1]['data']['your_placement']['overloaded_hosts'][0]['cpu_percent']))
        self.assertRegex(self.call('placement', self.folder)[1], r'\n0 +hosts\.0 +2/1 \(200 %\) +101 % ')
        self.make(config(vms, ['FirstFit', 'Given'], hosts, **shared), {(0, 'FirstFit'): None, (0, 'Given'): place})
        # An algorithm that placed nothing is named, and Given is not one of those.
        text = self.call('results', 'show', self.folder)[1]
        self.assertIn('FirstFit found no feasible placement in 1 of 1 replications.', text)
        self.assertNotIn('Given found no feasible placement', text)
        # The answer of a run has the worst 20, and how many there are.
        self.make(config([{'pes': 4, 'mips_per_pe': 2000, 'ram_mib': 16, 'bw_mbps': 1}] * 75, ['Given'], hosts, **shared), {(0, 'Given'): [vm // 3 for vm in range(75)]})
        own = self.frame('results', 'show', self.folder)[1]['data']['your_placement']
        self.assertEqual((20, 25), (len(own['overloaded_hosts']), own['overloaded_hosts_total']))

    def test_a_host_that_promised_more_cores_than_it_has(self):
        shared = {'overcommit': {'cpu': 1.5}, 'workload': {'utilization': 0.4, 'release_seconds': 0.0}}
        self.make(config([{'pes': 6, 'mips_per_pe': 2000}, {'pes': 6, 'mips_per_pe': 2000}], ['FirstFit'], **shared), {(0, 'FirstFit'): [0, 0]})
        data = self.shown()
        self.assertEqual((1.5, 40), (data['overcommit_cpu'], data['utilization_percent']))
        host = data['hosts'][0]
        self.assertEqual(({'used': 12, 'total': 8}, 1.5, 12, 60.0, 160.0), tuple(host[key] for key in ('pes', 'overcommit', 'cores_allowed', 'cpu_percent', 'power_w')))
        text = self.call('placement', self.folder)[1]
        self.assertRegex(text, r'0 +hosts\.0 +12/8 \(150 %\) +60 % ')
        self.assertIn('CPU overcommit 1.5:1, so a host may give its VMs up to 1.5 times as many cores', text)
        self.assertLessEqual(max(len(line) for line in text.splitlines() if str(self.folder) not in line), 100)
        found = self.frame('results', 'show', self.folder)[1]
        sentence = ('CPU overcommit 1.5:1, so a host may give its VMs up to 1.5 times as many cores as it has. Every VM uses the given 40 % of its CPU all the time, rounded up to a multiple of 8 MIPS for each core. '
                    'Short peaks, waiting for a core and the cost of switching are not simulated: real VMs may be slower.')
        self.assertIn(sentence, found['data']['notes'])
        self.assertEqual((1.5, 40, sentence), tuple(found['data'][key] for key in ('overcommit_cpu', 'utilization_percent', 'cpu_note')))
        self.assertEqual(sentence, data['cpu_note'])
        explained = self.frame('explain', self.folder)[1]
        self.assertEqual((sentence, []), (explained['data']['cpu_note'], explained['warnings']))
        self.assertIn('With every watt and joule: ' + sentence, found['data']['claims']['say'])
        self.assertIn('Real VMs stay as fast', ' '.join(found['data']['claims']['do_not_say']))
        self.assertEqual(([], 1.5), (found['warnings'], found['data']['workload']['overcommit_cpu']))
        self.make(config([{}], ['FirstFit'], overcommit={'cpu': 4.01}), {(0, 'FirstFit'): [0]})
        found = self.frame('results', 'show', self.folder)[1]['warnings']
        # runner.json has no hash, so what it says about the CPU does not count.
        runner = self.folder/'runner.json'
        changed = json.loads(runner.read_text())
        changed['resolved_config'] = {key: value for key, value in changed['resolved_config'].items() if key != 'overcommit'}
        runner.write_text(json.dumps(changed))
        shown = self.frame('results', 'show', self.folder)[1]
        self.assertEqual(found, self.frame('explain', self.folder)[1]['warnings'])
        self.assertIn('Warning: overcommit.cpu is 4.01', self.call('explain', self.folder)[1])
        self.assertEqual((found, 4.01), (shown['warnings'], shown['data']['workload']['overcommit_cpu']))
        self.assertIn('CPU overcommit 4.01:1', ' '.join(shown['data']['claims']['say']))
        self.assertEqual(['overcommit.cpu is 4.01. Above 4', 'workload.utilization is 1, so every VM uses'], [found[0][:31], found[1][:43]])
        # Without it nothing is new.
        self.make(config([{}], ['FirstFit'], overcommit={'cpu': 1}), {(0, 'FirstFit'): [0]})
        data = self.shown()
        self.assertFalse({'overcommit_cpu', 'utilization_percent', 'cpu_note'} & (data.keys() | self.frame('results', 'show', self.folder)[1]['data'].keys() | self.frame('explain', self.folder)[1]['data'].keys()))
        self.assertFalse({'overcommit_cpu', 'utilization_percent'} & data.keys() or {'overcommit', 'cores_allowed'} & data['hosts'][0].keys())
        self.assertNotIn('CPU USE', self.call('placement', self.folder)[1])

    def test_the_best_case_and_ties(self):
        apart, together, large = [0, 1], [0, 0], [2, 2]
        self.make(config([{'label': 'a'}, {'label': 'b'}], replications=2, algorithms=['FirstFit', 'BestFit', 'Greedy']), {
            (0, 'FirstFit'): apart, (0, 'BestFit'): None, (0, 'Greedy'): large, (1, 'FirstFit'): apart, (1, 'BestFit'): [1, 1], (1, 'Greedy'): together})
        case = lambda data: (data['replication'], data['algorithm'], data['best_value'])
        data = self.shown()
        self.assertEqual((1, 'BestFit', True), case(data), 'the same VMs in every replication, so all cases are compared; the first one wins')
        self.assertEqual([{'algorithm': 'Greedy', 'cases': 1, 'first_replication': 1}], data['same_value'])
        self.assertEqual((None, 'run'), (data['better_case'], data['compared_cases']))
        self.assertIn('The same value up to rounding, perhaps with another placement: Greedy (1 case).\n', self.call('placement', self.folder)[1])
        data = self.shown('--algorithm', 'FirstFit')
        self.assertEqual((0, 'FirstFit', False), case(data))
        self.assertEqual(('BestFit', 1), (data['better_case']['algorithm'], data['better_case']['replication']))
        self.assertIn('Not the best of this run: BestFit in replication 1', self.call('placement', self.folder, '--algorithm', 'FirstFit')[1])
        self.assertEqual((0, 'Greedy', False), case(self.shown('--replication', '0')))
        self.assertEqual((1, 'Greedy', True), case(self.shown('--replication', '1', '--algorithm', 'Greedy')))
        found = self.refused('NO_PLACEMENT', 'placement', self.folder, '--replication', '0', '--algorithm', 'BestFit')['error']
        self.assertEqual(['FirstFit', 'Greedy'], found['allowed'])
        self.assertIn('BestFit found one in replication 1:', found['fix'])
        used = {row['name']: row['hosts_in_use'] for row in self.frame('results', 'show', self.folder)[1]['data']['algorithms']}
        self.assertEqual({'FirstFit': {'min': 2, 'max': 2}, 'BestFit': {'min': 1, 'max': 1}, 'Greedy': {'min': 1, 'max': 1}}, used)

    def test_the_answer_about_the_placement_of_the_user_names_the_cpu_use(self):
        own = {'algorithms': ['FirstFit', 'BestFit', 'Given'], 'placement': {'file': 'now.csv'}}
        shared = {'overcommit': {'cpu': 2}, 'workload': {'utilization': 0.4, 'release_seconds': 0.0}}
        self.make(config([{}, {}], **own, **shared), {(0, 'FirstFit'): [0, 0], (0, 'BestFit'): [1, 1], (0, 'Given'): [0, 1]})
        self.assertIn('uses 1 host and 110.0 W, which saves 47.6 % of the power. BestFit found an equally good one. It is not proven that this is the best possible one. '
                      'The watts are calculated with every VM at the given 40 % CPU load and empty hosts switched off.', self.frame('results', 'show', self.folder)[1]['data']['your_placement']['text'])

    def test_the_placement_of_the_user_next_to_the_best_one(self):
        own = {'algorithms': ['FirstFit', 'BestFit', 'Given'], 'placement': {'file': 'now.csv'}}
        show = lambda: self.frame('results', 'show', self.folder)[1]['data']
        # A small host in use needs 100 W, and 12.5 W for each VM: 2 of 8 cores at half the speed.
        self.make(config([{}, {}], **own), {(0, 'FirstFit'): [0, 0], (0, 'BestFit'): [1, 1], (0, 'Given'): [0, 1]})
        found = show()
        text = ('Your placement (Given) uses 2 hosts and 225.0 W. The best one that was found, by FirstFit, uses 1 host and 125.0 W, which saves 44.4 % of the power. '
                'BestFit found an equally good one. It is not proven that this is the best possible one. The watts are calculated with every VM at full CPU load and empty hosts switched off. Moving the VMs and keeping a host free for a failure are not part of this answer.')
        self.assertEqual((text, text, False), (found['your_placement']['text'], found['notes'][0], found['your_placement']['proven']))
        better = found['your_placement']['better']
        self.assertEqual(('FirstFit', ['BestFit'], 1, 125.0), tuple(better[key] for key in ('algorithm', 'equally_good', 'hosts_in_use', 'power_w')))
        self.assertEqual({'FirstFit': False, 'BestFit': False, 'Given': True}, {row['name']: row['time_ms_mean'] is None for row in found['algorithms']}, 'nobody knows its time')
        self.assertIn('Given is faster', ' '.join(found['claims']['do_not_say']))
        shown = self.call('results', 'show', self.folder)[1]
        self.assertIn(text + '\n', shown)
        self.assertIn('Which placement is the best possible: ' + command('compare', self.folder) + '\n', shown)
        self.assertEqual(('Given', 2), tuple(self.shown('--algorithm', 'Given')[key] for key in ('algorithm', 'hosts_in_use')))
        self.assertIn('Not the best of this run: FirstFit', self.call('placement', self.folder, '--algorithm', 'Given')[1])
        # Two equal small hosts in another order: the same value.
        run = self.make(config([{}, {}], **own), {(0, 'FirstFit'): [0, 0], (0, 'BestFit'): None, (0, 'Given'): [1, 1]})
        self.assertIsNone(show()['your_placement']['better'])
        placements = run/'raw/placements.csv'
        placements.write_bytes(placements.read_bytes().replace(b'Given,1,1', b'Given,1,0'))
        self.assertIn('raw/placements.csv', self.refused('VALIDATION_FAILED', 'results', 'show', self.folder)['error']['message'])
        placements.unlink()
        os.mkfifo(placements)
        self.refused('VALIDATION_FAILED', 'results', 'show', self.folder)
        # The file of the user that the run kept: changed, another one than the checked one, and a link.
        for changed in ('file', 'record', 'file and record', 'link'):
            kept = self.make(config([{}, {}], **own), {(0, 'FirstFit'): [0, 0], (0, 'BestFit'): None, (0, 'Given'): [0, 1]})/'config/placement.csv'
            show()
            if 'file' in changed:
                kept.write_text('vm_id,host_id\n0,0\n1,0\n')
            if 'record' in changed:
                self.change(placement_sha256=shared.sha256(kept) if 'file' in changed else '0' * 64)
            if changed == 'link':
                kept.rename(self.folder/'elsewhere.csv')
                kept.symlink_to(self.folder/'elsewhere.csv')
            with self.subTest(changed):
                self.assertIn('placement.csv' if changed != 'link' else 'symlink', self.refused('VALIDATION_FAILED', 'results', 'show', self.folder)['error']['message'])
        # The same highest load on hosts that need other watts.
        self.make(config([{}, {}], hosts=({'count': 2, **SMALL}, {'count': 2, **SMALL, 'idle_w': 40}), objective={'kind': 'utilization'}, **own),
                  {(0, 'FirstFit'): [0, 1], (0, 'BestFit'): [2, 3], (0, 'Given'): [0, 0]})
        self.assertEqual('Your placement (Given) uses 1 host and 125.0 W (objective utilization: 0.25, lower is better). The best one that was found, by FirstFit, uses 2 hosts and '
                         '225.0 W (objective utilization: 0.125). BestFit found an equally good one. It is not proven that this is the best possible one. The watts are calculated with every VM at full CPU load and empty hosts switched off. Moving the VMs and keeping a host free for a failure are not part of this answer.', show()['your_placement']['text'])
        # Nothing of this without Given.
        self.make(config([{}]), {(0, 'FirstFit'): [0], (0, 'BestFit'): [0]})
        found = show()
        self.assertNotIn('your_placement', found)
        self.assertNotIn('Given', json.dumps(found))
        self.assertNotIn('best possible', self.call('results', 'show', self.folder)[1])

    def test_a_run_is_repeated_with_the_copy_of_the_placement(self):
        folder = self.folder_for_files()
        (folder/'a').mkdir()
        path, now = folder/'a/mine.json', folder/'now.csv'
        document = config([{}, {}], ['FirstFit', 'Given'], placement={'file': '../now.csv'})
        path.write_text(json.dumps(document))
        self.make(document, {(0, 'FirstFit'): [0, 0], (0, 'Given'): [0, 1]})
        self.change(arguments=['--config', str(path)], config_file=str(path), config_sha256=shared.sha256(path))
        data = runs.read(self.folder)
        kept = Path(data['run_directory'])/'config/placement.csv'
        content = kept.read_bytes()
        again = lambda: runs.repeat(runs.read(self.folder))

        def works(config_file, file):
            words = shlex.split(again()[0])
            words = words[words.index('--profile'):-1]
            self.assertEqual(['--profile', 'scenario', '--config', str(config_file), '--placement', str(file)], words)
            self.assertEqual(content, cloudsim.parse_args(words).scenario_options.placement)

        works(path, kept)       # The file of the user is not needed.
        now.write_text('vm_id,host_id\n0,1\n1,0\n')
        works(path, kept)
        self.change(arguments=['--config', str(path), '--placement', 'other.csv'])
        works(path, kept)
        requested = kept.with_name('requested.json')
        requested.write_bytes(path.read_bytes())
        path.unlink()
        works(requested, kept)
        # A run that ended before the engine kept a copy has the one in `input`.
        given = self.folder/'input'
        given.mkdir()
        (given/'scenario-request.json').write_bytes(requested.read_bytes())
        (given/'now.csv').write_bytes(content)
        self.change(request_file=str(given/'scenario-request.json'))
        kept.unlink()
        works(given/'scenario-request.json', given/'now.csv')
        self.assertNotEqual(runs.likeness(data), runs.likeness({**data, 'placement_sha256': 'x'}), 'another placement is another experiment')
        for change in (lambda: (given/'now.csv').write_bytes(content + b'\n'), (given/'now.csv').unlink, lambda: os.mkfifo(given/'now.csv')):
            change()
            self.assertEqual((None, 'The copy of the placement that the run kept is gone or has changed.'), again())

    def test_the_objective_decides_what_is_best(self):
        for objective, best in (('power', 'BestFit'), ('utilization', 'FirstFit')):
            self.make(config([{}, {}], objective={'kind': objective}), {(0, 'FirstFit'): [0, 1], (0, 'BestFit'): [0, 0]})
            data = self.shown()
            self.assertEqual((best, objective), (data['algorithm'], data['objective']))

    def test_drawn_vms_are_compared_only_in_one_replication(self):
        document = config(3, replications=2)
        self.make(document, {(0, 'FirstFit'): [0, 1, 2], (0, 'BestFit'): [0, 0, 2], (1, 'FirstFit'): [0, 0, 0], (1, 'BestFit'): [0, 0, 1]})
        _, found, _ = self.frame('placement', self.folder)
        self.assertEqual((0, 'BestFit', True, 'replication'), tuple(found['data'][key] for key in ('replication', 'algorithm', 'best_value', 'compared_cases')))
        self.assertIn('other VMs', found['warnings'][0])
        self.assertEqual(['vm-0', 'vm-1'], [vm['name'] for vm in found['data']['hosts'][0]['vms']])
        _, found, _ = self.frame('placement', self.folder, '--replication', '1')
        self.assertEqual(('FirstFit', []), (found['data']['algorithm'], found['warnings']))
        used = [row['hosts_in_use'] for row in self.frame('results', 'show', self.folder)[1]['data']['algorithms']]
        self.assertEqual([{'min': 1, 'max': 3}, {'min': 2, 'max': 2}], used)
        self.assertRegex(self.call('results', 'show', self.folder)[1], r'FirstFit +1-3 +2 ')

    def works(self, following):
        """The data of a `lattora placement` command in `next`, which must work."""
        _, name, *words, last = shlex.split(following)
        self.assertEqual(('placement', '--json'), (name, last))
        return self.frame(name, *words)[1]['data']

    def test_advice_after_no_placement_is_true(self):
        self.make(config(3, ['FirstFit', 'BestFit', 'Greedy'], replications=4), {
            **{(0, name): None for name in ('FirstFit', 'BestFit', 'Greedy')}, (1, 'FirstFit'): [0, 0, 1], (1, 'BestFit'): None, (1, 'Greedy'): None,
            (2, 'FirstFit'): None, (2, 'BestFit'): [0, 0, 0], (2, 'Greedy'): None, (3, 'FirstFit'): [0, 0, 1], (3, 'BestFit'): None, (3, 'Greedy'): None})
        for options, allowed, texts, shown in (
                ([], None, ['An algorithm found one in replication 1-3:'], [(1, 'FirstFit')]),
                (['--algorithm', 'FirstFit'], None, ['FirstFit found one in replication 1,3:'], [(1, 'FirstFit')]),
                (['--algorithm', 'BestFit', '--replication', '1'], ['FirstFit'], ['BestFit found one in replication 2:', 'found one in replication 1: FirstFit.'], [(2, 'BestFit'), (1, 'FirstFit')]),
                (['--algorithm', 'Greedy', '--replication', '2'], ['BestFit'], ['found one in replication 2: BestFit.'], [(2, 'BestFit')]),
                (['--algorithm', 'Greedy'], None, ['larger hosts'], [])):
            with self.subTest(options=options):
                found = self.refused('NO_PLACEMENT', 'placement', self.folder, *options)
                self.assertEqual(allowed, found['error']['allowed'])
                for text in texts:
                    self.assertIn(text, found['error']['fix'])
                self.assertEqual(shown, [(data['replication'], data['algorithm']) for data in map(self.works, found['next'])])
        # The commands that a finished run offers work too: replication 0 has nothing to show.
        self.assertEqual(1, self.works(self.frame('results', 'show', self.folder)[1]['next'][0])['replication'])
        self.assertIn('Which VM goes where: ' + command('placement', self.folder, '--replication', 1) + '\n', self.call('results', 'show', self.folder)[1])
        # Listed VMs are the same in each replication, so no option is needed.
        self.make(config([{}], ['FirstFit'], replications=2), {(0, 'FirstFit'): None, (1, 'FirstFit'): [0]})
        following = self.frame('results', 'show', self.folder)[1]['next'][0]
        self.assertNotIn('--replication', following)
        self.assertEqual(1, self.works(following)['replication'])

    def test_what_nobody_proved_is_said(self):
        self.make(config([{}, {}]), {(0, 'FirstFit'): [0, 1], (0, 'BestFit'): [0, 0]})
        found = self.frame('placement', self.folder)[1]
        self.assertEqual([command('compare', self.folder, '--json')], found['next'])
        self.assertNotIn('best', found['data'])
        forbidden = ' '.join(found['data']['claims']['do_not_say'])
        self.assertIn('best possible placement, unless "lattora compare" proves it', forbidden)
        self.assertIn('smallest number of hosts', forbidden)
        text = self.call('placement', self.folder)[1]
        self.assertIn('Nobody checked if fewer hosts are enough.', text)
        self.assertIn(command('compare', self.folder) + '\n', text)

    def test_a_diagnostic_run_says_so(self):
        self.make(config([{}]), {(0, 'FirstFit'): [0], (0, 'BestFit'): [0]})
        self.assertEqual([], self.frame('placement', self.folder)[1]['warnings'])
        self.change(diagnostic=True)
        for words in (['placement'], ['results', 'show']):
            self.assertIn('not clean evidence', ' '.join(self.frame(*words, self.folder)[1]['warnings']), words)
        self.assertIn('not clean evidence', ''.join(self.call('placement', self.folder)[1:]))

    def test_the_configuration_has_a_hash(self):
        run = self.make(config([{'label': 'web'}]), {(0, 'FirstFit'): [0], (0, 'BestFit'): [0]})
        before = self.shown()
        other = scenario.resolve_config(config([{'label': 'other'}], unused_hosts='idle', objective={'kind': 'utilization'}))
        self.change(resolved_config=other)
        self.assertEqual(before, self.shown(), 'runner.json has no hash, so nothing is taken from it')
        (run/'config/resolved.json').write_text(json.dumps(other))
        self.assertIn('config/resolved.json', self.refused('VALIDATION_FAILED', 'placement', self.folder)['error']['message'])

    def test_missing_files_and_pipes(self):
        run = self.make(config([{}]), {(0, 'FirstFit'): [0], (0, 'BestFit'): [0]})
        for name, commands in (('raw/cases.csv', (['placement'], ['results', 'show'])), ('raw/placements.csv', (['placement'], ['results', 'show'])), ('config/resolved.json', (['placement'],)), ('scenarios/replication-0.json', (['placement'],))):
            data = (run/name).read_bytes()
            (run/name).unlink()
            for kind in ('missing', 'pipe'):
                if kind == 'pipe':
                    os.mkfifo(run/name)
                for words in commands:
                    with self.subTest(name=name, kind=kind, words=words):
                        self.assertIn(name.rpartition('/')[2], self.refused('VALIDATION_FAILED', *words, self.folder)['error']['message'])
            (run/name).unlink()
            (run/name).write_bytes(data)
        self.assertTrue(self.frame('placement', self.folder)[1]['ok'])
        (run/'run.json').write_text('{')
        self.assertIn('run.json is damaged', self.refused('VALIDATION_FAILED', 'placement', self.folder)['error']['message'])

    def test_the_csv_never_goes_into_a_run_or_a_pipe(self):
        run = self.make(config([{}]), {(0, 'FirstFit'): [0], (0, 'BestFit'): [0]})
        alone = self.folder_for_files()/'copy'
        shutil.copytree(run, alone)       # An engine run without runner.json
        link = self.folder_for_files()/'link'
        link.symlink_to(alone)
        before = (alone/'raw/placements.csv').read_bytes()
        for output in (alone/'raw/placements.csv', alone/'new.csv', link/'raw/placements.csv', self.folder/'new.csv'):
            self.assertIn('inside the run', self.refused('USAGE', 'placement', self.folder, '--output', output, '--replace')['error']['message'])
        self.assertEqual(before, (alone/'raw/placements.csv').read_bytes())
        self.assertFalse((alone/'new.csv').exists())
        for output in ('-', ''):
            message = self.refused('USAGE', 'placement', self.folder, '--output=' + output)['error']['message']
            self.assertIn('file', message)
            self.assertNotIn('directory', message)

    def test_names_of_hosts(self):
        hosts = [{'count': 3, **SMALL, 'names': ['esx-c', 'esx a.example.net', 'esx-b']}, {'count': 1, **LARGE, 'names': ['7']}]
        self.make(config([{'label': 'db'}, {'label': 'web', 'count': 2}], ['FirstFit', 'Given'], hosts, placement={'file': 'now.csv'}), {(0, 'FirstFit'): [1, 1, 3], (0, 'Given'): [0, 1, 1]})
        data = self.shown('--algorithm', 'FirstFit')
        self.assertEqual([(1, 'esx a.example.net', 'hosts.0'), (3, '7', 'hosts.1')], [(host['id'], host['name'], host['class']) for host in data['hosts']])
        self.assertEqual('esx-c, esx-b', data['empty_hosts'])
        text = self.call('placement', self.folder, '--algorithm', 'FirstFit')[1]
        self.assertIn('Empty hosts: esx-c, esx-b\n', text)
        self.assertRegex(text, r'(?m)^esx a\.example\.net  +hosts\.0 .*\n +db, web-1\n7  +hosts\.1 .*\n +web-2$')
        # What it writes is a placement for the same hosts.
        output = self.folder_for_files()/'now.csv'
        self.frame('placement', self.folder, '--algorithm', 'FirstFit', '--output', output)
        written = output.read_text()
        self.assertEqual(['vm_id,vm,host_id,host,host_class,pes,mips_per_pe,ram_mib,bw_mbps,storage_mib', '0,db,1,esx a.example.net,hosts.0,2,1000,2048,100,1000'], written.splitlines()[:2])
        resolved = runs.recorded_config(runs.read(self.folder))
        inputs = scenario.generated_spec(resolved, 0)['inputs']
        self.assertEqual([1, 1, 3], placement_file.parse(written.encode(), resolved, inputs))
        self.assertEqual([1, 1, 3], placement_file.parse(''.join(','.join(row.split(',')[1:4:2]) + '\n' for row in written.splitlines()).encode(), resolved, inputs))
        names = [f'esx{number}' for number in range(60)]
        self.make(config(2, ['FirstFit'], [{'count': 60, **LARGE, 'names': names}]), {(0, 'FirstFit'): [0, 0]})
        self.assertEqual(', '.join(names[1:runs.SHOWN + 1]) + ', ...', self.shown()['empty_hosts'])

    def test_a_cut_list_of_empty_hosts(self):
        used = 2 * runs.SHOWN
        self.make(config(used, ['FirstFit'], [{'count': 2 * used, **LARGE}]), {(0, 'FirstFit'): [2 * vm for vm in range(used)]})
        data = self.shown()
        self.assertEqual((used, ','.join(str(2 * host + 1) for host in range(runs.SHOWN)) + ',...'), (data['hosts_empty'], data['empty_hosts']))
        self.assertIn(f'Ids of the empty hosts: {data["empty_hosts"]}\n', self.call('placement', self.folder)[1])
        self.make(config(2, ['FirstFit'], [{'count': 60, **LARGE}]), {(0, 'FirstFit'): [0, 4]})
        self.assertEqual('1-3,5-59', self.shown()['empty_hosts'])
        self.make(config(2, ['FirstFit'], [{'count': 1, **LARGE}]), {(0, 'FirstFit'): [0, 0]})
        self.assertEqual((0, ''), tuple(self.shown()[key] for key in ('hosts_empty', 'empty_hosts')))
        self.assertNotIn('Ids of', self.call('placement', self.folder)[1])

    def test_a_run_without_any_placement(self):
        self.make(config([{}]), {(0, 'FirstFit'): None, (0, 'BestFit'): None})
        found = self.refused('NO_PLACEMENT', 'placement', self.folder)
        self.assertEqual((None, []), (found['error']['allowed'], found['next']))
        found = self.frame('results', 'show', self.folder)[1]
        self.assertEqual([None, None], [row['hosts_in_use'] for row in found['data']['algorithms']])
        self.assertFalse(any(' placement ' in following for following in found['next']))

    def test_wrong_requests(self):
        run = self.make(config([{}]), {(0, 'FirstFit'): [0], (0, 'BestFit'): [0]})
        self.assertIn(' placement ', self.frame('results', 'show', self.folder)[1]['next'][0])
        for options in (['--algorithm', 'HO'], ['--replication', '1'], ['--replication', '-1'], ['--replace']):
            self.refused('USAGE', 'placement', self.folder, *options)
        for name in ('raw/placements.csv', 'scenarios/replication-0.json'):
            text = (run/name).read_text()
            (run/name).write_text(text + ' ')
            self.refused('VALIDATION_FAILED', 'placement', self.folder)
            (run/name).write_text(text)
        path = self.folder/'runner.json'
        data = json.loads(path.read_text())
        for change, code in (({'status': 'failed', 'exit_code': 1, 'error': 'It stopped'}, 'FAILED'), ({'profile': 'stress'}, 'NOT_SUPPORTED'), ({'profile': 'smoke'}, 'NOT_SUPPORTED')):
            path.write_text(json.dumps({**data, **change}))
            self.refused(code, 'placement', self.folder)

    def test_a_big_run_has_a_short_answer_and_a_file(self):
        count, hosts = 3000, 600
        run = self.make(config([{'label': 'a' * 20, 'count': count}], ['FirstFit'], [{'count': hosts, **LARGE}]), {(0, 'FirstFit'): [vm // 6 for vm in range(count)]})
        before = {path: path.read_bytes() for path in self.folder.rglob('*') if path.is_file()}
        _, found, _ = self.frame('placement', self.folder)       # `frame` also checks the size.
        data = found['data']
        self.assertEqual((500, 100, count), (data['hosts_in_use'], data['hosts_empty'], data['vms_total']))
        self.assertEqual((placement.HOSTS, True), (len(data['hosts']), sum(len(host['vms']) for host in data['hosts']) <= placement.VMS))
        self.assertIn(f'of {count:,} VMs are shown', found['warnings'][0])
        self.assertLess(len(self.call('placement', self.folder)[1].splitlines()), 150)
        self.assertIn('--algorithm FirstFit --replication 0 --output placement.csv', found['next'][0])
        output = self.folder.parent.parent/'placement.csv'
        found = self.frame('placement', self.folder, '--output', output)[1]
        self.assertEqual((str(output), 1), (found['data']['file'], len(found['next'])))
        with output.open(newline='') as file:
            rows = list(csv.DictReader(file))
        self.assertEqual([(str(vm), f'{"a" * 20}-{vm + 1}', str(vm // 6), 'hosts.0', '2') for vm in range(count)],
                         [tuple(row[key] for key in ('vm_id', 'vm', 'host_id', 'host_class', 'pes')) for row in rows])
        self.refused('FILE_EXISTS', 'placement', self.folder, '--output', output)
        self.assertIn('--replace', self.call('placement', self.folder, '--output', output)[2])
        self.assertTrue(self.frame('placement', self.folder, '--output', output, '--replace')[1]['ok'])
        for inside in (self.folder/'new.csv', run/'raw/placements.csv'):
            self.refused('USAGE', 'placement', self.folder, '--output', inside, '--replace')
        self.assertEqual(before, {path: path.read_bytes() for path in self.folder.rglob('*') if path.is_file()})


class DynamicPlacementTest(test_lattora_json.Call, test_lattora_runs.RunFolder):
    def test_a_dynamic_run_is_refused_with_the_number_to_use(self):
        found = self.refused('NOT_SUPPORTED', 'placement', self.folder)
        self.assertIn('most_hosts_in_use', found['error']['fix'])
        self.assertIn('results show', found['next'][0])


if __name__ == '__main__':
    unittest.main()
