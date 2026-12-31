"""Runs read from their folders: the state of each, its numbers, and no number where the text output gives none."""
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import dynamic_runner as dynamic
import lattora_json
import lattora_runs as runs
import research_runner as shared
from test_apart import setUpModule
import test_cloudsim_results
import test_dynamic_runner

HOLDER = '''import sys
sys.path.insert(0, {scripts!r})
from pathlib import Path
import research_runner as shared
folder = Path({folder!r})
control = shared.ProcessControl(shared.Dashboard(plain=True, stream=sys.stderr), folder)
control.install()
control.own(folder, {{}})
try:
    control.run([sys.executable, "-c", "import os, time; print(os.getpid(), flush=True); time.sleep({seconds})"], folder/"java.log", "production")
except shared.Interrupted:
    pass
shared.finish(control, {{}}, 0)
print("released", flush=True)
sys.stdin.read()
'''


class RunFolder(unittest.TestCase):
    """One complete dynamic run of the stand-in engine, copied for every test."""
    @classmethod
    def setUpClass(cls):
        fixture = test_dynamic_runner.DynamicRunnerTest()
        fixture.setUp()
        cls.addClassCleanup(fixture.doCleanups)
        code, _, cls.original, _ = fixture.run_with('complete', '--config', str(fixture.write()))
        assert code == 0

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.output = Path(folder.name).resolve()/'results'
        self.folder = self.output/self.original.name
        shutil.copytree(self.original, self.folder)
        data = json.loads((self.folder/'runner.json').read_text())
        self.save(json.loads(json.dumps(data).replace(str(self.original), str(self.folder))))

    def save(self, data=None, **changes):
        path = self.folder/'runner.json'
        path.write_text(json.dumps({**(data or json.loads(path.read_text())), **changes}))

    def unfinished(self, status='production'):
        self.save(status=status, exit_code=None, finished_at=None, validation='NOT_RUN')

    def read(self):
        return runs.read(self.folder)


