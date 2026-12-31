"""The reader of a placement made outside Lattora. PlacementFileTest gives the same files to the engine."""
import json
import os
from pathlib import Path
import tempfile
import unittest

import lattora_config
import lattora_runs
import placement_file
import scenario_runner as runner

CASES = json.loads((runner.ROOT/'src/test/resources/placement-files.json').read_text(encoding='utf-8'))


def document(case):
    config = json.loads(json.dumps(CASES['config'])) | case.get('config', {})
    for index in (0, 1):
        config['hosts'][index].update(case.get(f'host_{index}', {}))
    return config


class PlacementFile(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.file = self.folder/'now.csv'

    def read(self, case):
        self.file.write_bytes(case['csv'].encode())
        resolved = runner.resolve_config(document(case))
        return placement_file.parse(runner.read_placement(resolved, self.folder), resolved, runner.generated_spec(resolved, 0)['inputs'])

    def test_good_files(self):
        for case in CASES['good']:
            with self.subTest(case['name']):
                self.assertEqual(self.read(case), case['place'])
                resolved = runner.resolve_config(document(case))
                found = placement_file.overloads(case['place'], runner.generated_spec(resolved, 0)['inputs'])
                self.assertEqual([[host, *load] for host, load in found.items()], case.get('overloads', []))
                self.assertEqual('cpu_overload' in resolved['placement'], placement_file.allowed_load(resolved) > 100)

    def test_wrong_files_and_configurations(self):
        for case in CASES['wrong']:
            with self.subTest(case['name']), self.assertRaises(runner.ConfigError) as caught:
                self.read(case)
            self.assertEqual(str(caught.exception), case['error'], case['name'])
        for case in CASES['wrong_config']:
            with self.subTest(case['name']), self.assertRaises(runner.ConfigError) as caught:
                runner.resolve_config(document(case))
            self.assertEqual(str(caught.exception), case['error'], case['name'])

    def test_the_worst_hosts_come_first_and_never_look_better_than_they_are(self):
        resolved = {'hosts': [{'count': 5, 'names': ['a', 'b', 'c', 'd', 'e']}]}
        loads = {0: (1001, 1000), 1: (4000, 1000), 2: (1500, 1000), 3: (3000, 2000), 4: (1300, 1000)}
        exact = lambda loads: {host: (*load, 100 * load[0]) for host, load in loads.items()}
        crowd = placement_file.Crowd(exact(loads), resolved)
        found = crowd.hosts
        self.assertEqual([('b', 400, 25), ('c', 150, 66), ('d', 150, 66), ('e', 130, 76), ('a', 101, 99)], [(host['name'], host['cpu_percent'], host['vms_get_percent']) for host in found])
        text = crowd.text()
        self.assertTrue(text.startswith('Your placement (Given) overloads 5 of 5 hosts. This is what their VMs need of the CPU, the worst first: b 400 %, c 150 %, d 150 % and 2 more. On b they get 25 % of what they '
                                        'need, and work that runs all the time takes up to 4 times as long, if all of them slow down equally.'), text)
        del loads[0], loads[4]
        self.assertIn('the worst first: b 400 %, c 150 % and d 150 %. On b', placement_file.Crowd(exact(loads), resolved).text())
        nameless = placement_file.Crowd({7: (1300, 1000, 130000)}, {'hosts': [{'count': 1200}]})
        self.assertIn('overloads 1 of 1,200 hosts: the VMs on host 7 need 130 % of its CPU. They get 76 %', nameless.text())
        self.assertEqual([], nameless.lines('see there'))
        self.assertNotIn('hosts_at_limit', nameless.facts())
        # Many hosts: every one has a line, up to a limit, and the text says where the others are.
        many = placement_file.Crowd({host: (1100 + host, 1000, 100 * (1100 + host)) for host in range(25)}, {'hosts': [{'count': 30}]})
        lines = many.lines('see there')
        self.assertEqual(('  host 24: 113 %, 88 %', '  and 5 more: see there', 22), (lines[1], lines[-1], len(lines)))
        self.assertEqual((20, 25, 25), (len(many.facts(20)['overloaded_hosts']), many.facts(20)['overloaded_hosts_total'], len(many.facts()['overloaded_hosts'])))

    def test_a_host_that_only_the_rounding_puts_above_its_cpu(self):
        resolved = {'hosts': [{'count': 4, 'names': ['a', 'b', 'c', 'd']}]}
        full = (1050, 1000, 99_750)
        self.assertEqual('Your placement (Given) overloads no host, but 1 of 4 hosts is at its limit only through the rounding: Lattora rounds what each core needs up to a multiple of 8 MIPS. '
                         'The VMs on b really need 99.75 % of its CPU. So Lattora cannot simulate it.',
                         placement_file.Crowd({1: full}, resolved).text())
        self.assertIn('but 2 of 4 hosts are at their limit only through the rounding: Lattora rounds what each core needs up to a multiple of 8 MIPS. This is what their VMs really need of the CPU: '
                      'd 100 % and b 99.75 %. So', placement_file.Crowd({1: full, 3: (1008, 1000, 100_000)}, resolved).text())
        crowd = placement_file.Crowd({1: full, 0: (1304, 1000, 130_010)}, resolved)
        self.assertTrue(crowd.text().startswith('Your placement (Given) overloads 1 of 4 hosts: the VMs on a need 131 % of its CPU. They get 76 % of what they need, and work that runs all the time takes up to 1.31 times as long,'))
        self.assertTrue(crowd.text().endswith('equally. At the limit only through the rounding to 8 MIPS for each core, with what the VMs really need: b 99.75 %.'))
        self.assertEqual((['a'], 1, ['b'], 1), ([host['name'] for host in crowd.facts()['overloaded_hosts']], crowd.facts()['overloaded_hosts_total'], [host['name'] for host in crowd.facts()['hosts_at_limit']],
                                               crowd.facts()['hosts_at_limit_total']))
        self.assertEqual((100, 100), (crowd.at_limit[0]['cpu_percent'], crowd.at_limit[0]['vms_get_percent']))

    def test_only_a_real_lack_is_a_proof_that_no_placement_can_exist(self):
        """Lattora counts what a run counts. If the VMs would fit without the rounding, it says that, and what they really need."""
        case = next(case for case in CASES['wrong'] if case['name'] == 'only the rounding is too much for all hosts together')
        for use, given, start in ((.01, True, 'The VMs really need 1.5 % of the CPU of all hosts together, but after the rounding to 8 MIPS for each core it is too much, so Lattora finds no placement: '),
                                  (.01, False, 'The VMs really need 1.5 % of the CPU of all hosts together, but after the rounding to 8 MIPS for each core it is too much, so Lattora finds no placement: '),
                                  (1.0, True, 'No placement without overload can exist: '), (1.0, False, 'No placement can exist: ')):
            with self.subTest(use=use, given=given):
                config = document(case) | {'workload': {'utilization': use, 'release_seconds': 0.0}} | ({'placement': {'file': 'now.csv', 'cpu_overload': 2}} if given else {'algorithms': ['FirstFit']})
                if not given:
                    del config['placement']
                self.file.write_text(case['csv'])
                (self.folder/'c.json').write_text(json.dumps(config))
                options = runner.parse_args(['--config', str(self.folder/'c.json')])
                proofs, crowd = runner.feasibilities(options.resolved), runner.planned_overload(options)
                reason = 'replication 0 total mips demand 24 exceeds total host mips capacity 16' + f' at utilization {use:g}'
                self.assertEqual(('INFEASIBLE_PROVED', reason), (proofs[0]['kind'], proofs[0]['reason']))
                self.assertEqual(start + reason, runner.infeasible_text(options.resolved, proofs[0], given))
                with self.assertRaises(lattora_config.Failure) as caught:
                    lattora_config.feasible(proofs, options.resolved, crowd)
                self.assertEqual(start + reason, caught.exception.message)
                data = {'state': 'failed', 'profile': 'scenario', 'status': 'failed', 'exit_code': 1, 'error': '', 'error_code': 'INFEASIBLE', 'feasibility': proofs, 'resolved_config': options.resolved}
                self.assertEqual((start if use < 1 else '') + reason, lattora_runs.problem(data).message)
        self.assertEqual(('', '', ', after the rounding to 8 MIPS for each core'), tuple(placement_file.none_after(cpu) for cpu in (None, {'utilizationPercent': 100}, {'utilizationPercent': 7})))

    def test_text_and_size(self):
        resolved = runner.resolve_config(document({}))
        for data, message in ((b'vm_id,host_id\n\xff,0\n', '^placement must be UTF-8 text; in Excel, save it as CSV UTF-8$'), (b'\xff\xfev\0m\0', 'placement must be UTF-8 text')):
            self.file.write_bytes(data)
            with self.assertRaisesRegex(runner.ConfigError, message):
                runner.read_placement(resolved, self.folder)
        os.truncate(self.file, 32 * 1024 * 1024 + 1)
        with self.assertRaisesRegex(runner.ConfigError, 'placement must be at most 32 MiB'):
            runner.read_placement(resolved, self.folder)

    def test_only_a_regular_file_is_read(self):
        resolved = runner.resolve_config(document({}))
        for make in (lambda: None, self.file.mkdir, lambda: (self.file.rmdir(), os.mkfifo(self.file))):
            make()
            with self.assertRaises(runner.UnreadableConfig) as caught:
                runner.read_placement(resolved, self.folder)
            self.assertEqual(str(caught.exception), 'placement.file is missing or unreadable: now.csv')
        for case in CASES['unreadable']:
            with self.subTest(case['name']), self.assertRaises(runner.UnreadableConfig) as caught:
                runner.read_placement(runner.resolve_config(document(case)), self.folder)
            self.assertEqual(str(caught.exception), case['error'], case['name'])
        self.file.unlink()
        (self.folder/'real.csv').write_text(CASES['good'][0]['csv'])
        self.file.symlink_to('real.csv')
        self.assertEqual(runner.read_placement(resolved, self.folder), CASES['good'][0]['csv'].encode())


if __name__ == '__main__':
    unittest.main()
