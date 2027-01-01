"""The commands with --json: one object on stdout for every end, exact error codes, and nothing changed without --json."""
import argparse
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
import errno
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import cloudsim
import lattora
import lattora_commands as commands
import lattora_context as context
import lattora_json
import lattora_runs as runs
import placement_comparison
import scenario_runner as scenario
from test_apart import setUpModule
import test_lattora_cli
import test_lattora_runs
import test_scenario_validator


class Call(unittest.TestCase):
    def call(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors), patch('builtins.input', side_effect=AssertionError('a prompt')):
            try:
                code = lattora.main(list(map(str, arguments)))
            except SystemExit as stop:
                code = stop.code
        return code, output.getvalue(), errors.getvalue()

    def folder_for_files(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name).resolve()

    def frame(self, *arguments):
        code, output, errors = self.call(*arguments, '--json')
        self.assertEqual(1, output.count('\n'), output)
        self.assertTrue(output.endswith('\n'))
        found = json.loads(output, parse_constant=self.fail)
        self.assertEqual({'schema_version', 'kind', 'ok', 'warnings', 'next', 'data' if found['ok'] else 'error'}, found.keys())
        self.assertEqual(code == 0 or found['kind'] == 'status' and code == commands.STILL_WORKS, found['ok'])
        self.assertLess(len(output.encode()), 20 * 1024 if found['ok'] else 8 * 1024)
        if not found['ok']:
            self.assertEqual({'code', 'message', 'field', 'value', 'allowed', 'fix', 'retry', 'run'}, found['error'].keys() - {'overloaded_hosts', 'overloaded_hosts_total'})
            self.assertIn('Lattora: ' + found['error']['message'], errors)
        return code, found, errors

    def refused(self, code, *arguments, exit=None):
        status, found, _ = self.frame(*arguments)
        self.assertEqual((code, lattora_json.CODES[code].exit if exit is None else exit), (found['error']['code'], status), found['error'])
        return found


