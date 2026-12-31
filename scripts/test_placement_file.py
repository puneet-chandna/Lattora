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
