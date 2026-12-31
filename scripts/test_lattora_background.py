"""start, wait, logs and cancel, with real processes and a stand-in for the engine: a run must outlive its command, and must stop only when asked."""
import json
import os
from pathlib import Path
import pty
import select
import shlex
import shutil
import signal
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import lattora_commands as commands
import lattora_context as context
import research_runner as shared
import run_validation
from test_apart import setUpModule
import test_dynamic_runner
import test_lattora_json
import test_lattora_runs

# The program `lattora` without Java. HANG names a stage that never ends, and BROKEN a way to die early, or `wait`: for the file `go` before the engine.
PROGRAM = '''
import errno, os, sys, time
from pathlib import Path
sys.path.insert(0, {scripts!r})
import lattora, lattora_commands, research_runner as shared
lattora_commands.PROGRAM = Path(__file__)
if os.environ.get('BROKEN') == 'silent' and sys.argv[1] == 'start':
    lattora_commands.runs.row = lambda run: time.sleep(60)      # It knows the folder, but it never answers.
run, broken = shared.ProcessControl.run, os.environ.get('BROKEN')

def hang(self, command, log, stage, **keywords):
    if stage == os.environ.get('HANG'):
        command = [sys.executable, '-c', 'import time; time.sleep(60)']
    return run(self, command, log, stage, **keywords)

def environment(control, heap):
    if broken == 'java':
        raise shared.CodedError('JAVA_MISSING', 'There is no Java.')
    control.run([sys.executable, '-c', ''], control.root/'preflight.log', 'preflight')
    return Path({java!r}), 4 * 1024**3

def artifact(args, metadata, control, outer, profile, root):
    while broken == 'wait' and not Path({pid!r}).with_name('go').exists():
        time.sleep(.05)
    (outer/(profile + '.jar')).write_bytes(b'engine')
    return outer/(profile + '.jar'), outer/(profile + '.jar')

def full(**keywords):
    raise OSError(errno.ENOSPC, 'No space left on device')

shared.ProcessControl.run, shared.check_environment, shared.prepare_artifact = hang, environment, artifact
shared.require_memory = lambda heap: None
shared.capture_provenance = lambda control, metadata, outer, root: metadata.update(source_dirty=False, source_revision='a' * 40)
if sys.argv[1] == '_start':
    Path({pid!r}).write_text(str(os.getpid()))
    if broken == 'full':
        shared.tempfile.mkdtemp = full
    if broken == 'crash':
        sys.exit('no memory for Python')
    if broken == 'late':
        time.sleep(1)
    if broken == 'changed':
        with open(sys.argv[sys.argv.index('--config') + 1], 'a') as config:
            config.write(' ')
sys.exit(lattora.main(sys.argv[1:]))
'''