class ErrorTest(Call):
    def test_two_threads_that_read_options_get_their_own_errors(self):
        """Nobody waits for the other: a slow file in the settings must not stop the rest of the app."""
        before, said = sys.stderr, {}
        inside = {name: threading.Event() for name in ('first', 'second')}
        def parse(name):
            inside[name].set()
            self.assertTrue(inside['second' if name == 'first' else 'first'].wait(10))
            argparse.ArgumentParser(prog=name).error(name + ' is wrong')
        def ask(name):
            try:
                lattora_json.parsed(parse, name)
            except lattora_json.Failure as error:
                said[name] = error.message, error.usage
        threads = [threading.Thread(target=ask, args=[name]) for name in inside]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(said, {name: (f'{name} is wrong', f'usage: {name} [-h]\n{name}: error: {name} is wrong') for name in inside})
        self.assertIs(sys.stderr, before)

    def test_outside_of_a_command_an_option_error_is_the_usual_one(self):
        with redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit) as caught:
            argparse.ArgumentParser(prog='tool').error('no')
        self.assertEqual((caught.exception.code, said.getvalue()), (2, 'usage: tool [-h]\ntool: error: no\n'))

    def test_a_file_that_cannot_be_read_is_told_once(self):
        folder = self.folder_for_files()
        for profile in ('scenario', 'dynamic'):
            for path in (folder/'no.json', folder):
                with self.subTest(profile=profile, path=path):
                    code, _, errors = self.call('run', '--profile', profile, '--config', path)
                    self.assertEqual((code, errors.count('unreadable')), (1, 1), errors)
                    self.assertNotIn('IO_ERROR', errors)
                    code, output, errors = self.call('run', '--profile', profile, '--config', path, '--json')
                    error = json.loads(output)['error']
                    self.assertEqual((code, error['code']), (1, 'CONFIG_UNREADABLE'))
                    self.assertIn(str(path), error['message'])
                    self.assertNotIn('IO_ERROR', errors)

    def test_wrong_commands(self):
        for code, arguments in (('USAGE', ['nonsense']), ('USAGE', []), ('USAGE', ['--version']), ('USAGE', ['run']), ('USAGE', ['run', '--profile', 'wrong']),
                                ('USAGE', ['run', '--profile', 'smoke', '--vms', '3']), ('USAGE', ['run', '--check']), ('USAGE', ['results', '--limit', '0']),
                                ('USAGE', ['explain']), ('USAGE', ['validate']), ('USAGE', ['compare']), ('USAGE', ['report', '--wrong']),
                                ('USAGE', ['agent', 'wrong']), ('USAGE', ['results', '--json=true']), ('NOT_SUPPORTED', ['update']), ('NOT_SUPPORTED', ['uninstall']), ('USAGE', ['inventory']), ('USAGE', ['config']), ('USAGE', ['config', 'schema', 'smoke']),
                                ('PRESET_UNKNOWN', ['run', '--profile', 'dynamic', '--preset', 'day-host-off']), ('PRESET_UNKNOWN', ['presets', 'day-host-off']),
                                ('RUN_NOT_FOUND', ['results', 'show', 'nope']), ('RUN_NOT_FOUND', ['compare', 'nope']), ('RUN_NOT_FOUND', ['report', 'nope']),
                                ('RUN_NOT_FOUND', ['validate', 'nope']), ('RUN_NOT_FOUND', ['explain', 'NO_SUCH_CODE'])):
            with self.subTest(arguments=arguments):
                self.refused(code, *arguments)

    def test_a_wrong_option_gets_two_lines_and_not_all_options(self):
        """What is wrong, and the right name or the command that lists them. Every command, with its own name, and the exit code that it always had."""
        scenario_run = 'run', '--profile', 'scenario'
        for arguments, wrong, helps, exit in (
                ((*scenario_run, '--preset', 'provable-optimm'), 'No preset is called "provable-optimm".', 'Did you mean provable-optimum? Run "lattora presets" for all names.', 2),
                ((*scenario_run, '--preset', 'small-exact'), 'No preset is called "small-exact".', 'Run "lattora presets" for all names.', 2),
                (('start', '--profile', 'scenario', '--preset', "it's"), 'No preset is called "it\'s".', 'Run "lattora presets" for all names.', 2),
                (('run', '--profile', 'scenari'), '--profile cannot be "scenari".', 'Did you mean scenario?', 2),
                (('run', '--profile', 'x'), '--profile cannot be "x".', 'Use one of these: smoke, explore, research, stress, scenario, dynamic, tuning.', 2),
                ((*scenario_run, '--preest', 'tiny'), '"lattora run" has no option --preest.', 'Did you mean --preset? Run "lattora run --help" for all options.', 2),
                (('--preest=tiny',), '"lattora run" has no option --preest.', 'Did you mean --preset? Run "lattora run --help" for all options.', 2),
                (scenario_run, 'The scenario profile requires exactly one of --config or --preset.', 'Run "lattora run --help" for all options.', 2),
                (('run', '--profile', 'stress', '--vms'), '--vms needs a value.', 'Run "lattora run --help" for all options.', 2),
                (('run', '--check', '--profile', 'smoke'), '--profile is not allowed with argument --check.', 'Run "lattora run --help" for all options.', 2),
                (('doctor', '--x'), '"lattora doctor" has no option --x.', 'Run "lattora doctor --help" for all options.', 2),
                (('validate',), '"lattora validate" needs the run that shall be checked again.', 'For example: lattora validate latest', 2),
                (('validate', '--bad'), '"lattora validate" has no option --bad.', 'Run "lattora validate --help" for all options.', 2),
                (('validate', '--replya', 'latest'), '"lattora validate" has no option --replya.', 'Did you mean --replay? Run "lattora validate --help" for all options.', 2),
                (('validate', '--replay', 'latest'), '"lattora validate" needs the run before its options.', 'For example: lattora validate latest --replay', 2),
                (('run', '--profle', 'smoke'), '"lattora run" has no option --profle.', 'Did you mean --profile? Run "lattora run --help" for all options.', 1),
                (('run', '--profle=smoke'), '"lattora run" has no option --profle.', 'Did you mean --profile? Run "lattora run --help" for all options.', 1),
                (('validate', 'latest', '--x'), '"lattora validate" has no option --x.', 'Run "lattora validate --help" for all options.', 2),
                (('wait',), '"lattora wait" needs RUN.', 'Run "lattora wait --help" for all options.', 2),
                (('results', 'shw'), '"lattora results" does not know "shw".', 'Run "lattora results --help" for all options.', 2),
                (('compare',), '"lattora compare" needs DIRECTORY.', 'Run "lattora compare --help" for all options.', 2),
                (('report', 'x', '--y'), '"lattora report" has no option --y.', 'Run "lattora report --help" for all options.', 2),
                (('config',), '"lattora config" needs schema or new.', 'Run "lattora config --help" for all options.', 2),
                (('config', 'nw'), '"lattora config" does not know "nw".', 'Did you mean new?', 2),
                (('inventory',), '"lattora inventory" needs --vms, --hosts, --output.', 'Run "lattora inventory --help" for all options.', 2),
                (('completion', 'x'), '"lattora completion" does not know "x".', 'Use one of these: bash, zsh, fish.', 2),
                (('agent', 'instal'), '"lattora agent" does not know "instal".', 'Did you mean install?', 2),
                (('update', '--chek'), '"lattora update" has no option --chek.', 'Did you mean --check? Run "lattora update --help" for all options.', 2),
                (('runn',), 'Unknown command: runn', 'Did you mean run? Run "lattora --help" for all commands.', 1)):
            with self.subTest(arguments):
                code, output, errors = self.call(*arguments)
                self.assertEqual((exit, ''), (code, output))
                first, second = errors.splitlines()
                self.assertEqual(('Lattora: ' + wrong, helps), (first, second))

    def test_wrong_configurations_name_the_field(self):
        folder = self.folder_for_files()
        good = scenario.preset_config('known-answer-feasible')
        for change, code, field in (({'replications': 0}, 'CONFIG_INVALID', 'replications'), ({'wrong': 1}, 'CONFIG_INVALID', None),
                                    ({'hosts': [{**good['hosts'][0], 'count': -1}]}, 'CONFIG_INVALID', 'hosts[0].count')):
            path = folder/'config.json'
            path.write_text(json.dumps({**good, **change}))
            found = self.refused(code, 'run', '--profile', 'scenario', '--config', path, '--dry-run')
            self.assertEqual(field, found['error']['field'], found['error'])
        path.write_text('{')
        self.refused('CONFIG_INVALID', 'run', '--profile', 'scenario', '--config', path)
        self.refused('CONFIG_UNREADABLE', 'run', '--profile', 'dynamic', '--config', folder/'missing.json')
        self.refused('CONFIG_UNREADABLE', 'run', '--profile', 'smoke', '--config', folder/'missing.properties')
        self.assertEqual(['config.json'], os.listdir(folder))

    def test_the_text_of_an_error_gives_its_code(self):
        for text, code in (('Insufficient usable memory: 900 MiB available, 3072 MiB required', 'MEMORY_LOW'),
                           ('Independent scenario validation failed with exit 1', 'VALIDATION_FAILED'),
                           ('production child failed with exit 1: SCENARIO_INFEASIBLE: total ram', 'INFEASIBLE'), ('Production child failed with exit 1', 'ENGINE_FAILED'),
                           ('Distribution integrity failed: payload', 'INSTALL_DAMAGED'), ('something new', 'FAILED'),
                           ('[Errno 69] Disc quota exceeded', 'DISK_LOW'),        # The spelling of macOS.
                           ('The disk was full: [Errno 28] No space left on device', 'DISK_LOW'),
                           # Only the words of the system count: a folder or a warning can say anything.
                           ('production child failed with exit 1: OUTPUT_ERROR: the disk is full; retained: /mnt/disk full/run', 'ENGINE_FAILED'),
                           ("[Errno 13] Permission denied: '/home/me/Maven/Distribution/manifest/reinstall Lattora'", 'FAILED')):
            self.assertEqual(code, lattora_json.code_of(text), text)
        for number in (errno.ENOSPC, errno.EDQUOT):
            self.assertEqual('DISK_LOW', lattora_json.failure(OSError(number, os.strerror(number))).code)
            self.assertEqual('DISK_LOW', lattora_json.code_of(str(OSError(number, os.strerror(number)))))
        self.assertEqual('INTERNAL', lattora_json.failure(TypeError('a bug')).code)

    def test_an_error_that_cannot_be_described_still_gives_one_object(self):
        class Odd(Exception):
            def __str__(self):
                raise RuntimeError('no text')
        for error, code in ((Odd(), 'INTERNAL'), (context.CodedError('MEMORY_LOW', 'no numbers'), 'MEMORY_LOW'), (KeyError('name'), 'FAILED'),
                            (lattora_json.Failure('FAILED', 'a path', value=Path('.')), 'FAILED')):
            with self.subTest(error=type(error).__name__), patch.object(runs, 'every', side_effect=error):
                self.refused(code, 'results')

    def test_an_unexpected_error_and_ctrl_c_still_give_one_object(self):
        for error, code in ((RuntimeError('a bug'), 'INTERNAL'), (KeyboardInterrupt(), 'CANCELLED')):
            with patch.object(runs, 'every', side_effect=error):
                self.refused(code, 'results')

    def test_control_characters_and_long_texts_are_cut(self):
        found = self.refused('RUN_NOT_FOUND', 'results', 'show', '\x1b[31m' + 'x' * 5000)
        self.assertNotIn('\x1b', found['error']['message'])
        self.assertLess(len(found['error']['message']), 1100)

    def test_every_code_is_explained(self):
        for code in lattora_json.CODES:
            self.assertEqual(code, self.frame('explain', code)[1]['data']['code'])
            self.assertIn(code, self.call('explain', code)[1])