class StateTest(RunFolder):
    def hold(self, seconds=60):
        """Another process that owns the run and has a child, as a runner with Java. Returns it and the process ID of the child."""
        log = self.folder/'java.log'
        log.unlink(missing_ok=True)
        source = HOLDER.format(scripts=str(Path(runs.__file__).parent), folder=str(self.folder), seconds=seconds)
        holder = subprocess.Popen([sys.executable, '-B', '-c', source], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(holder.communicate)
        self.addCleanup(holder.kill)
        self.until(lambda: log.is_file() and log.read_text().endswith('\n'))
        child = int(log.read_text())
        self.addCleanup(self.end, child)
        return holder, child

    def end(self, process):
        try:
            os.kill(process, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def until(self, true, seconds=20):
        end = time.monotonic() + seconds
        while not true():
            self.assertLess(time.monotonic(), end, 'it took too long')
            time.sleep(.02)

    def test_a_finished_runner_frees_its_lock(self):
        self.assertTrue((self.folder/'run.lock').is_file())
        self.assertIs(False, runs.locked(self.folder))
        self.assertEqual('complete', self.read()['state'])

    def test_a_killed_runner_is_lost_when_its_child_has_ended_too(self):
        self.unfinished()
        holder, child = self.hold()
        self.assertEqual('running', self.read()['state'])
        self.assertTrue(runs.works(self.read()))
        self.assertEqual('RUN_NOT_COMPLETE', runs.problem(self.read()).code)
        holder.kill()
        holder.wait()
        seen = self.read()
        self.assertEqual(('lost', True), (seen['state'], seen['abandoned']), 'the child still works, but the run can give no result')
        self.assertFalse(runs.works(seen))
        problem = runs.problem(seen)
        self.assertEqual('RUN_LOST', problem.code)
        self.assertIn(f'process {child} ', problem.message)
        self.assertIn(f'kill {child}', problem.fix)
        self.end(child)
        self.until(lambda: not self.read()['abandoned'])
        self.assertEqual('lost', self.read()['state'])
        self.assertFalse(runs.works(seen), 'what was seen stays true when the process ends a moment later')
        self.assertEqual('RUN_LOST', runs.problem(seen).code)
        self.assertNotIn(str(child), runs.problem(self.read()).message + runs.problem(self.read()).fix)

    def test_a_normal_end_and_a_cancel_free_the_lock_at_once(self):
        for seconds, stop in ((1, lambda holder: None), (60, lambda holder: holder.send_signal(signal.SIGTERM))):
            with self.subTest(seconds=seconds):
                holder, _ = self.hold(seconds)
                self.assertIs(True, runs.locked(self.folder))
                stop(holder)
                self.assertEqual('released\n', holder.stdout.readline())
                self.assertIs(False, runs.locked(self.folder), 'the runner itself still lives')

    def test_a_run_of_another_computer_is_never_called_lost(self):
        self.unfinished()
        self.save(host='another-computer')
        self.assertEqual('unknown', self.read()['state'])
        self.hold()
        self.assertEqual('running', self.read()['state'], 'a lock that is held says enough')

    def test_the_states_of_a_working_run(self):
        self.hold()
        for status, state in (('preflight', 'preparing'), ('build', 'preparing'), ('calibration-50', 'running'), ('production', 'running'),
                              ('smoke', 'running'), ('production-validation', 'validating'), ('validation', 'validating')):
            self.unfinished(status)
            self.assertEqual(state, self.read()['state'], status)

    def test_progress_comes_from_the_rows_that_exist(self):
        self.unfinished()
        self.hold()
        now = runs.progress(self.read())
        self.assertEqual(('production', 2), (now['stage'], now['total']))
        self.assertGreaterEqual(now['last_sign_of_life_s'], 0)

    def test_a_run_of_an_older_version_without_an_end_is_unknown(self):
        self.unfinished()
        (self.folder/'run.lock').unlink()
        self.assertEqual('unknown', self.read()['state'])

    def test_a_runner_that_ends_between_the_two_looks_is_not_lost(self):
        self.unfinished()
        before, after = json.loads((self.folder/'runner.json').read_text()), {'exit_code': 0, 'status': 'complete'}
        with patch.object(runs, 'metadata', side_effect=[before, {**before, **after}]):
            self.assertEqual('complete', self.read()['state'])

    def test_reading_changes_nothing_and_works_without_write_permission(self):
        before = {path: path.stat().st_mtime_ns for path in self.output.rglob('*')}
        (self.folder/'run.lock').chmod(0o444)
        self.folder.chmod(0o555)
        self.addCleanup(self.folder.chmod, 0o755)
        runs.result(self.read())
        self.assertIs(False, runs.locked(self.folder))
        self.assertEqual(before, {path: path.stat().st_mtime_ns for path in self.output.rglob('*')})

    def test_ends(self):
        for status, code, state, name in (('failed', 1, 'failed', 'FAILED'), ('timeout', 124, 'time_limit', 'TIME_LIMIT'),
                                          ('interrupted', 143, 'cancelled', 'CANCELLED')):
            self.save(status=status, exit_code=code, error='It stopped')
            problem = runs.problem(self.read())
            self.assertEqual((state, name, code), (self.read()['state'], problem.code, problem.exit))
            self.assertEqual('none', runs.result(self.read())['claims']['kind'])


class FindTest(RunFolder):
    def found(self, name, output=True):
        return runs.find(str(name), self.output if output else None)['output_directory']

    def test_names(self):
        for name in (self.folder.name, self.folder.name.rpartition('-')[2], 'latest', self.folder, self.folder/'production/artifacts'):
            self.assertEqual(str(self.folder), self.found(name), name)
        os.chdir(self.enterContext(tempfile.TemporaryDirectory(dir=self.output.parent)))
        self.addCleanup(os.chdir, runs.context.ROOT)
        shutil.copytree(self.output, 'lattora-results')
        self.assertEqual(str(Path('lattora-results').resolve()/self.folder.name), self.found(self.folder.name, output=False))

    def test_wrong_names(self):
        for name in ('nope', '..', '/', ''):
            with self.subTest(name=name), self.assertRaises(lattora_json.Failure) as caught:
                self.found(name)
            self.assertEqual('RUN_NOT_FOUND', caught.exception.code)
        shutil.copytree(self.folder, self.output/('scenario-1-' + self.folder.name.rpartition('-')[2]))
        with self.assertRaises(lattora_json.Failure) as caught:
            self.found(self.folder.name.rpartition('-')[2])
        self.assertEqual('RUN_AMBIGUOUS', caught.exception.code)

    def test_other_folders_are_not_runs(self):
        for name, text in (('validate-1', '{"action": "validate", "profile": "dynamic"}'), ('odd', '[]'), ('broken', '{'), ('check-1', '{"status": "checked"}')):
            (self.output/name).mkdir()
            (self.output/name/'runner.json').write_text(text)
        (self.output/'link').symlink_to(self.folder)
        self.assertEqual([str(self.folder)], [data['output_directory'] for data in runs.every(self.output)])


class ResultTest(RunFolder):
    def cases(self, change):
        """Change rows of a run and make its hashes fit again, as a different but consistent run."""
        run = Path(json.loads((self.folder/'runner.json').read_text())['run_directory'])
        path = run/'raw/vms.csv'
        path.write_text(change(path.read_text()))
        manifest = json.loads((run/'run.json').read_text())
        manifest['files']['raw/vms.csv'] = shared.sha256(path)
        (run/'run.json').write_text(json.dumps(manifest))

    def test_the_saving_is_that_of_the_text(self):
        found = runs.result(self.read())
        pair, = found['comparisons']
        text = dynamic.table(self.read()['results'])
        self.assertTrue(pair['same_outcome'])
        self.assertEqual(0, pair['saving_kj'])
        self.assertIn('Drain against None: the same energy (same outcome for every VM)', text)
        self.assertEqual((1, 1), (found['overall'][0]['replications'], found['overall'][0]['replications_with_same_outcome']))

    def test_no_saving_if_one_vm_ended_differently(self):
        def reject(text):
            lines = text.splitlines(keepends=True)
            place = next(index for index, line in enumerate(lines) if line.startswith('0,Drain,'))
            fields = lines[place].split(',')
            fields[3] = 'REJECTED' if fields[3] != 'REJECTED' else 'FINISHED'
            return ''.join([*lines[:place], ','.join(fields), *lines[place + 1:]])
        self.cases(reject)
        with patch.object(runs, 'build_result_summary', return_value={'error': None, 'algorithms': [1]}):
            found = runs.result(self.read())
        for pair in (*found['comparisons'], *found['overall']):
            self.assertEqual((None, None, ['UNEQUAL_WORK']), (pair['saving_kj'], pair['saving_percent'], pair['cautions']))
        self.assertIn('UNEQUAL_WORK', found['cautions'])
        self.assertIn('no saving', ' '.join(found['claims']['say']))

    def test_changed_files_give_no_numbers(self):
        run = Path(json.loads((self.folder/'runner.json').read_text())['run_directory'])
        for name in ('raw/cases.csv', 'raw/vms.csv'):
            text = (run/name).read_text()
            (run/name).write_text(text.replace('Drain', 'drain'))
            with self.subTest(name=name), self.assertRaises(lattora_json.Failure) as caught:
                runs.result(self.read())
            self.assertEqual('VALIDATION_FAILED', caught.exception.code)
            (run/name).write_text(text)
        runs.result(self.read())

    def test_the_command_that_repeats_a_run_needs_the_same_input(self):
        own = self.output.parent/'my input'
        copy = Path(self.read()['request_file'])
        shutil.copytree(copy.parent, own)
        path = own/copy.name
        self.save(config_file=str(path))
        self.assertIn(shlex.quote(str(path)), runs.repeat(self.read())[0], 'first the file of the user')
        path.write_text('{}')
        self.assertIn(shlex.quote(str(copy)), runs.repeat(self.read())[0], 'then the copy in the run')
        shutil.copy(copy, path)
        self.save(config_file=None, request_file=str(path))     # An older version kept no copy.
        for changed in (own/'traces/vms.csv', path):
            text = changed.read_bytes()
            for other in (text + b' ', None):
                changed.unlink() if other is None else changed.write_bytes(other)
                again, why = runs.repeat(self.read())
                self.assertIsNone(again, changed.name)
                self.assertIn(self.read()['run_directory'], why, 'where the copy is')
            changed.write_bytes(text)
        self.assertIsNone(runs.repeat(self.read())[1])

    def test_a_stress_run_with_its_own_size_does_not_have_the_name_of_a_preset(self):
        for preset, size, name in (('small', {'vms': 2000, 'hosts': 400}, '2000 VMs, 400 hosts'), ('small', {'vms': 500, 'hosts': 100}, 'small'),
                                   (None, {'vms': 500, 'hosts': 100}, '500 VMs, 100 hosts'), ('gone', {'vms': 5, 'hosts': 2}, '5 VMs, 2 hosts'), ('medium', None, 'medium')):
            self.assertEqual(name, runs.name_of({'profile': 'stress', 'arguments': ['--preset', preset] if preset else [], 'effective_config': size}))
        self.assertEqual('own', runs.name_of({'profile': 'dynamic', 'arguments': ['--preset', 'day-planners'], 'changes': ['name=own'], 'resolved_config': {'name': 'own'}}))
        self.assertEqual('own', runs.name_of({'profile': 'dynamic', 'arguments': ['--config', 'a.json'], 'resolved_config': {'name': 'own'}}))

    def test_an_input_that_cannot_be_read_does_not_hide_the_result(self):
        with patch.object(runs.shared, 'sha256', side_effect=PermissionError):
            again, why = runs.repeat(self.read())
        self.assertIsNone(again)
        self.assertIn('gone or has changed', why)

    def test_a_preset_of_another_version_is_not_the_same_experiment(self):
        name, document = 'day-hosts-off', dynamic.preset_config('day-hosts-off')
        copy = Path(self.read()['run_directory'])/'config/requested.json'
        copy.write_bytes(runs.scenario.request_bytes(document))
        self.save(arguments=['--preset', name], request_file=None, config_sha256=shared.sha256(copy), resolved_config={})
        self.assertIn('--preset ' + name, runs.repeat(self.read())[0])
        with patch.dict(dynamic.PRESETS, {name: {**document, 'master_seed': 1}}):
            self.assertIn(shlex.quote(str(copy)), runs.repeat(self.read())[0], 'the run kept its own configuration')
            copy.unlink()
            self.assertIsNone(runs.repeat(self.read())[0])

    def test_a_properties_file_needs_the_recorded_seed_and_log_level(self):
        path = self.output/'my.properties'
        data = {'profile': 'smoke', 'arguments': ['--config', str(path)], 'invocation': {'effective_config': {'master.seed': '77', 'log.level': 'INFO'}}}
        for text, same in (('master.seed=77\n', True), ('# a note\nlog.level = INFO\nmaster.seed: 77', True), ('master.seed=78\n', False),
                           ('master.seed=77\nlog.level=DEBUG\n', False), ('nonsense', False), (None, False)):
            path.unlink(missing_ok=True) if text is None else path.write_text(text)
            again, why = runs.repeat(data)
            self.assertEqual((same, not same), (bool(again), bool(why)), text)
        self.assertIn('master.seed=77', why)
        copy = self.output/'request.properties'
        copy.write_text('master.seed=77')
        self.assertIn(str(copy), runs.repeat({**data, 'request_file': str(copy)})[0])

    def test_a_number_that_is_not_finite_is_damage(self):
        self.save(heap_mib=float('nan'))
        self.assertEqual('complete', self.read()['state'])
        with self.assertRaises(lattora_json.Failure) as caught:
            runs.result(self.read())
        self.assertEqual('VALIDATION_FAILED', caught.exception.code)

    def test_a_partial_replay_is_named(self):
        for text, expected in (('', 'none'), ('REPLAYED 4 searches', 'full'), ('REPEATED 6 of 6 cases with equal rows', 'full'),
                               ('CHECKED, NOT REPLAYED: replaying needs up to 9 steps', 'partial'), ('CHECKED: this run contains no search to replay', 'full'),
                               ('REPEATED 4 of 18 cases with equal rows and 14 by following some recorded plans; search rounds: 152 repeated, 667 only checked', 'partial'),
                               ('REPEATED 6 of 6 cases with equal rows; search rounds: 9 repeated, 0 only checked', 'full')):
            self.save(production={'replay': text})
            claims = runs.claims(self.read())
            self.assertEqual(expected, claims['replay'], text)
            self.assertEqual(expected != 'full', 'Every search was repeated' in claims['do_not_say'])

    def test_a_saving_of_some_replications_says_how_many(self):
        same = {'algorithm': 'Drain', 'against': 'None', 'replications': 3, 'replications_with_same_outcome': 2, 'saving_kj': 1.0, 'saving_percent': 1.32,
                'work_done_difference_percent': 0.0, 'work_done_mean_absolute_difference_percent': 10.0, 'cautions': ['PARTLY_EQUAL_WORK', 'UNEQUAL_PROGRESS']}
        with patch.object(dynamic, 'comparison_facts', return_value=([same], [])):
            found = runs.result(self.read())
        self.assertIn('in 2 of 3 replications', ' '.join(found['claims']['say']))
        self.assertIn('work_done_mean_absolute_difference_percent', ' '.join(found['claims']['say']))
        self.assertEqual({'PARTLY_EQUAL_WORK', 'UNEQUAL_PROGRESS'}, found['cautions'].keys())

    def test_a_diagnostic_run_says_so(self):
        for diagnostic in (True, False):
            self.save(diagnostic=diagnostic)
            self.assertEqual(diagnostic, 'diagnostic' in ' '.join(runs.result(self.read())['claims']['say']))


class StaticResultTest(unittest.TestCase):
    def result(self, prepare=lambda fixture: None):
        fixture = test_cloudsim_results.ResultSummaryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        prepare(fixture)
        (fixture.root/'runner.json').write_text(json.dumps(fixture.meta))
        return runs.result(runs.read(fixture.root))

    def test_a_stress_run(self):
        found = self.result()
        self.assertEqual([('HO', 0.1), ('GA', 0.12), ('FirstFit', 0.13), ('BestFit', 0.13)],
                         [(row['name'], row['energy_kj_mean']) for row in found['algorithms']])
        self.assertEqual(('descriptive', 12, 'none'), (found['claims']['kind'], found['run']['elapsed_s'], found['claims']['replay']))
        self.assertIn('Every search was repeated', found['claims']['do_not_say'])
        self.assertNotIn('decisions', found)

    def test_a_research_run_gives_its_recorded_decisions(self):
        found = self.result(lambda fixture: fixture.frozen('research'))
        self.assertEqual({'NO_CLAIM'}, {row['decision'] for row in found['decisions']})
        self.assertEqual((18, 12, 'research'), (len(found['decisions']), len(found['algorithms']), found['claims']['kind']))
        self.assertLess(len(json.dumps(found)), 16 * 1024)
        said = lambda claims: any('decisions: CLAIM' in line for line in claims['say'])
        self.assertTrue(said(found['claims']))
        found = self.result(lambda fixture: (fixture.frozen('research'), fixture.meta.update(diagnostic=True)))
        self.assertFalse(said(found['claims']))
        self.assertIn('CLAIM and NO_CLAIM', ' '.join(found['claims']['do_not_say']))

    def test_a_run_that_is_impossible_names_the_overloaded_hosts(self):
        data = {'state': 'failed', 'profile': 'scenario', 'status': 'failed', 'exit_code': 1, 'error': 'No placement can exist', 'error_code': 'INFEASIBLE',
                'feasibility': [{'kind': 'INFEASIBLE_PROVED', 'reason': 'replication 0 total mips demand 2 exceeds total host mips capacity 1'}], 'your_placement': 'Your placement (Given) overloads 1 of 2 hosts: ...'}
        found = runs.problem(data)
        self.assertEqual(('INFEASIBLE', 'replication 0 total mips demand 2 exceeds total host mips capacity 1'), (found.code, found.message))
        self.assertEqual('Use more or larger hosts, or fewer or smaller VMs. Your placement (Given) overloads 1 of 2 hosts: ...', found.fix)
        del data['your_placement']
        self.assertEqual('Use more or larger hosts, or fewer or smaller VMs.', runs.problem(data).fix)

    def test_means_of_algorithms_that_placed_other_workloads(self):
        summary = {'error': None, 'notes': [], 'algorithms': [
            {'algorithm': name, 'scenario': '-', 'cases': cases, 'energy_j': 1.0, 'sla': 0.0, 'runtime_ms': 1.0} for name, cases in (('FirstFit', 4), ('GA', 6))]}
        for name, missing in (('scenario', True), ('smoke', False)):
            data = {'profile': name, 'state': 'complete', 'validation': 'PASS', 'output_directory': '/run'}
            with patch.object(runs, 'build_result_summary', return_value=summary), patch.object(runs, 'workload', return_value={'replications': 6}), \
                 patch.object(runs, 'hosts_in_use', return_value={}):
                found = runs.result(data)
            self.assertEqual([2, 0] if missing else [0, 0], [row['without_placement'] for row in found['algorithms']])
            self.assertEqual(missing, 'did not place the same workloads' in ' '.join(found['claims']['do_not_say']))


class LogTest(RunFolder):
    def test_the_data_in_a_progress_line_is_left_out(self):
        (self.folder/'console.log').write_text("[production] {'done': 1, 'detail': 'it\\'s case 1', 'extra_lines': ['x']}\n[odd] {'broken\n[none] {'done': 1}\n")
        self.assertEqual(["[production] it's case 1", "[odd] {'broken", "[none] {'done': 1}"], runs.log(self.read(), 'FAILED')[2])

    def test_repeated_progress_is_one_line_and_the_list_is_short(self):
        (self.folder/'console.log').write_text('start\n' + ''.join(f'done {number}/900\n' for number in range(900)) + '\x1b[31mend\n')
        part, name, lines, total = runs.log(self.read(), 'FAILED')
        self.assertEqual(('console', str(self.folder/'console.log'), ['start', 'done 899/900'], 3), (part, name, lines[:2], total))
        self.assertNotIn('\x1b', ''.join(lines))
        (self.folder/'console.log').write_text(''.join(f'{chr(97 + number % 26) * (number + 1)}\n' for number in range(90)))
        shown, total = runs.log(self.read(), 'FAILED')[2:]
        self.assertEqual((runs.SHOWN, 90), (len(shown), total))

    def test_a_working_run_shows_the_step_that_works_now(self):
        """The log of an earlier step says nothing about this one."""
        for number, (name, text) in enumerate((('calibration-50/java.log', 'pilot'), ('production/java.log', ''), ('console.log', 'now'))):
            path = self.folder/name
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)
            os.utime(path, (number, number))
        data = {**self.read(), 'state': 'running', 'status': 'production'}
        self.assertEqual(('console', ['now']), runs.log(data)[::2])
        self.assertEqual(('engine', ['pilot']), runs.log(data, part='engine')[::2])
        self.assertEqual(('build', None, [], 0), runs.log(data, part='build'))
        self.assertEqual(('engine', ['pilot']), runs.log({**data, 'state': 'failed'}, 'ENGINE_FAILED')[::2], 'for a run that failed it is the last text of the engine')
        (self.folder/'production/java.log').write_text('case 1')
        self.assertEqual(('engine', ['case 1']), runs.log(data)[::2])


if __name__ == '__main__':
    unittest.main()