class BackgroundTest(unittest.TestCase):
    def setUp(self):
        fixture = test_dynamic_runner.DynamicRunnerTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.base = fixture.base        # It has a space in its name.
        self.output, self.pid, self.program = self.base/'my results', self.base/'pid', self.base/'program.py'
        java, engine = self.base/'java', self.base/'engine.py'
        scripts = str(Path(commands.__file__).parent)
        java.write_text(f'#!/bin/sh\nexec "{sys.executable}" -B "{engine}" "$@"\n')
        java.chmod(0o755)
        engine.write_text(test_dynamic_runner.ENGINE.format(scripts=scripts, mode='complete'))
        self.program.write_text(PROGRAM.format(scripts=scripts, java=str(java), pid=str(self.pid)))
        self.dynamic = ['--profile', 'dynamic', '--config', fixture.write()]
        self.addCleanup(self.clear)

    def clear(self):
        """End what a failed test left behind: the runner and the process that it started."""
        for path in (self.pid, *self.output.glob('*/run.lock')):
            if path.is_file() and path.read_text().strip():
                self.end(int(path.read_text()))

    def end(self, process, number=signal.SIGKILL):
        try:
            os.kill(process, number)
        except ProcessLookupError:
            pass

    def lives(self, process):
        """A process that has ended can stay in the list until its parent looks, so ask what it is."""
        state = subprocess.run(['ps', '-o', 'stat=', '-p', str(process)], capture_output=True, text=True).stdout.strip()
        return bool(state) and not state.startswith('Z')

    def until(self, true, seconds=30):
        end = time.monotonic() + seconds
        while not (found := true()):
            self.assertLess(time.monotonic(), end, 'it took too long')
            time.sleep(.05)
        return found

    def begin(self, *arguments, **settings):
        return subprocess.Popen([sys.executable, '-B', self.program, *map(str, arguments), '--json'], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env={**os.environ, **settings}, start_new_session=True)

    def answer(self, process):
        output = process.communicate(timeout=60)[0]
        self.assertEqual(1, output.count(b'\n'), output)
        return process.returncode, json.loads(output)

    def ask(self, *arguments, **settings):
        return self.answer(self.begin(*arguments, **settings))

    def start(self, arguments=None, **settings):
        code, found = self.ask('start', *(arguments or self.dynamic), '--output-dir', self.output, **settings)
        self.assertEqual((0, 'run.started'), (code, found['kind']), found)
        return Path(found['data']['run']['directory']), found

    def at(self, folder, stage):
        """Wait until a run is in this stage and its process works. Return that process."""
        def child():
            if json.loads((folder/'runner.json').read_text())['status'] == stage:
                text = (folder/'run.lock').read_text().strip()
                command = text and subprocess.run(['ps', '-ww', '-o', 'command=', '-p', text], capture_output=True, text=True).stdout
                return 'time.sleep(60)' in command and int(text)
        return self.until(child)

    def test_a_started_run_gives_the_same_result(self):
        folder, found = self.start()
        self.assertEqual((self.output, 0), (folder.parent, found['data']['other_runs']))
        self.assertIn('wait', found['next'][0])
        code, waited = self.ask('wait', folder)
        self.assertEqual((0, 'run.result', 'PASS'), (code, waited['kind'], waited['data']['run']['validation']))
        shown = self.ask('results', 'show', folder)[1]['data']
        self.assertEqual(waited['data'], {key: shown[key] for key in waited['data']})
        code, found = self.ask('cancel', folder)
        self.assertEqual((0, False, 'complete'), (code, found['data']['changed'], found['data']['run']['state']))
        self.assertFalse((folder/shared.CANCEL).exists())

    def test_a_run_outlives_its_terminal_and_the_processes_around_it(self):
        inside, outside = os.openpty()
        shell = subprocess.Popen(['/bin/sh', '-c', '"$@"; echo answered; sleep 60', 'sh', sys.executable, '-B', self.program, 'start', *map(str, self.dynamic),
                                  '--output-dir', self.output], preexec_fn=lambda: os.login_tty(outside), env={**os.environ, 'HANG': 'production'})
        os.close(outside)
        text = b''
        while b'answered' not in text:
            text += os.read(inside, 4096)
        self.assertIn(b'Started dynamic-', text)
        folder, = self.output.iterdir()
        child = self.at(folder, 'production')
        os.close(inside)        # The terminal closes, and an agent ends every process of its command.
        self.end(-shell.pid)
        shell.wait()
        self.end(int(self.pid.read_text()), signal.SIGHUP)
        time.sleep(.5)
        self.assertTrue(self.lives(child))
        self.assertEqual((3, 'running'), (lambda code, found: (code, found['data']['runs'][0]['state']))(*self.ask('wait', folder, '--timeout', '0')))
        self.assertEqual(0, self.ask('cancel', folder)[0])

    def test_a_run_goes_on_when_its_terminal_is_gone(self):
        """`lattora run` with nohup, whose window somebody closes: the run ends well, and its exit code says so."""
        master, slave = pty.openpty()
        process = subprocess.Popen([sys.executable, '-B', self.program, 'run', *map(str, self.dynamic), '--output-dir', self.output], stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                                   env={**os.environ, 'BROKEN': 'wait', 'TERM': 'xterm-256color', 'LANG': 'C.UTF-8'}, preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
        self.addCleanup(lambda: (process.kill(), process.wait(20)))
        os.close(slave)
        text = b''
        while b'ctrl+c stops it' not in text:
            self.assertTrue(select.select([master], [], [], 30)[0], text)
            text += os.read(master, 65536)
        folder = self.until(lambda: next(self.output.glob('dynamic-*/runner.json'), None)).parent
        os.close(master)
        (self.base/'go').touch()
        self.assertEqual(process.wait(60), 0)
        record = json.loads((folder/'runner.json').read_text())
        self.assertEqual((record['status'], record['exit_code'], record['validation']), ('complete', 0, 'PASS'))
        self.assertEqual((folder/'console.log').read_text().count('UI_WARNING'), 1)

    def test_two_wait_and_two_cancel(self):
        folder, _ = self.start(HANG='production')
        child = self.at(folder, 'production')
        code, found = self.ask('wait', folder, '--timeout', '1')
        self.assertEqual((3, True, 'status', 'production'), (code, found['ok'], found['kind'], found['data']['runs'][0]['stage']))
        self.assertIn('wait', found['next'][0])
        waiting = [self.begin('wait', folder) for _ in range(2)]
        other, found = self.start(HANG='production')
        self.assertEqual(1, found['data']['other_runs'])
        self.assertIn('work now: 1.', found['warnings'][0])
        self.at(other, 'production')
        changed = []
        for code, found in map(self.answer, [self.begin('cancel', folder.name, '--output-dir', self.output) for _ in range(2)]):
            self.assertEqual((0, 'cancelled', 130), (code, found['data']['run']['state'], found['data']['run']['exit_code']))
            changed.append(found['data']['changed'])
        self.assertIn(True, changed, 'on a busy computer the second can come after the end, and then it changes nothing')
        for code, found in map(self.answer, waiting):
            self.assertEqual((130, 'CANCELLED', folder.name), (code, found['error']['code'], found['error']['run']))
        self.assertFalse(self.lives(child))
        self.assertFalse((folder/shared.CANCEL).exists())
        self.assertEqual(3, self.ask('wait', other, '--timeout', '0')[0], 'the request was for one run')
        self.assertEqual(0, self.ask('cancel', other)[0])

    def test_cancel_in_every_step(self):
        stress = ['--profile', 'stress', '--preset', 'micro']
        for arguments, stage, status in ((self.dynamic, 'preflight', 'preflight'), (stress, 'calibration-50', 'calibration-50'),
                                         (self.dynamic, 'production-validation', 'production-validation')):
            with self.subTest(stage=stage):
                folder, _ = self.start(arguments, HANG=stage)
                child = self.at(folder, status)
                code, found = self.ask('cancel', folder)
                self.assertEqual((0, 'cancelled'), (code, found['data']['run']['state']))
                self.assertFalse(self.lives(child))
                self.assertNotEqual('PASS', json.loads((folder/'runner.json').read_text())['validation'])

    def test_a_killed_runner_whose_process_still_works(self):
        folder, _ = self.start(HANG='production')
        child = self.at(folder, 'production')
        waiting = self.begin('wait', folder)
        self.end(int(self.pid.read_text()))
        for code, found in (self.answer(waiting), self.ask('cancel', folder)):
            self.assertEqual((1, 'RUN_LOST'), (code, found['error']['code']))
            self.assertIn(f'process {child} ', found['error']['message'])
        code, found = self.ask('status', '--output-dir', self.output)
        self.assertEqual((0, 0, 'lost', None), (code, found['data']['working'], *(found['data']['runs'][0][key] for key in ('state', 'elapsed_s'))))
        self.assertIn('explain', found['next'][0])
        text = subprocess.run([sys.executable, '-B', self.program, 'status', folder], capture_output=True, text=True, timeout=60).stdout
        self.assertIn('lost', text)
        self.assertIn(f'kill {child}', text)
        self.assertTrue(self.lives(child), 'Lattora ends no process that it does not own')
        self.assertFalse((folder/shared.CANCEL).exists())
        self.end(child)
        self.until(lambda: 'kill' not in self.ask('explain', folder)[1]['data']['error']['fix'])
        for name in ('wait', 'cancel'):
            code, found = self.ask(name, folder)
            self.assertEqual((1, 'RUN_LOST'), (code, found['error']['code']))
            self.assertNotIn(str(child), found['error']['message'])

    def test_a_runner_that_dies_early_is_never_a_success(self):
        for broken, code, text in (('full', 'DISK_LOW', 'No space left'), ('crash', 'FAILED', 'no memory for Python')):
            with self.subTest(broken=broken):
                status, found = self.ask('start', *self.dynamic, '--output-dir', self.output, BROKEN=broken)
                self.assertEqual((1, code, None), (status, found['error']['code'], found['error']['run']))
                self.assertIn(text, found['error']['message'])
        status, found = self.ask('start', *self.dynamic, '--output-dir', self.output, BROKEN='changed')
        self.assertEqual((2, 'CONFIG_INVALID', None), (status, found['error']['code'], found['error']['run']), 'nobody has checked this configuration')
        status, found = self.ask('start', *self.dynamic, '--output-dir', self.output, BROKEN='java')
        folder, = self.output.iterdir()
        self.assertEqual((1, 'JAVA_MISSING', folder.name), (status, found['error']['code'], found['error']['run']))
        self.assertIn('explain', found['next'][0])

    def test_a_start_that_ends_before_its_answer_leaves_no_working_run(self):
        """`late`: before the runner has a folder. `silent`: after `start` has read which folder it is."""
        for broken in ('late', 'silent'):
            for number in (signal.SIGTERM, signal.SIGKILL):
                with self.subTest(broken=broken, number=number):
                    self.output = self.base/f'{broken} {number}'
                    self.pid.unlink(missing_ok=True)
                    process = self.begin('start', *self.dynamic, '--output-dir', self.output, BROKEN=broken)
                    runner = int(self.until(lambda: self.pid.is_file() and self.pid.read_text()))
                    if broken == 'silent':
                        folder = self.until(lambda: self.output.is_dir() and next(self.output.glob('*/runner.lock'), None)).parent
                        time.sleep(1)
                        self.assertEqual('preflight', json.loads((folder/'runner.json').read_text())['status'], 'it does not work before the answer')
                    process.send_signal(number)
                    if number == signal.SIGTERM:
                        code, found = self.answer(process)
                        self.assertEqual((143, 'CANCELLED'), (code, found['error']['code']))
                    process.communicate()
                    self.until(lambda: not self.lives(runner))
                    folder, = self.output.iterdir()
                    code, found = self.ask('wait', folder)
                    self.assertEqual((143, 'CANCELLED'), (code, found['error']['code']))

    def test_a_started_run_gets_the_configuration_of_stdin(self):
        config = Path(self.dynamic[3])
        data = config.read_bytes() + b' ' * 200000     # More than a pipe holds.
        piped = lambda *more, data=data, **settings: subprocess.run([sys.executable, '-B', self.program, 'start', '--profile', 'dynamic', '--config', '-', *more, '--output-dir', self.output, '--json'],
                                                                    input=data, capture_output=True, cwd=config.parent, env={**os.environ, **settings}, timeout=60)
        found = json.loads(piped('--set', 'name=changed', '--set', 'max_wait_ms=7').stdout)
        self.assertTrue(found['ok'], found)
        folder = Path(found['data']['run']['directory'])
        self.assertEqual((0, 'PASS'), (lambda code, waited: (code, waited['data']['run']['validation']))(*self.ask('wait', folder)))
        self.assertEqual('changed', found['data']['run']['name'])
        kept = json.loads((folder/'runner.json').read_text())
        self.assertEqual(('stdin (changed)', None, ['name=changed', 'max_wait_ms=7'], 7), (kept['config'], kept.get('config_file'), kept['changes'], kept['resolved_config']['max_wait_ms']))
        again = self.ask('results', 'show', folder)[1]['data']['repeat']
        plan = self.ask(*shlex.split(again)[1:-1], '--dry-run')[1]['data']
        self.assertEqual(kept['config_sha256'], json.loads((folder/'runner.json').read_text())['config_sha256'])
        self.assertEqual(('changed', []), (plan['name'], plan.get('changes') or []))
        for bad, code in ((b'', 'CONFIG_INVALID'), (b'{', 'CONFIG_INVALID')):
            self.assertEqual(code, json.loads(piped(data=bad).stdout)['error']['code'])
        self.assertEqual('FAILED', json.loads(piped(BROKEN='crash').stdout)['error']['code'], 'nobody reads the pipe')
        self.assertEqual([folder], list(self.output.iterdir()))

    def test_a_started_run_with_changes_repeats_them(self):
        folder, found = self.start([*self.dynamic, '--set', 'max_wait_ms=7'])
        self.assertEqual(0, self.ask('wait', folder)[0])
        before = json.loads((folder/'runner.json').read_text())
        code, again = self.ask(*shlex.split(self.ask('results', 'show', folder)[1]['data']['repeat'])[1:-1])
        self.assertEqual((0, True), (code, again['ok']))
        after = json.loads((Path(again['data']['run']['directory'])/'runner.json').read_text())
        self.assertNotEqual(before['output_directory'], after['output_directory'])
        for key in ('config_sha256', 'trace_sha256', 'resolved_config'):
            self.assertEqual(before[key], after[key])

    def test_a_started_run_does_not_need_the_input_any_more(self):
        config = Path(self.dynamic[-1])
        process = self.begin('start', *self.dynamic, '--output-dir', self.output, BROKEN='wait')
        code, found = self.answer(process)
        self.assertEqual(0, code, found)
        for path in (config, *config.parent.glob('*/*.csv')):
            path.unlink()
        (self.base/'go').touch()
        code, found = self.ask('wait', found['data']['run']['directory'])
        self.assertEqual((0, 'PASS'), (code, found['data']['run']['validation']))
        again = self.ask('results', 'show', found['data']['run']['directory'])[1]['data']['repeat']
        self.assertIn('dynamic-request.json', again)


class AppTest(unittest.IsolatedAsyncioTestCase):
    """The app with real runs of its own and of others."""
    setUp, clear, end, lives, at, begin, answer, ask, start = (getattr(BackgroundTest, name) for name in ('setUp', 'clear', 'end', 'lives', 'at', 'begin', 'answer', 'ask', 'start'))
    until = BackgroundTest.until

    async def asyncSetUp(self):
        from lattora_jobs import Jobs
        for change in (patch.dict(os.environ, {'HOME': str(self.base)}), patch.object(Jobs, 'check'), patch.object(commands, 'PROGRAM', self.program), patch.object(shared, 'require_memory')):
            change.start()
            self.addCleanup(change.stop)

    async def soon(self, pilot, true):
        end = time.monotonic() + 30
        while not (found := true()):
            self.assertLess(time.monotonic(), end, 'it took too long')
            await pilot.pause(.02)
        return found

    def app(self):
        from lattora_workbench import Workbench
        return Workbench(self.output)

    async def test_a_run_of_the_app_outlives_it(self):
        from lattora_run_page import Run
        from lattora_widgets import Ask
        app = self.app()
        with patch.dict(os.environ, {'BROKEN': 'wait'}):
            async with app.run_test(size=(100, 30)) as pilot:
                app.start_arguments([*map(str, self.dynamic), '--output-dir', str(self.output)], 'My day')
                page = await self.soon(pilot, lambda: isinstance(app.screen, Run) and app.screen.data and app.screen)
                self.assertTrue(page.live)
                await pilot.press('q')
                await self.soon(pilot, lambda: isinstance(app.screen, Ask))
                await pilot.press('right', 'enter')
                await self.soon(pilot, lambda: app.return_code is not None)
        folder, runner = Path(page.data['output_directory']), int(self.pid.read_text())
        self.assertTrue(self.lives(runner))
        self.assertTrue(commands.runs.works(commands.runs.read(folder)))
        (self.base/'go').touch()
        self.assertEqual((0, 'PASS'), (lambda code, found: (code, found['data']['run']['validation']))(*self.ask('wait', folder)))
        app = self.app()
        async with app.run_test(size=(100, 30)) as pilot:
            app.open_run(folder)
            page = await self.soon(pilot, lambda: isinstance(app.screen, Run) and app.screen.scene and app.screen)
            self.assertIsNone(page.problem)

    async def test_the_app_stops_a_run_and_its_java(self):
        from lattora_run_page import Run
        folder, _ = self.start(HANG='production')
        child, app = self.at(folder, 'production'), self.app()
        async with app.run_test(size=(100, 30)) as pilot:
            app.open_run(folder)
            page = await self.soon(pilot, lambda: isinstance(app.screen, Run) and app.screen.following and app.screen)
            page.stop()
            await self.soon(pilot, lambda: page.problem)
            self.assertEqual('CANCELLED', page.problem.code)
        self.assertFalse(self.lives(child))

    async def test_a_killed_runner_is_told_at_once_with_the_way_to_end_its_java(self):
        from lattora_pages import Home
        from lattora_run_page import Run
        folder, _ = self.start(HANG='production')
        child, app = self.at(folder, 'production'), self.app()
        async with app.run_test(size=(100, 30)) as pilot:
            home = await self.soon(pilot, lambda: isinstance(app.screen, Home) and getattr(app.screen, 'found', None) and app.screen)
            outcomes = lambda: [row[2] for row in home.query_one('#w-recent').items]
            await self.soon(pilot, lambda: outcomes() == ['working'])
            app.open_run(folder)
            page = await self.soon(pilot, lambda: isinstance(app.screen, Run) and app.screen.following and app.screen)
            self.assertTrue(page.live)
            self.end(int(self.pid.read_text()))
            await self.soon(pilot, lambda: page.problem)
            self.assertFalse(page.live)
            self.assertEqual('RUN_LOST', page.problem.code)
            said = str(page.query_one('#w-text').content)
            self.assertIn(f'process {child} ', said)
            self.assertIn(f'kill {child}', said)
            app.go_home()
            await self.soon(pilot, lambda: outcomes() == ['lost'])
        self.assertTrue(self.lives(child))

    async def test_a_stop_that_fails_can_be_asked_again(self):
        from lattora_json import Failure
        from lattora_run_page import Run
        folder, _ = self.start(HANG='production')
        self.at(folder, 'production')
        app = self.app()
        async with app.run_test(size=(100, 30)) as pilot:
            app.open_run(folder)
            page = await self.soon(pilot, lambda: isinstance(app.screen, Run) and app.screen.following and app.screen)
            with patch.object(commands, 'cancel', side_effect=Failure('DATA_FOLDER_READ_ONLY', 'it is read-only')):
                page.stop()
                self.assertTrue(page.stopping)
                await self.soon(pilot, lambda: not page.stopping)
            self.assertTrue(page.live)
            self.assertIn('read-only', ' '.join(notification.message for notification in app._notifications))

    async def test_a_run_whose_folder_is_deleted_has_ended(self):
        from lattora_run_page import Run
        folder, _ = self.start(HANG='production')
        child, app = self.at(folder, 'production'), self.app()
        async with app.run_test(size=(100, 30)) as pilot:
            app.open_run(folder)
            page = await self.soon(pilot, lambda: isinstance(app.screen, Run) and app.screen.following and app.screen)
            self.end(int(self.pid.read_text()))
            self.end(child)
            folder.rename(self.base/'elsewhere')
            await self.soon(pilot, lambda: not page.live and page.problem)
            self.assertIn(page.problem.code, ('RUN_NOT_FOUND', 'RUN_LOST'))
            await pilot.press('l', 'escape', 'e', 'v', 'x', 'm')
            self.assertIsNone(app.return_code)


class RefusedStartTest(test_lattora_json.Call):
    """The checks before the start are those of `run --json`, and nothing starts if one fails."""
    def setUp(self):
        self.enterContext(patch.object(commands, 'launch', side_effect=AssertionError('it started')))
        self.place = ['--output-dir', self.folder_for_files()]

    def test_wrong_options(self):
        for code, arguments in (('USAGE', []), ('USAGE', ['--check']), ('USAGE', ['--profile', 'wrong']), ('USAGE', ['--profile', 'smoke', '--dry-run']),
                                ('PRESET_UNKNOWN', ['--profile', 'dynamic', '--preset', 'wrong']), ('CONFIG_UNREADABLE', ['--profile', 'scenario', '--config', 'none.json']),
                                ('INFEASIBLE', ['--profile', 'scenario', '--preset', 'known-answer-infeasible'])):
            with self.subTest(arguments=arguments):
                self.refused(code, 'start', *arguments, *self.place)

    def test_too_little_room(self):
        example = ['start', '--profile', 'smoke', *self.place]
        with patch.object(shared, 'usable_memory', return_value=1024**3):
            found = self.refused('MEMORY_LOW', *example)
            code, output, errors = self.call(*example)
        self.assertEqual((1024, True), (found['error']['value'], found['error']['retry']))
        self.assertEqual((1, ''), (code, output))
        self.assertIn('Close other programs', errors)
        with patch.object(commands.shutil, 'disk_usage', return_value=type('Usage', (), {'free': 1024**2})):
            self.refused('DISK_LOW', *example)
        with patch.object(context, 'writable', side_effect=lambda path: path != self.place[1]):
            found = self.refused('DATA_FOLDER_READ_ONLY', *example)
        self.assertIn(' start --profile smoke ', found['next'][0])

    def test_a_big_run_needs_the_yes_also_without_json(self):
        big = ['start', '--profile', 'research', *map(str, self.place)]
        found = self.refused('CONFIRMATION_NEEDED', *big)
        self.assertIn(' start --profile research ', found['error']['fix'])
        code, output, errors = self.call(*big)
        self.assertEqual((2, ''), (code, output))
        self.assertIn('--yes', errors)
        with patch.object(shared, 'require_memory'), self.assertRaisesRegex(AssertionError, 'it started'):
            commands.start([*big[1:], '--yes'], None)


class RefusedCancelTest(test_lattora_json.Call, test_lattora_runs.RunFolder):
    def refuse(self, code):
        before = sorted(self.folder.iterdir())
        found = self.refused(code, 'cancel', self.folder)
        self.assertEqual(before, sorted(self.folder.iterdir()), 'a refusal leaves no request')
        return found['error']['message']

    def test_runs_that_cannot_be_asked(self):
        self.refused('USAGE', 'cancel', 'latest', '--output-dir', self.output)
        self.unfinished()
        self.save(host='another-computer')
        self.assertIn('another-computer', self.refuse('NOT_SUPPORTED'))
        self.save(host=context.platform.node())
        self.refuse('RUN_LOST')
        (self.folder/'runner.lock').unlink()
        (self.folder/'run.lock').unlink()
        self.assertIn('older version', self.refuse('NOT_SUPPORTED'))
        self.assertIn('older version', self.refused('RUN_NOT_COMPLETE', 'wait', self.folder)['error']['message'])

    def test_a_folder_that_cannot_be_written(self):
        self.unfinished()
        with patch.object(commands.runs, 'locked', return_value=True), patch.object(Path, 'touch', side_effect=PermissionError(13, 'no')):
            self.refuse('DATA_FOLDER_READ_ONLY')

    def test_a_run_that_does_not_stop_in_time(self):
        self.unfinished()
        with patch.object(commands.runs, 'locked', return_value=True), patch.object(commands, 'STOP_SECONDS', 0):
            code, found, _ = self.frame('cancel', self.folder)
        self.assertEqual((3, False, 'running'), (code, found['data']['changed'], found['data']['runs'][0]['state']))
        self.assertTrue((self.folder/shared.CANCEL).exists(), 'the runner can still find the request')

    def test_too_little_memory_while_another_run_works(self):
        """Then the end of that run helps, and nobody has to close a program."""
        failed = self.output/'dynamic-failed'
        shutil.copytree(self.folder, failed)
        self.unfinished()
        problem = {'status': 'failed', 'exit_code': 1, 'error_code': 'MEMORY_LOW', 'error': 'Insufficient usable memory: 900 MiB available, 3072 MiB required'}
        (failed/'runner.json').write_text(json.dumps({**json.loads((failed/'runner.json').read_text()), **problem}))
        with patch.object(commands.runs, 'locked', return_value=True), patch.object(shared, 'usable_memory', return_value=1024**3):
            for arguments in (['start', '--profile', 'smoke', '--output-dir', self.output], ['wait', failed]):
                found = self.refused('MEMORY_LOW', *arguments)
                self.assertIn('work now: 1.', found['error']['fix'])
                self.assertIn(f'wait {commands.command(self.folder).split()[-1]}', found['next'][0])
            with patch.object(commands.runs, 'works', return_value=False):
                self.assertNotIn('work now', self.refused('MEMORY_LOW', 'wait', failed)['error']['fix'], 'the end of a run without a runner is not in sight')
            with patch.object(shared, 'require_memory', side_effect=ValueError('Cannot verify memory')):
                self.assertEqual([], self.refused('FAILED', 'start', '--profile', 'smoke', '--output-dir', self.output)['next'])
        self.assertIn('explain', self.refused('MEMORY_LOW', 'wait', failed)['next'][0])

    def test_what_to_do_after_a_run_without_a_result(self):
        """Not the last command again, because that is `wait`."""
        self.save(status='interrupted', exit_code=130, error='Interrupted by signal 2')
        for command in ('wait', 'explain'):
            code, found, _ = self.frame(command, self.folder)
            problem = found['error'] if command == 'wait' else found['data']['error']
            self.assertEqual(('CANCELLED', False), (problem['code'], problem['retry']))
            self.assertIn('lattora cancel', problem['message'])
        self.assertIn(' run --profile dynamic ', found['next'][0])
        self.unfinished()
        found = self.refused('RUN_LOST', 'wait', self.folder)
        self.assertIn('explain', found['next'][0])
        self.assertIn('disk was full', found['error']['message'])
        self.assertIn(' run --profile dynamic ', self.frame('explain', self.folder)[1]['next'][0])
        with patch.object(commands.shutil, 'disk_usage', return_value=type('Usage', (), {'free': 0})):
            self.assertIn('disk is full now', self.refused('RUN_LOST', 'wait', self.folder)['error']['message'])

    def test_a_failed_run_never_looks_like_one_that_still_works(self):
        """Java ends with exit code 3 when its heap is full."""
        for recorded, code in ((3, 1), (134, 134)):
            self.save(status='failed', exit_code=recorded, error='Production child failed with exit 3', error_code='ENGINE_FAILED')
            self.refused('ENGINE_FAILED', 'wait', self.folder, exit=code)

    def test_a_request_is_not_part_of_the_evidence(self):
        (self.folder/shared.CANCEL).touch()
        self.assertEqual('PASS', self.frame('results', 'show', self.folder)[1]['data']['run']['validation'])
        self.assertEqual(1, len(run_validation.validation_targets(self.folder)))

    def test_logs(self):
        code, found, _ = self.frame('logs', self.folder, '--lines', '1')
        self.assertEqual(('console', 1), (found['data']['part'], len(found['data']['lines'])))
        self.assertGreater(found['data']['lines_total'], 1)
        self.assertIn('no text in its build log', self.call('logs', self.folder, '--part', 'build')[1])


if __name__ == '__main__':
    unittest.main()