class PlanTest(Call):
    def test_a_dry_run_shows_the_size_and_writes_nothing(self):
        # macOS asks its own programs for the memory size.
        with patch('cloudsim_runtime.mac_command', side_effect=ValueError('no probe')), \
             patch.object(subprocess, 'Popen', side_effect=AssertionError('unexpected process')):
            for arguments in (['--profile', 'smoke'], ['--profile', 'stress', '--preset', 'micro'], ['--profile', 'scenario', '--preset', 'resource-pressure'],
                              ['--profile', 'dynamic', '--preset', 'day-planners']):
                data = self.frame('run', *arguments, '--dry-run')[1]['data']
                self.assertFalse(data['needs_care'], data)
                self.assertGreater(data['work']['cases'], 0)
                self.assertGreaterEqual(data['needs']['memory_mib'], 3072)

    def test_the_evaluations_of_the_fixed_profiles(self):
        # The first two are the counts of real runs. A simple rule needs one evaluation, a search its whole budget.
        for profile, evaluations in (('smoke', 262), ('explore', 24420), ('research', 980280)):
            self.assertEqual(evaluations, self.frame('run', '--profile', profile, '--dry-run')[1]['data']['work']['evaluations'])

    def test_a_big_run_needs_the_yes_of_the_user(self):
        big = ['run', '--profile', 'stress', '--preset', 'large']
        with patch.object(cloudsim, 'execute', side_effect=AssertionError('started')):
            for arguments in (big, ['run', '--profile', 'research']):
                found = self.refused('CONFIRMATION_NEEDED', *arguments)
                self.assertTrue(found['error']['fix'].endswith(' '.join([*arguments, '--json', '--yes'])))
                self.assertEqual([], found['next'], 'nothing may start without the user')
                self.assertTrue(self.frame(*arguments, '--dry-run')[1]['data']['needs_care'])
        with patch.object(shutil, 'disk_usage', return_value=Namespace(free=11 * 1024**2)):
            self.refused('CONFIRMATION_NEEDED', 'run', '--profile', 'smoke')
        with patch.object(shutil, 'disk_usage', return_value=Namespace(free=5 * 1024**2)), patch.object(cloudsim, 'execute', side_effect=AssertionError('started')):
            for more in ([], ['--yes']):
                self.assertEqual(5, self.refused('DISK_LOW', 'run', '--profile', 'smoke', *more)['error']['value'])
            self.assertTrue(any('DISK_LOW' in text for text in self.frame('run', '--profile', 'smoke', '--dry-run')[1]['warnings']))
        with patch.object(cloudsim, 'execute', side_effect=ValueError('started')):
            self.assertEqual('started', self.refused('FAILED', *big, '--yes')['error']['message'])

    def test_proven_impossible_work_stops_before_the_start(self):
        for extra in ([], ['--dry-run'], ['--yes']):
            self.refused('INFEASIBLE', 'run', '--profile', 'scenario', '--preset', 'known-answer-infeasible', *extra)

    def test_yes_and_json_do_not_change_the_old_command(self):
        self.assertEqual(2, self.call('run', '--profile', 'smoke', '--yes')[0])
        with patch.object(cloudsim, 'main', return_value=0) as main:
            self.assertEqual(0, self.call('run', '--profile', 'stress', '--preset', 'large')[0])
        self.assertEqual(['--profile', 'stress', '--preset', 'large'], main.call_args.args[0])


