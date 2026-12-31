"""The reader of a placement made outside Lattora. PlacementFileTest gives the same files to the engine."""
import json
import os
from pathlib import Path
import tempfile
import unittest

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
        found = placement_file.overloaded_hosts(loads, resolved)
        self.assertEqual([('b', 400, 25), ('c', 150, 66), ('d', 150, 66), ('e', 130, 76), ('a', 101, 99)], [(host['name'], host['cpu_percent'], host['vms_get_percent']) for host in found])
        text = placement_file.overload_text(found, 1200)
        self.assertTrue(text.startswith('Your placement (Given) overloads 5 of 1,200 hosts. This is what their VMs need of the CPU, the worst first: b 400 %, c 150 %, d 150 % and 2 more. On b they get 25 % of what they '
                                        'need, and work that runs all the time takes up to 4 times as long, if all of them slow down equally.'), text)
        self.assertIn('the worst first: b 400 %, c 150 % and d 150 %. On b', placement_file.overload_text(found[:3], 5))
        nameless = placement_file.overloaded_hosts({7: (1300, 1000)}, {'hosts': [{'count': 9}]})
        self.assertIn('overloads 1 of 9 hosts: the VMs on host 7 need 130 % of its CPU. They get 76 %', placement_file.overload_text(nameless, 9))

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
