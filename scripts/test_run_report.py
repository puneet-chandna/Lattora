"""The report command: same bytes twice, the run stays unchanged, and refusals that write nothing."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import dynamic_validator
import lattora
import run_report
from test_apart import setUpModule
import test_scenario_validator
from test_dynamic_validator import busy_config, rehash, write_run


def tree(directory):
    return {path.relative_to(directory).as_posix(): path.read_bytes() for path in sorted(directory.rglob('*')) if path.is_file()}


class ReportCommandTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.original = Path(folder.name) / 'original'
        write_run(cls.original, busy_config())

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.run_directory = self.folder / 'run'
        shutil.copytree(self.original, self.run_directory)
        self.output = self.folder / 'run-report'

    def report(self, *options, directory=None):
        with contextlib.redirect_stdout(io.StringIO()):
            return run_report.main([str(directory or self.run_directory), *map(str, options)])

    def test_the_path_of_the_report_is_shown_without_control_characters(self):
        with patch.object(run_report, 'make', return_value=Path('/a\x1b[31m\x07b')), contextlib.redirect_stdout(io.StringIO()) as out:
            run_report.main([str(self.run_directory)])
        self.assertIn('Report: /a b/report.html', out.getvalue())
        self.assertNotRegex(out.getvalue(), '[\x1b\x07]')

    def refused(self, message, *options, directory=None):
        before = tree(self.folder)
        with self.assertRaisesRegex(ValueError, message):
            self.report(*options, directory=directory)
        self.assertEqual(before, tree(self.folder))

    def manifest(self, **changes):
        path = self.run_directory / 'run.json'
        path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))

    def test_files_hashes_and_unchanged_run(self):
        before = tree(self.run_directory)
        self.assertEqual(0, self.report())
        self.assertEqual(before, tree(self.run_directory))
        files = tree(self.output)
        manifest = json.loads(files.pop('manifest.json'))
        hashes = lambda found: {name: hashlib.sha256(data).hexdigest() for name, data in found.items()}
        self.assertEqual((hashes(before), hashes(files)), (manifest['inputs'], manifest['outputs']))
        self.assertEqual(('dynamic', 'None', 18), (manifest['kind'], manifest['settings']['baseline'], manifest['settings']['seed']))
        self.assertTrue({'report.html', 'report.md', 'evidence.json', 'tables/cases.csv', 'tables/comparisons.csv'} <= files.keys())
        self.assertFalse(any(str(self.folder).encode() in data for data in files.values()))
        self.assertEqual({'run', 'run-report'}, {path.name for path in self.folder.iterdir()})

    def test_the_same_run_gives_the_same_bytes(self):
        self.report()
        self.report('--output', self.folder / 'other/place')
        self.assertEqual(tree(self.output), tree(self.folder / 'other/place'))

    def test_a_scenario_run(self):
        fixture = test_scenario_validator.ScenarioValidatorTest('test_synthesized_fixture_validates')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        before = tree(fixture.directory)
        output = self.folder / 'scenario'
        self.assertEqual(0, self.report('--output', output, directory=fixture.directory))
        self.assertEqual(before, tree(fixture.directory))
        self.assertIn('Algorithm', (output / 'report.md').read_text())
        sentence = 'Every VM uses the given 40 % of its CPU all the time, rounded up to a multiple of 8 MIPS for each core.'
        limit = '- Every VM uses the same part of its CPU all the time. Real VMs use more at some times'
        self.assertNotIn(limit, (output / 'report.md').read_text())
        for ratio, warned in ((1.5, False), (4.5, True)):
            fixture.example((0, 1, 1, 2, 2, 3, 3), overcommit={'cpu': ratio}, workload={'utilization': 0.4, 'release_seconds': 0.0})
            self.report('--output', output, '--overwrite', directory=fixture.directory)
            for name in ('report.md', 'report.html'):
                text = (output / name).read_text()
                self.assertIn(f'CPU overcommit {ratio}:1, so a host may give', text)
                self.assertIn(sentence, text)
                self.assertIn(limit.removeprefix('- '), text)
                self.assertEqual(warned, 'Above 4, real VMs often wait' in text)
            answer = (output / 'report.md').read_text().partition('## Short answer')[2].partition('\n## ')[0]
            self.assertIn(f'**CPU overcommit {ratio}:1', answer)
        # Given on an overloaded host is a paragraph and a table of its hosts, and never a baseline.
        fixture.example((0,) * 7, **fixture.CROWDED)
        self.report('--output', output, '--overwrite', directory=fixture.directory)
        text = (output / 'report.md').read_text()
        self.assertIn('overloads 1 of 4 hosts: the VMs on host 0 need 144 % of its CPU', text.partition('## Short answer')[2].partition('\n## ')[0])
        self.assertIn('This run places the same VMs with FirstFit.', text)
        self.assertIn('1 of 2 cases were simulated. Cases of Given: 1. They have a placement for every VM too, but it overloads hosts', text)
        self.assertIn('| Simulated cases | 1 |', text)
        self.assertIn('| Calculated cases | 1 |', text)
        self.assertNotIn('1 of 2 cases have a placement for every VM', text)
        self.assertIn('57,600', text)
        self.assertNotIn('ended without a placement', text)
        with self.assertRaisesRegex(ValueError, 'Given overloads hosts, so it has no watts'):
            self.report('--output', self.folder / 'none', '--baseline', 'Given', directory=fixture.directory)
        self.assertIn('Hosts that Given overloads', text)
        # 24 cores with 1665.36 MIPS each are 99.93 % of the host, and 1672 each are too much for it. That is never called an overload.
        limit = {**fixture.CROWDED, 'vms': [{**vm, 'mips_per_pe': 2056} for vm in fixture.CROWDED['vms']], 'workload': {'utilization': 0.81, 'release_seconds': 0.0}}
        fixture.example((0,) * 7, **limit)
        self.report('--output', output, '--overwrite', directory=fixture.directory)
        text = (output / 'report.md').read_text()
        self.assertIn('at its limit only through the rounding: Lattora rounds what each core needs up to a multiple of 8 MIPS. The VMs on host 0 really need 99.93 % of its CPU.', text)
        self.assertIn('Hosts at their limit with Given only through the rounding', text)
        self.assertNotIn('Overloaded cases', text)
        self.assertIn('but it has hosts at their limit, only through the rounding, so they are calculated and not simulated', text)
        self.assertNotRegex(text, r'(?i)overloads hosts|overloaded hosts|Given overloads|their users wait')
        with self.assertRaisesRegex(ValueError, 'Given has hosts at their limit, only through the rounding, so it has no watts'):
            self.report('--output', self.folder / 'none', '--baseline', 'Given', directory=fixture.directory)
        fixture.example((0,) * 7, **{**fixture.CROWDED, 'algorithms': ['Given']})
        with self.assertRaisesRegex(ValueError, 'Add an algorithm, such as FirstFit'):
            self.report('--output', self.folder / 'none', directory=fixture.directory)
        fixture.example((0, 1, 1, 2, 2, 3, 3))
        with self.assertRaisesRegex(ValueError, 'not in this run'):
            self.report('--output', self.folder / 'none', '--baseline', 'None', directory=fixture.directory)
        self.assertFalse((self.folder / 'none').exists())

    def test_an_existing_folder_is_replaced_only_when_asked_and_only_if_it_is_a_report(self):
        self.report()
        self.refused('exists')
        (self.output / 'report.md').write_text('old')
        self.report('--overwrite')
        self.assertNotEqual('old', (self.output / 'report.md').read_text())
        (self.output / 'my notes.txt').write_text('keep')
        self.refused('my notes.txt', '--overwrite')
        (self.output / 'my notes.txt').unlink()
        (self.output / 'empty').mkdir()
        self.refused('empty', '--overwrite')
        other = self.folder / 'other'
        other.mkdir()
        self.refused('not only a report', '--overwrite', '--output', other)

    def test_a_report_never_goes_into_the_run_or_around_it(self):
        for output in (self.run_directory, self.run_directory / 'raw/report', self.folder):
            self.refused('outside the experiment', '--output', output, '--overwrite')

    def test_a_report_never_goes_into_another_run(self):
        for name in ('run.json', 'runner.json'):
            other = self.folder / f'other {name}'
            other.mkdir()
            (other / name).write_text('{}')
            self.refused('is another run', '--output', other / 'raw/report')
            self.refused('is another run', '--output', other, '--overwrite')

    def test_a_stopped_replacement_keeps_the_old_report(self):
        self.report()
        (self.output / 'report.md').write_text('old')
        rename, moved = Path.rename, []

        def stop(path, target):
            if path.name == 'new' and not moved:
                moved.append(path)
                raise KeyboardInterrupt
            return rename(path, target)
        with patch.object(Path, 'rename', stop), self.assertRaises(KeyboardInterrupt):
            self.report('--overwrite')
        self.assertEqual('old', (self.output / 'report.md').read_text())

    def test_the_printed_command_repeats_a_replayed_report(self):
        self.report('--replay')
        self.assertIn('lattora report RUN_DIRECTORY --replay --output', (self.output / 'report.md').read_text())

    def test_a_run_inside_an_experiment_gets_its_report_next_to_the_experiment(self):
        campaign = self.folder / 'campaign'
        inner = campaign / 'production/artifacts/run'
        shutil.copytree(self.original, inner)
        (campaign / 'runner.json').write_text('{}')
        self.refused('outside the experiment', '--output', inner.with_name('report'), directory=inner)
        self.report(directory=inner)
        self.assertTrue((self.folder / 'campaign-report/report.html').is_file())

    def test_incomplete_runs_are_explained(self):
        self.manifest(state='FAILED', completed_cases=1, error={'code': 'OUTPUT_ERROR', 'message': 'disk is full'})
        self.refused('state is FAILED. 1 of 4 cases were done. Recorded error: OUTPUT_ERROR: disk is full')
        campaign = self.folder / 'campaign'
        campaign.mkdir()
        (campaign / 'runner.json').write_text(json.dumps({'action': 'profile', 'status': 'interrupted', 'error': 'Stopped'}))
        self.refused('status is interrupted. Recorded error: Stopped', directory=campaign)

    def test_other_kinds_of_run_are_refused_with_the_place_to_look(self):
        for kind, message in (('statistics', 'frozen analysis'), ('stress', 'descriptive only')):
            with patch('run_report.run_validation.validation_targets', return_value=[(self.run_directory, kind)]):
                self.refused(message)

    def test_a_changed_result_gives_no_report(self):
        cases = self.run_directory / 'raw/cases.csv'
        lines = cases.read_text().splitlines()
        cases.write_text('\n'.join([lines[0], lines[2], lines[1], *lines[3:]]) + '\n')
        rehash(self.run_directory)
        self.refused('did not validate')

    def test_a_run_that_changes_during_the_report_gives_no_report(self):
        original = dynamic_validator.validate

        def change(run, replay):
            result = original(run, replay)
            path = run / 'timing/decisions.csv'
            path.write_text(path.read_text() + '\n')
            return result
        with patch('dynamic_validator.validate', change), self.assertRaisesRegex(ValueError, 'changed while'):
            self.report()
        self.assertFalse(self.output.exists())

    def test_the_lattora_command(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(0, lattora.main(['report', str(self.run_directory)]))
            self.assertEqual(1, lattora.main(['report', str(self.run_directory)]))
            self.assertEqual(1, lattora.main(['report', str(self.folder / 'missing')]))
        self.assertIn('--overwrite', errors.getvalue())
        self.assertIn('Not a directory', errors.getvalue())


if __name__ == '__main__':
    unittest.main()