class RunTest(Call, test_lattora_runs.RunFolder):
    """`run --json` around the end of a runner, and the commands that read the run."""
    def run_json(self, **changes):
        self.save(**changes)
        data = json.loads((self.folder/'runner.json').read_text())

        def execute(options, *, dashboard, on_complete):
            print('text of the runner')
            dashboard.render('production', {'done': 1, 'total': 2})
            on_complete({**data, 'output_directory': str(self.folder)})
            return data['exit_code']
        with patch.object(cloudsim, 'execute', side_effect=execute):
            return self.frame('run', '--profile', 'dynamic', '--preset', 'day-hosts-off', '--output-dir', self.output)

    def test_a_complete_run_is_the_same_as_results_show(self):
        code, found, errors = self.run_json()
        self.assertEqual((0, 'run.result'), (code, found['kind']))
        self.assertIn('text of the runner', errors)
        self.assertIn('[production] 1/2 cases', errors)
        shown = self.frame('results', 'show', self.folder.name, '--output-dir', self.output)[1]['data']
        self.assertEqual(found['data'], {key: shown[key] for key in found['data']})
        self.assertIn('report', found['next'][0])

    def test_a_failed_run_keeps_its_exit_code_and_name(self):
        for changes, name, code in (({'status': 'timeout', 'exit_code': 124, 'error': 'Time limit reached'}, 'TIME_LIMIT', 124),
                                    ({'status': 'interrupted', 'exit_code': 143, 'error': 'Interrupted by signal 15'}, 'CANCELLED', 143),
                                    ({'status': 'failed', 'exit_code': 3, 'error': 'Production child failed with exit 3'}, 'ENGINE_FAILED', 3),
                                    ({'status': 'failed', 'exit_code': 1, 'error': 'Insufficient usable memory: 900 MiB available, 3072 MiB required'},
                                     'MEMORY_LOW', 1)):
            with self.subTest(name=name):
                exit_code, found, _ = self.run_json(**changes)
                self.assertEqual((name, code, self.folder.name), (found['error']['code'], exit_code, found['error']['run']))
                self.assertIn('explain', found['next'][0])
                self.assertEqual(code == 3, 'a larger --heap-mib' in found['error']['fix'], 'Java ends with 3 if its memory is full')
        for workers, more in ((1, 'heap-mib, or'), (4, 'heap-mib together with --workers 1, or')):
            found = self.run_json(status='failed', exit_code=3, error='Research child failed with exit 3; see research.log', execution={'workers': workers})[1]
            self.assertIn(more, found['error']['fix'])

    def test_the_plan_of_a_stress_run_has_the_name_that_the_run_gets(self):
        for size, name in ([], 'small'), (['--vms', '2000'], '2000 VMs, 100 hosts'), (['--preset', 'medium'], 'medium'):
            self.assertEqual(name, self.frame('run', '--profile', 'stress', *size, '--dry-run')[1]['data']['name'])

    def test_reading_commands(self):
        place = ['--output-dir', self.output]
        listed = self.frame('results', *place)[1]['data']
        self.assertEqual((1, 1, self.folder.name), (listed['shown'], listed['total'], listed['results'][0]['id']))
        self.assertEqual(0, self.frame('results', *place, '--state', 'failed')[1]['data']['total'])
        self.assertEqual(0, self.frame('status', *place)[1]['data']['working'])
        self.assertIsNone(self.frame('explain', 'latest', *place)[1]['data']['error'])
        for arguments in (['results'], ['results', 'show', 'latest'], ['status'], ['explain', 'latest']):
            code, output, errors = self.call(*arguments, *place)
            self.assertEqual((0, ''), (code, errors))
            self.assertIn(self.folder.name, output)
        self.assertIn('Drain against None', self.call('results', 'show', 'latest', *place)[1])

    def test_a_lost_run_is_explained(self):
        self.unfinished()
        found = self.frame('explain', 'latest', '--output-dir', self.output)[1]['data']
        self.assertEqual(('lost', 'RUN_LOST'), (found['state'], found['error']['code']))
        self.assertIn('RUN_LOST', self.call('explain', 'latest', '--output-dir', self.output)[1])

    def test_a_full_disk_noticed_by_the_engine_is_explained_as_disk_low(self):
        self.save(status='failed', exit_code=1, error_code='ENGINE_FAILED',
                  error='production child failed with exit 1: OUTPUT_ERROR: java.io.IOException: No space left on device; retained: /run')
        found = self.frame('explain', 'latest', '--output-dir', self.output)[1]['data']
        self.assertEqual(('failed', 'DISK_LOW'), (found['state'], found['error']['code']))
        self.assertIn('No space left on device', found['error']['message'])

    def test_the_next_command_fits_the_state(self):
        place = ['--output-dir', self.output]
        following = lambda name: self.frame(name, *(['latest'] if name == 'explain' else []), *place)[1]['next']
        self.assertIn('results show', following('status')[0])
        self.unfinished()
        self.assertIn('explain', following('status')[0])
        (self.folder/'run.lock').unlink()
        self.assertIn('explain', following('status')[0])
        shown = self.frame('explain', 'latest', *place)[1]
        self.assertEqual('unknown', shown['data']['state'])
        self.assertNotIn('lattora status', json.dumps(shown))
        self.assertIn('explain', self.frame('results', 'show', 'latest', *place)[1]['next'][0])

    def test_a_name_is_searched_in_the_given_folder_first(self):
        library, asked = self.output.parent/'library', []
        shutil.copytree(self.folder, library/self.folder.name)
        ctx = Namespace(results=library, bundled=False)

        def compared(data, arguments):
            asked.append(Path(data['output_directory']))
            raise ValueError('stop')
        def validated(options, *, dashboard, on_complete):
            asked.append(options.validate)
            on_complete({'exit_code': 1, 'status': 'failed', 'error': 'stop'})
        with patch.object(context, 'get_context', return_value=ctx), patch.object(commands, 'compare_planners', side_effect=compared), \
             patch.object(cloudsim, 'execute', side_effect=validated):
            for command in ('compare', 'validate'):
                for name in ('latest', self.folder.name):
                    for place, expected in (([], library), (['--output-dir', self.output], self.output), (['--output-dir', self.output/'new'], library)):
                        with self.subTest(command=command, name=name, place=place):
                            self.refused('FAILED', command, name, *place)
                            self.assertEqual(expected/self.folder.name, asked.pop())

    def test_compare_as_text_takes_the_same_names(self):
        asked = []
        with patch.object(context.ExecutionContext, 'results', self.output), patch.object(placement_comparison, 'compare', side_effect=lambda options, _: asked.append(options.directory) or (self.output, {})):
            (self.output/'report.md').write_text('The comparison')
            for name in ('latest', self.folder.name, self.folder.name.rpartition('-')[2]):
                self.assertIn('Drain', self.call('compare', name)[1], name)
            self.save(profile='scenario')
            for name in ('latest', self.folder.name, self.folder.name.rpartition('-')[2]):
                self.assertIn('The comparison', self.call('compare', name)[1], name)
        self.assertEqual([self.folder] * 3, asked)
        self.assertIn('dynamic run', self.call('compare', '--help')[1])

    def test_a_path_is_never_the_name_of_another_run(self):
        library = self.output.parent/'library'
        shutil.copytree(self.folder, library/self.folder.name)
        os.chdir(self.enterContext(tempfile.TemporaryDirectory(dir=self.output.parent)))
        self.addCleanup(os.chdir, context.ROOT)
        with patch.object(context, 'get_context', return_value=Namespace(results=library, bundled=False)):
            for name in ('/missing/' + self.folder.name, './' + self.folder.name, './latest', self.folder.name + '/'):
                for command in (['validate'], ['compare'], ['report'], ['results', 'show'], ['explain'], ['status']):
                    with self.subTest(command=command, name=name):
                        self.refused('RUN_NOT_FOUND', *command, name)
            self.assertTrue(self.frame('status', self.folder.name)[1]['ok'])
            shutil.copytree(self.folder, self.folder.name)
            for place, expected in (([], Path.cwd()), (['--output-dir', self.output], self.output), (['--output-dir', self.output/'new'], Path.cwd())):
                found = self.frame('status', self.folder.name, *place)[1]['data']['runs'][0]
                self.assertEqual(str(expected/self.folder.name), found['directory'], 'the folder that was asked for comes first')

    def test_validate_report_and_compare(self):
        logs = ['--output-dir', self.output.parent/'logs']
        compared, shown = self.frame('compare', self.folder)[1]['data'], self.frame('results', 'show', self.folder)[1]['data']
        self.assertEqual([shown[key] for key in ('overall', 'comparisons', 'claims')], [compared[key] for key in ('overall', 'comparisons', 'claims')])
        self.refused('USAGE', 'compare', self.folder, '--state-limit', '5')
        code, text, _ = self.call('compare', self.folder)
        self.assertEqual(0, code)
        self.assertIn('Drain against None', text)
        self.assertEqual(2, self.call('compare', self.folder, '--state-limit', '5')[0])
        made = self.frame('report', self.folder)[1]['data']
        self.assertTrue(all(Path(path).exists() for path in made['files'].values()))
        self.refused('FILE_EXISTS', 'report', self.folder)
        run = Path(json.loads((self.folder/'runner.json').read_text())['run_directory'])
        for path in (run/'raw/cases.csv', run/'run.json'):
            text = path.read_text()
            for changed in (text.replace('Drain', 'drain'), '{', None):
                path.unlink() if changed is None else path.write_text(changed)
                for command in (['validate', self.folder, *logs], ['report', self.folder, '--output', self.output/'new']):
                    self.refused('VALIDATION_FAILED', *command)
            path.write_text(text)
        (self.output/'file').write_text('')
        self.assertIn('Not a directory', self.refused('FAILED', 'validate', self.folder, '--output-dir', self.output/'file/x')['error']['message'])
        self.save(status='failed', exit_code=1, error='Insufficient usable memory: 900 MiB available, 3072 MiB required', error_code='MEMORY_LOW')
        for command in (['report', self.folder], ['compare', self.folder], ['validate', self.folder, *logs]):
            self.refused('RUN_NOT_COMPLETE', *command)

    def test_compare_and_report_warn_about_a_diagnostic_run(self):
        warned = lambda *words: 'not clean evidence' in ' '.join(self.frame(*words)[1]['warnings'])
        for diagnostic in (False, True):
            self.save(diagnostic=diagnostic, profile='dynamic')
            self.assertEqual(diagnostic, warned('compare', self.folder))
            self.assertEqual(diagnostic, warned('report', self.folder, '--overwrite'))
            self.save(profile='scenario')
            with patch.object(placement_comparison, 'compare', return_value=(self.output, {'resolved': {}, 'references': [], 'algorithms': [], 'pairs': [], 'your_placement': None})), \
                 patch.object(placement_comparison, 'findings', return_value=[]):
                self.assertEqual(diagnostic, warned('compare', self.folder))

    def test_a_run_without_lattora_says_what_its_numbers_assume(self):
        """The engine alone writes no runner.json. What counts is the configuration that the check has read."""
        example = test_scenario_validator.ScenarioValidatorTest('test_synthesized_fixture_validates')
        example.setUp()
        self.addCleanup(example.doCleanups)
        for ratio, warned in ((4.01, True), (1.5, False), (None, False)):
            shared = {'overcommit': {'cpu': ratio}, 'workload': {'utilization': 0.4, 'release_seconds': 0.0}} if ratio else {}
            example.example((0, 1, 1, 2, 2, 3, 3), **shared)
            place = self.folder_for_files()
            for command in (('compare', example.directory, '--output-dir', place), ('report', example.directory, '--output', place/'report'), ('run', '--profile', 'scenario', '--config',
                            example.directory/'config/requested.json', '--placement', example.directory/'config/placement.csv', '--dry-run')):
                with self.subTest(ratio=ratio, command=command[0]):
                    found = self.frame(*command)[1]
                    self.assertEqual(warned, any(text.startswith('overcommit.cpu is 4.01. Above 4') for text in found['warnings']), found['warnings'])
                    self.assertEqual(ratio, found['data'].get('overcommit_cpu'))
                    self.assertEqual(bool(ratio), 'waiting for a core' in found['data'].get('cpu_note', ''))
                    if command[0] == 'compare':
                        self.assertEqual(1, found['data']['proven_workloads'])
                        self.assertEqual(bool(ratio), 'waiting for a core' in ' '.join(found['data']['claims']['say']))
                        self.assertEqual(bool(ratio), 'Real VMs stay as fast' in ' '.join(found['data']['claims']['do_not_say']))
                        self.assertIn('Given is faster', ' '.join(found['data']['claims']['do_not_say']))
                        self.assertNotIn('Watts, energy or a saving of Given', ' '.join(found['data']['claims']['do_not_say']))
            text = self.call('compare', example.directory, '--output-dir', place)[1]
            self.assertEqual((bool(ratio), warned), ('waiting for a core' in text, 'Above 4' in text))

    def test_compare_says_what_an_overload_does_not_mean(self):
        example = test_scenario_validator.ScenarioValidatorTest('test_synthesized_fixture_validates')
        example.setUp()
        self.addCleanup(example.doCleanups)
        example.example((0,) * 7, **example.CROWDED)
        found = self.frame('compare', example.directory, '--output-dir', self.folder_for_files())[1]['data']
        self.assertIn('Watts, energy or a saving of Given', ' '.join(found['claims']['do_not_say']))
        self.assertIn('Which hosts Given overloads and by how much', ' '.join(found['claims']['say']))
        self.assertNotIn('could not place', ' '.join(found['claims']['say']))
        self.assertEqual([None, 1], [row.get('overloaded_cases') for row in found['algorithms']])
        self.assertEqual(144, found['your_placement']['overloaded_hosts'][0]['cpu_percent'])

    def test_compare_gives_the_answer_about_the_placement_of_the_user(self):
        self.save(profile='scenario')
        row = {'cases': 1, 'placed': 1, 'no_placement': 0, 'proven_placed': 1, 'optimal': 1, 'mean_gap': 0, 'max_gap': 0, 'evaluations_per_case': 1, 'mean_allocation_wall_ns': 2e6}
        result = {'resolved': {}, 'references': [], 'algorithms': [{'algorithm': name, **row} for name in ('FirstFit', 'Given')], 'pairs': []}
        for own in (None, {'text': 'It is the best possible one.', 'proven': True}):
            with patch.object(placement_comparison, 'compare', return_value=(self.output, {**result, 'your_placement': own})), \
                 patch.object(placement_comparison, 'findings', return_value=[]):
                found = self.frame('compare', self.folder)[1]['data']
            self.assertEqual(own, found.get('your_placement'))
            self.assertEqual(own is not None, 'your_placement' in found)
            self.assertEqual([2, None], [entry['time_ms_mean'] for entry in found['algorithms']], 'nobody knows the time of Given')

    def test_a_moved_run_is_not_called_damaged_and_a_link_to_a_run_works(self):
        logs = ['--output-dir', self.output.parent/'logs']
        link = self.output.parent/'link'
        link.symlink_to(self.folder)
        self.assertTrue(self.frame('report', link)[1]['ok'])
        self.assertTrue(self.frame('validate', link, *logs)[1]['ok'])
        moved = self.output.parent/'archive'/self.folder.name
        shutil.copytree(self.folder, moved)
        for command in (['validate', moved, *logs], ['report', moved], ['results', 'show', moved], ['explain', moved], ['wait', moved], ['compare', moved]):
            with self.subTest(command=command):
                self.assertEqual(self.refused('RUN_MOVED', *command)['error']['message'], f'This run was made in {self.folder} and then moved or copied.')

    def test_a_run_that_cannot_make_its_folder_says_why(self):
        (self.output/'file').write_text('')
        with patch('cloudsim_runtime.mac_command', side_effect=ValueError('no probe')):
            found = self.refused('FAILED', 'run', '--profile', 'smoke', '--output-dir', self.output/'file/x')
        self.assertIn('Not a directory', found['error']['message'])
        self.assertEqual((None, []), (found['error']['run'], found['next']))


