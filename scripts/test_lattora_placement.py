"""`lattora placement`: which case is shown, names that are unique, how full each host is, and short answers for big runs."""
import csv
import json
import unittest

import lattora_placement as placement
import lattora_runs as runs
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
        cases = []
        for (replication, algorithm), place in places.items():
            case = {'run_id': 'scenario-1', 'phase': 'scenario', 'scenario': 'own', 'replication': replication, 'algorithm': algorithm, 'status': 'NO_PLACEMENT', 'evaluations': 1,
                    'objective_kind': resolved['objective']['kind'], 'objective_version': 1, 'allocation_wall_ns': 1000, 'objective_score': '', 'predicted_power_w': '',
                    'predicted_reserved_peak_utilization': '', 'observed_energy_j': '', 'observed_sla_rate': ''}
            means.setdefault(algorithm, [])
            if place is not None:
                found = scenario_validator.placement_metrics(specs[replication], place, resolved['objective'], scenario.unused_idle(resolved))
                case.update(status='RUN_OK', objective_score=found['objective'], predicted_power_w=found['power'],
                            predicted_reserved_peak_utilization=found['reserved_peak_utilization'], observed_energy_j=found['energy'], observed_sla_rate=0)
                means[algorithm].append(found)
                placed += [{'replication': replication, 'algorithm': algorithm, 'vm_id': vm, 'host_id': host} for vm, host in enumerate(place)]
            cases.append(case)
        mean = lambda found, key: sum(row[key] for row in found) / len(found) if found else ''
        summary = [{'run_id': 'scenario-1', 'scenario': 'own', 'algorithm': name, 'n': len(found), 'predicted_power_mean_w': mean(found, 'power'),
                    'observed_energy_mean_j': mean(found, 'energy'), 'observed_sla_mean': 0 if found else '', 'allocation_mean_ns': 1000 if found else ''} for name, found in means.items()]
        for name, rows in (('raw/cases.csv', cases), ('raw/placements.csv', placed), ('analysis/summary.csv', summary)):
            (run/name).parent.mkdir(parents=True, exist_ok=True)
            with (run/name).open('w', newline='') as file:
                writer = csv.DictWriter(file, rows[0] if rows else ['replication', 'algorithm', 'vm_id', 'host_id'], lineterminator='\n')
                writer.writeheader()
                writer.writerows(rows)
        (run/'scenarios').mkdir()
        for replication, spec in enumerate(specs):
            (run/f'scenarios/replication-{replication}.json').write_text(json.dumps(spec))
        missing = sum(place is None for place in places.values())
        (run/'run.json').write_text(json.dumps({
            'experiment_kind': 'static_scenario', 'scenario_schema_version': 3, 'protocol': scenario.PROTOCOL, 'profile': 'scenario', 'run_id': 'scenario-1', 'state': 'COMPLETE',
            'error': None, 'objective': resolved['objective'], 'artifact_sha256': '0' * 64, 'effective_config': scenario.effective(resolved, '0' * 64), 'expected_cases': len(cases),
            'successful_cases': len(cases) - missing, 'no_placement_cases': missing, 'failed_cases': 0, 'expected_evaluations': len(cases), 'completed_evaluations': len(cases),
            'files': {path.relative_to(run).as_posix(): shared.sha256(path) for path in run.rglob('*') if path.is_file()}}))
        (self.folder/'runner.json').write_text(json.dumps({
            'profile': 'scenario', 'status': 'complete', 'exit_code': 0, 'validation': 'PASS', 'output_directory': str(self.folder), 'run_directory': str(run),
            'artifact_sha256': '0' * 64, 'resolved_config': resolved, 'effective_config': {}, 'arguments': [], 'production': {}, 'execution': {},
            'started_at': '2026-12-30T10:00:00+00:00', 'finished_at': '2026-12-30T10:00:01+00:00'}))
        return run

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
                self.assertEqual((4, 2, 2, [1, 3]), tuple(data[key] for key in ('hosts_total', 'hosts_in_use', 'hosts_empty', 'empty_host_ids')))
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
                self.assertLessEqual(max(map(len, text.splitlines())), 100)

    def test_the_best_case_and_ties(self):
        apart, together, large = [0, 1], [0, 0], [2, 2]
        self.make(config([{'label': 'a'}, {'label': 'b'}], replications=2, algorithms=['FirstFit', 'BestFit', 'Greedy']), {
            (0, 'FirstFit'): apart, (0, 'BestFit'): None, (0, 'Greedy'): large, (1, 'FirstFit'): apart, (1, 'BestFit'): [1, 1], (1, 'Greedy'): together})
        case = lambda data: (data['replication'], data['algorithm'], data['best'])
        data = self.shown()
        self.assertEqual((1, 'BestFit', True), case(data), 'the same VMs in every replication, so all cases are compared; the first one wins')
        self.assertEqual([{'algorithm': 'Greedy', 'cases': 1, 'first_replication': 1}], data['same_value'])
        self.assertIsNone(data['better_case'])
        data = self.shown('--algorithm', 'FirstFit')
        self.assertEqual((0, 'FirstFit', False), case(data))
        self.assertEqual(('BestFit', 1), (data['better_case']['algorithm'], data['better_case']['replication']))
        self.assertIn('Not the best of this run: BestFit in replication 1', self.call('placement', self.folder, '--algorithm', 'FirstFit')[1])
        self.assertEqual((0, 'Greedy', False), case(self.shown('--replication', '0')))
        self.assertEqual((1, 'Greedy', True), case(self.shown('--replication', '1', '--algorithm', 'Greedy')))
        found = self.refused('NO_PLACEMENT', 'placement', self.folder, '--replication', '0', '--algorithm', 'BestFit')['error']
        self.assertEqual(['FirstFit', 'Greedy'], found['allowed'][:2])
        used = {row['name']: row['hosts_in_use'] for row in self.frame('results', 'show', self.folder)[1]['data']['algorithms']}
        self.assertEqual({'FirstFit': {'min': 2, 'max': 2}, 'BestFit': {'min': 1, 'max': 1}, 'Greedy': {'min': 1, 'max': 1}}, used)

    def test_the_objective_decides_what_is_best(self):
        for objective, best in (('power', 'BestFit'), ('utilization', 'FirstFit')):
            self.make(config([{}, {}], objective={'kind': objective}), {(0, 'FirstFit'): [0, 1], (0, 'BestFit'): [0, 0]})
            data = self.shown()
            self.assertEqual((best, objective), (data['algorithm'], data['objective']))

    def test_drawn_vms_are_compared_only_in_one_replication(self):
        document = config(3, replications=2)
        self.make(document, {(0, 'FirstFit'): [0, 1, 2], (0, 'BestFit'): [0, 0, 2], (1, 'FirstFit'): [0, 0, 0], (1, 'BestFit'): [0, 0, 1]})
        _, found, _ = self.frame('placement', self.folder)
        self.assertEqual((0, 'BestFit', True), tuple(found['data'][key] for key in ('replication', 'algorithm', 'best')))
        self.assertIn('other VMs', found['warnings'][0])
        self.assertEqual(['vm-0', 'vm-1'], [vm['name'] for vm in found['data']['hosts'][0]['vms']])
        _, found, _ = self.frame('placement', self.folder, '--replication', '1')
        self.assertEqual(('FirstFit', []), (found['data']['algorithm'], found['warnings']))
        used = [row['hosts_in_use'] for row in self.frame('results', 'show', self.folder)[1]['data']['algorithms']]
        self.assertEqual([{'min': 1, 'max': 3}, {'min': 2, 'max': 2}], used)
        self.assertRegex(self.call('results', 'show', self.folder)[1], r'FirstFit +1-3 +2 ')

    def test_a_run_without_any_placement(self):
        self.make(config([{}]), {(0, 'FirstFit'): None, (0, 'BestFit'): None})
        self.assertIsNone(self.refused('NO_PLACEMENT', 'placement', self.folder)['error']['allowed'])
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
        self.assertEqual((str(output), []), (found['data']['file'], found['next']))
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