class InstalledJsonTest(Call):
    setUp = test_lattora_cli.InstalledTests.setUp

    @unittest.skipIf(os.geteuid() == 0, 'root ignores permissions')
    def test_a_read_only_library_stops_with_the_command_to_use(self):
        self.home.chmod(0o555)
        self.addCleanup(self.home.chmod, 0o755)
        better = 'lattora run --profile smoke --json --output-dir ./lattora-results'
        found = self.refused('DATA_FOLDER_READ_ONLY', 'run', '--profile', 'smoke')
        self.assertEqual(('Run: ' + better, [better]), (found['error']['fix'], found['next']))
        self.refused('DATA_FOLDER_READ_ONLY', 'run', '--profile', 'research')      # First a command that can work, then the question to the user.
        planned = self.frame('run', '--profile', 'smoke', '--dry-run')[1]
        self.assertEqual([better], planned['next'])
        self.assertTrue(planned['warnings'])
        for arguments in (['results'], ['status'], ['presets'], ['agent'], ['explain', 'MEMORY_LOW']):
            self.assertEqual(0, self.frame(*arguments)[0])
        self.hashed.assert_not_called()


class OneObjectTest(Call):
    def test_help_is_an_object_too(self):
        for arguments in (['--help'], ['run', '--help'], ['results', 'show', '-h'], ['doctor', '--help'], ['update', '--help'], ['inventory', '--help']):
            code, found, _ = self.frame(*arguments)
            self.assertEqual((0, 'help'), (code, found['kind']))
            self.assertIn('lattora', found['data']['text'].lower())

    def test_a_signal_gives_the_object_and_its_exit_code(self):
        for number in lattora_json.SIGNALS:
            self.addCleanup(signal.signal, number, signal.getsignal(number))
            signal.signal(number, signal.SIG_DFL)      # The tests may run with nohup, which ignores SIGHUP.
        for number in lattora_json.SIGNALS:
            with patch.object(commands.run_report, 'make', side_effect=lambda *_, **__: signal.raise_signal(number)), \
                 patch.object(commands, 'existing', return_value=Path('.')):
                self.refused('CANCELLED', 'report', 'latest', exit=128 + number)
            self.assertEqual({signal.SIG_DFL}, {signal.getsignal(each) for each in lattora_json.SIGNALS})

    def test_a_signal_while_an_error_is_described_gives_one_object(self):
        self.addCleanup(signal.signal, signal.SIGTERM, signal.getsignal(signal.SIGTERM))
        describe = lattora_json.failure

        def interrupted(error, arguments=()):
            if not isinstance(error, KeyboardInterrupt):
                signal.raise_signal(signal.SIGTERM)
            return describe(error, arguments)
        with patch.object(lattora_json, 'failure', side_effect=interrupted):
            self.refused('CANCELLED', 'results', 'show', 'no-such-run', exit=143)

    def test_help_after_two_dashes_is_a_name(self):
        code, output, _ = self.call('status', '--json', '--', '--help')
        self.assertEqual((2, 'RUN_NOT_FOUND'), (code, json.loads(output)['error']['code']))

    def test_a_signal_that_is_ignored_stays_ignored(self):
        self.addCleanup(signal.signal, signal.SIGHUP, signal.signal(signal.SIGHUP, signal.SIG_IGN))
        with lattora_json.one_answer():
            signal.raise_signal(signal.SIGHUP)
        self.assertEqual(signal.SIG_IGN, signal.getsignal(signal.SIGHUP))

    def test_a_path_that_is_not_utf_8_survives(self):
        folder = os.fsencode(self.folder_for_files()) + b'/odd \xff'
        output = io.TextIOWrapper(io.BytesIO(), encoding='ascii')
        with redirect_stdout(output):
            self.assertEqual(0, lattora.main(['results', '--json', '--output-dir', os.fsdecode(folder)]))
        output.flush()
        self.assertEqual([folder], [os.fsencode(path) for path in json.loads(output.buffer.getvalue())['data']['searched']])


class PresetTest(Call):
    def test_every_preset_has_a_purpose_and_its_configuration_works(self):
        names = {name for module in (commands.stress, *cloudsim.CONFIGURED.values()) for name in module.PRESETS}
        self.assertEqual(names, commands.PURPOSES.keys())
        listed = self.frame('presets')[1]['data']['presets']
        self.assertEqual(names, {row['name'] for row in listed})
        folder = self.folder_for_files()
        for row in listed:
            shown = self.frame('presets', row['name'])[1]
            self.assertIn(row['name'], self.call('presets', row['name'])[1])
            if row['profile'] != 'stress' and row['name'] != 'known-answer-infeasible':
                (folder/'copy.json').write_text(json.dumps(shown['data']['config']))
                copied = self.frame('run', '--profile', row['profile'], '--config', folder/'copy.json', '--dry-run')[1]['data']
                self.assertEqual((row['cases'], row['vms'], row['hosts']), tuple(copied['work'][key] for key in ('cases', 'vms', 'hosts')))


if __name__ == '__main__':
    unittest.main()
