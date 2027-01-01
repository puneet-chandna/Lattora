"""start, wait, logs and cancel, with real processes and a stand-in for the engine: a run must outlive its command, and must stop only when asked."""
from argparse import Namespace
from contextlib import redirect_stdout, suppress
import io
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
import threading
import time
import unittest
from unittest.mock import patch

import lattora_commands as commands
import lattora_context as context
import lattora_jobs
import lattora_json
import research_runner as shared
import run_validation
from test_apart import setUpModule
import test_dynamic_runner
import test_lattora_json
import test_lattora_runs

# The program `lattora` without Java. HANG names a stage that never ends, and BROKEN a way to die early, `wait`: for the file `go` before the engine, or `slow`: for it after the first lines of `start`.
# TOLD is a file for everything that this program cannot say when its terminal is gone.
# GONE is `stage error`: at this stage it waits until the test has closed its terminal. From then on, unless the error is `none`, what it does with
# that terminal fails as on macOS: a write with this error, what asks about it too, and a child that gets it as its stdin ends with 1.
PROGRAM = '''
import atexit, errno, faulthandler, io, os, subprocess, sys, termios, time, traceback
from pathlib import Path
sys.path.insert(0, {scripts!r})
import lattora, lattora_commands, lattora_json, research_runner as shared
lattora_commands.PROGRAM = Path(__file__)
if os.environ.get('BROKEN') == 'silent' and sys.argv[1] == 'start':
    lattora_commands.runs.row = lambda run: time.sleep(60)      # It knows the folder, but it never answers.
if os.environ.get('BROKEN') == 'slow' and sys.argv[1] == 'start':
    say, first = lattora_json.say, []
    def slowly(*given, **keywords):
        while first and not Path({pid!r}).with_name('go').exists():
            time.sleep(.05)
        first.append(say(*given, **keywords))
    lattora_json.say = slowly
run, broken, told = shared.ProcessControl.run, os.environ.get('BROKEN'), open(os.environ.get('TOLD') or os.devnull, 'a', buffering=1)

def hang(self, command, log, stage, **keywords):
    if stage == os.environ.get('HANG'):
        command = [sys.executable, '-c', 'import time; time.sleep(60)']
    try:
        return run(self, command, log, stage, **keywords)
    finally:
        print(stage, 'has ended:', self.last_exit_code if hasattr(self, 'last_exit_code') else sys.exception(), file=told)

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

def full(*given, **keywords):
    raise OSError(errno.ENOSPC, 'No space left on device')

shared.ProcessControl.run, shared.check_environment, shared.prepare_artifact = hang, environment, artifact
shared.require_memory = lambda heap: None
shared.capture_provenance = lambda control, metadata, outer, root: metadata.update(source_dirty=False, source_revision='a' * 40)
if os.environ.get('TOLD'):
    sys.unraisablehook = lambda found: traceback.print_exception(found.exc_value, file=told)
    faulthandler.enable(told)
    faulthandler.dump_traceback_later(170, file=told)       # Only when it hangs: this can crash a program that still works (Python 3.11).
    command = lattora._main

    def explained(*given):
        try:
            code = command(*given)
            print('the command ends with', code, file=told)
            return code
        except BaseException:
            traceback.print_exc(file=told)
            raise
    lattora._main = explained
if os.environ.get('GONE'):
    import cloudsim, lattora_shell
    point, error = os.environ['GONE'].split()
    device, usual = os.fstat(0).st_rdev, dict(write=os.write, isatty=os.isatty, get_terminal_size=os.get_terminal_size, fstat=os.fstat)
    popen = subprocess.Popen.__init__

    class Plainly(io.RawIOBase):        # So that the errors below also reach what is printed.
        name, mode = '<terminal>', 'wb'
        def __init__(self, number): self.number = number
        def fileno(self): return self.number
        def isatty(self): return os.isatty(self.number)
        def writable(self): return True
        def write(self, data): return os.write(self.number, data)

    sys.stdout, sys.stderr = (io.TextIOWrapper(io.BufferedWriter(Plainly(number)), 'utf-8', line_buffering=True) for number in (1, 2))

    def dead(number):
        return usual['fstat'](number).st_rdev == device

    def failing(name, kind, *wrong):
        def ask(number=1, *given):
            if dead(number):
                raise kind(*wrong)
            return usual[name](number, *given)
        return ask

    def child(self, command, *given, **keywords):
        if keywords.get('stdin') is None and dead(0):
            command = [sys.executable, '-c', 'raise SystemExit("this process got the terminal that is gone")']
        popen(self, command, *given, **keywords)

    def close():
        Path(os.environ['TOLD'] + ' there').touch()
        end = time.monotonic() + 40
        while not Path(os.environ['TOLD'] + ' gone').exists() and time.monotonic() < end:
            time.sleep(.02)
        if error != 'none':
            os.write = failing('write', OSError, getattr(errno, error), os.strerror(getattr(errno, error)))
            os.get_terminal_size = failing('get_terminal_size', OSError, errno.ENXIO, 'Device not configured')
            os.fstat = failing('fstat', OSError, errno.EBADF, 'Bad file descriptor')
            os.isatty = lambda number: not dead(number) and usual['isatty'](number)
            for name in ('tcgetattr', 'tcsetattr', 'tcdrain', 'tcflow', 'tcflush'):
                usual[name] = getattr(termios, name)
                setattr(termios, name, failing(name, termios.error, errno.ENXIO, 'Device not configured'))
            subprocess.Popen.__init__ = child

    def before(owner, name, wanted=None, after=False):
        work = getattr(owner, name)
        def do(*given, **keywords):
            if wanted is not None and wanted not in given:
                return work(*given, **keywords)
            setattr(owner, name, work)
            if after:
                found = work(*given, **keywords)
                close()
                return found
            close()
            return work(*given, **keywords)
        setattr(owner, name, do)
    if point == 'exit':
        atexit.register(close)          # Only Python itself works after this.
    else:
        before(*dict(start=(cloudsim, 'execute'), engine=(shared.ProcessControl, 'run', 'production'), check=(shared.ProcessControl, 'run', 'production-validation'),
                     finish=(shared, 'finish'), result=(lattora_shell.Shell, 'result'), flush=(lattora_shell.Shell, 'result', None, True))[point])
if broken == 'last':        # The disk is full when the run is over.
    save = shared.save_metadata
    shared.save_metadata = lambda outer, metadata: full() if metadata['exit_code'] is not None else save(outer, metadata)
if broken == 'log':         # It is full for the log of the run, which is evidence.
    shared.Dashboard.log_line = shared.ProcessControl.log_line = full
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
        self.gone = set()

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
            self.assertTrue(more := self.drawn(inside, 60), text)
            text += more
        self.assertIn(b'Started dynamic-', text)
        folder, = self.output.iterdir()
        child = self.at(folder, 'production')
        os.close(inside)        # The terminal closes, and an agent ends every process of its command.
        with suppress(PermissionError):         # macOS says this if the shell has already ended with its terminal. The next line proves that it has.
            self.end(-shell.pid)
        shell.wait(20)
        self.end(int(self.pid.read_text()), signal.SIGHUP)
        time.sleep(.5)
        self.assertTrue(self.lives(child))
        self.assertEqual((3, 'running'), (lambda code, found: (code, found['data']['runs'][0]['state']))(*self.ask('wait', folder, '--timeout', '0')))
        self.assertEqual(0, self.ask('cancel', folder)[0])

    def in_window(self, name, *more, **settings):
        """`lattora run` with nohup in a window. Return its process, the other side of the window, and the folder of its results."""
        output, (master, slave) = self.base/name, pty.openpty()
        process = subprocess.Popen([sys.executable, '-B', self.program, 'run', *map(str, self.dynamic), '--output-dir', output, *more], stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                                   env={**os.environ, 'TERM': 'xterm-256color', 'LANG': 'C.UTF-8', 'TOLD': str(output) + '.told', **settings}, preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
        os.close(slave)
        self.addCleanup(lambda: (process.kill(), process.wait(20)))
        self.addCleanup(self.close, master)     # Before that: on macOS a program that ends waits until its last words are read, or its window is closed.
        return process, master, output

    def close(self, master):
        if master not in self.gone:
            self.gone.add(master)
            os.close(master)

    def drawn(self, master, seconds=.02):
        try:
            return os.read(master, 65536) if select.select([master], [], [], seconds)[0] else b''
        except OSError:         # On Linux this is the end: the program has ended.
            return b''

    def everything(self, process, output, text=b''):
        """All that a run without its window has left, so that a failure on another computer explains itself."""
        said = [f'exit code: {process.poll()}', f'last on the terminal: {text[-600:]!r}']
        for path in (Path(str(output) + '.told'), *sorted(output.glob('*/runner.json')), *sorted(output.glob('**/*.log'))):
            said.append(f'--- {path.name}\n' + (path.read_text(errors='replace')[-6000:] if path.exists() else 'is not there'))
        return '\n'.join(said)

    def ends(self, process, output, code=0, text=b''):
        try:
            process.wait(180)     # Several runs at once on a slow computer need more than a minute.
        except subprocess.TimeoutExpired:
            pass
        self.assertEqual(process.poll(), code, self.everything(process, output, text))
        record = json.loads(next(output.glob('*/runner.json')).read_text())
        self.assertEqual((record['status'], record['exit_code'], record['validation']), ('failed', 1, 'NOT_RUN') if code else ('complete', 0, 'PASS'), self.everything(process, output, text))
        return next(output.glob('*/console.log')).read_text()

    def test_a_run_goes_on_when_its_terminal_is_gone(self):
        """`lattora run` with nohup, whose window somebody closes: the run ends well, and its exit code says so."""
        process, master, output = self.in_window('gone', BROKEN='wait')
        text = b''
        while b'ctrl+c stops it' not in text:
            self.assertTrue(more := self.drawn(master, 30), self.everything(process, output, text))
            text += more
        self.until(lambda: next(output.glob('dynamic-*/runner.json'), None))
        self.close(master)
        (self.base/'go').touch()
        self.assertEqual(self.ends(process, output, text=text).count('UI_WARNING'), 1, self.everything(process, output, text))

    def test_a_terminal_that_is_gone_never_changes_the_exit_code(self):
        """At each step of a run, with the errors of Linux and of macOS, also for a run that fails."""
        steps = ('start', 'engine', 'check', 'finish', 'result', 'flush', 'exit')
        for code, error, *more in ((0, 'none'), (0, 'EIO'), (0, 'ENXIO'), (0, 'EPIPE'), (0, 'EIO', '--plain'), (1, 'EIO')):
            if code:
                engine = self.base/'engine.py'
                engine.write_text(engine.read_text().replace("mode = 'complete'", "mode = 'broken'"))
            with self.subTest(code=code, error=error, more=more):
                running = {step: self.in_window(f'{step} {error} {code}{more}', *more, GONE=f'{step} {error}') for step in steps if not (code and step == 'check' or more and step in ('result', 'flush'))}
                text = dict.fromkeys(running, b'')
                waiting, end = dict(running), time.monotonic() + 160
                while waiting and time.monotonic() < end:
                    for step, (process, master, output) in list(waiting.items()):
                        text[step] += self.drawn(master)
                        if process.poll() is not None or Path(str(output) + '.told there').exists():
                            self.close(master)
                            Path(str(output) + '.told gone').touch()
                            del waiting[step]
                self.assertFalse(waiting)
                for step, (process, master, output) in running.items():
                    with self.subTest(step=step):
                        self.assertTrue(Path(str(output) + '.told there').exists(), self.everything(process, output, text[step]))
                        log = self.ends(process, output, code, text[step])
                        self.assertLessEqual(log.count('UI_WARNING'), 1)

    def test_a_terminal_that_was_closed_before_the_start(self):
        """`nohup sh -c "lattora run …; lattora run …"` in a window that is closed during the first run: the second starts in a closed terminal.
        It works and says so, `start` too. What only shows something ends well, as in a window that is closed a moment later."""
        def begin(name, *command, only=None, **settings):
            master, slave = pty.openpty()
            os.close(master)
            process = subprocess.Popen([sys.executable, '-B', self.program, *map(str, command)], start_new_session=True, preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN),
                                       env={**os.environ, 'TERM': 'xterm-256color', 'TOLD': f'{self.base/name}.told', **settings},
                                       **{stream: slave if only in (None, stream) else subprocess.DEVNULL for stream in ('stdin', 'stdout', 'stderr')})
            os.close(slave)
            self.addCleanup(lambda: (process.kill(), process.wait(20)))
            return process, self.base/name
        runs = [begin(f'{number}', 'run', *self.dynamic, *more, '--output-dir', self.base/f'{number}', only=only)
                for number, (only, *more) in enumerate(((None,), (None, '--json'), (None, '--plain'), ('stdin', '--json'), ('stdout', '--json'), ('stderr', '--json')))]
        for process, output in runs:
            with self.subTest(command=process.args[3:]):
                self.ends(process, output)
        started, output = begin('started', 'start', *self.dynamic, '--json', '--output-dir', self.base/'started')
        self.assertEqual(started.wait(60), 0, self.everything(started, output))
        folder, = output.glob('dynamic-*')
        self.assertEqual(self.ask('wait', folder)[0], 0, self.everything(started, output))
        for command in (['results', 'show', folder, '--json'], ['results', 'show', folder], ['presets'], ['--version']):
            with self.subTest(command=command):
                process, output = begin('shown', *command)
                self.assertEqual(process.wait(60), 0, self.everything(process, output))
        self.assertEqual(begin('wrong', 'results', 'show', 'nothing', '--json')[0].wait(60), 2)

    def test_a_command_forgets_a_terminal_that_was_closed_before(self):
        """The first three files are /dev/null then, also for the programs that it starts, and no file that it opens takes their place.
        On macOS such a terminal may not even tell what it is. With an error that says nothing about a window, the text must still arrive."""
        program = '''
import errno, os, sys, termios
sys.path.insert(0, sys.argv[1])
import lattora_terminal as terminal
said, fstat, nothing = int(sys.argv[2]), os.fstat, os.stat(os.devnull).st_rdev
def dead(number):
    if number < 3 and fstat(number).st_rdev != nothing: raise OSError(errno.EBADF, 'Bad file descriptor')
    return fstat(number)
def refused(number): raise termios.error(errno.EPERM, 'Operation not permitted')
if sys.argv[3] == 'dead': os.fstat = dead
if sys.argv[3] == 'refused': termios.tcgetattr = refused
terminal.keep()
print('text')
lost = terminal.settle()
os.write(said, str([fstat(number).st_rdev == nothing and os.get_inheritable(number) for number in range(3)]).encode())
sys.exit(bool(lost))
'''
        for how, expected in (('none', True), ('closed', True), ('dead', True), ('refused', False)):
            with self.subTest(how=how):
                (read, write), (master, slave) = os.pipe(), pty.openpty()
                if how != 'refused':
                    os.close(master)
                command = [sys.executable, '-B', '-c', program, str(Path(__file__).parent), str(write), how]
                if how == 'none':
                    command = ['/bin/sh', '-c', 'exec "$@" <&- >&- 2>&-', 'sh', *command]
                process = subprocess.Popen(command, stdin=slave, stdout=slave, stderr=slave, pass_fds=[write], start_new_session=True)
                self.addCleanup(lambda process=process: (process.kill(), process.wait(20)))
                os.close(slave)
                os.close(write)
                if how == 'refused':
                    self.assertIn(b'text', self.drawn(master, 60))
                    os.close(master)
                self.assertEqual((process.wait(60), os.read(read, 100).decode()), (0, str([expected] * 3)))
                os.close(read)

    def unread(self, *command, lost='stdout', how='closed', **settings):
        """The exit code of a command, and what arrived at its other stream: nobody reads this one (`closed`), or its disk is full (`full`)."""
        if how == 'closed':
            read, write = os.pipe()
            os.close(read)
        else:
            write = os.open('/dev/full', os.O_WRONLY)
        other = {'stdout': 'stderr', 'stderr': 'stdout'}[lost]
        process = subprocess.Popen([sys.executable, '-B', self.program, *map(str, command)], stdin=subprocess.DEVNULL, env={**os.environ, **settings}, start_new_session=True,
                                   **{lost: write, other: subprocess.PIPE})
        os.close(write)
        self.addCleanup(lambda: (process.kill(), process.wait(20), getattr(process, other).close()))
        return process

    def said(self, process):
        text = ''.join(part.decode() for part in process.communicate(timeout=60) if part)
        self.assertNotIn('Traceback', text)
        return process.returncode, text

    def ways(self):
        """macOS has no /dev/full."""
        return [how for how in ('closed', 'full') if how == 'closed' or Path('/dev/full').exists()]

    def test_a_run_keeps_its_exit_code_when_nobody_can_read_its_answer(self):
        """The code is that of the record, and one line on stderr says where the run is."""
        engine = self.base/'engine.py'
        for how in self.ways():
            for more, settings in ((['--json'], {}), (['--plain'], {}), (['--json'], {'PYTHONUNBUFFERED': '1'}), (['--json', 'broken'], {})):
                with self.subTest(how=how, more=more, settings=settings):
                    output, good = self.base/f'{how}{more}{len(settings)}', 'broken' not in more
                    if not good:
                        engine.write_text(engine.read_text().replace("mode = 'complete'", "mode = 'broken'"))
                    code, text = self.said(self.unread('run', *self.dynamic, more[0], '--output-dir', output, how=how, **settings))
                    engine.write_text(engine.read_text().replace("mode = 'broken'", "mode = 'complete'"))
                    folder, = output.iterdir()
                    record = json.loads((folder/'runner.json').read_text())
                    self.assertEqual((code, record['exit_code'], record['validation']), (0, 0, 'PASS') if good else (1, 1, 'NOT_RUN'), text)
                    said = [line for line in text.splitlines() if 'could not be written' in line]
                    self.assertEqual(len(said), 1, text)
                    self.assertIn(str(folder), said[0])
            output = self.base/f'{how} stopped'
            process = self.unread('run', *self.dynamic, '--json', '--output-dir', output, how=how, HANG='production')
            self.at(self.until(lambda: next(output.glob('*/runner.json'), None)).parent, 'production')
            self.end(process.pid, signal.SIGTERM)
            code, text = self.said(process)
            self.assertEqual((code, json.loads(next(output.glob('*/runner.json')).read_text())['exit_code'], text.count('could not be written')), (143, 143, 1), text)

    def test_a_command_whose_answer_is_all_it_does_fails_without_it(self):
        """--dry-run and --help belong to `run`, but nothing has run."""
        folder, _ = self.start()
        self.ask('wait', folder)
        for how in self.ways():
            for command in (['--version'], ['presets'], ['presets', '--json'], ['results', 'show', folder], ['results', 'show', folder, '--json'], ['run', '--help'], ['run', '--help', '--json'],
                            ['run', *self.dynamic, '--dry-run'], ['run', *self.dynamic, '--dry-run', '--json'], ['--profile', 'smoke', '--dry-run'], ['wait', folder, '--json']):
                with self.subTest(how=how, command=command):
                    code, text = self.said(self.unread(*command, how=how))
                    self.assertEqual((code, text.count('could not be written')), (1, how == 'full'), text)
        self.assertEqual(self.said(self.unread('results', 'show', 'nothing', '--json'))[0], 2, 'a worse code stays')

    def test_a_run_is_not_started_if_nobody_hears_of_it(self):
        for how in self.ways():
            with self.subTest(how=how):
                output = self.base/how
                code, text = self.said(self.unread('start', *self.dynamic, '--json', '--output-dir', output, how=how, HANG='production'))
                self.assertEqual((code, 'stops again' in text), (1, True), text)
                record, = output.glob('*/runner.json')
                self.assertEqual(self.until(lambda: json.loads(record.read_text())['exit_code']), 143)

    def test_a_run_that_was_announced_goes_on(self):
        """The reader takes what names the run and leaves, so the last line does not arrive."""
        read, write = os.pipe()
        process = subprocess.Popen([sys.executable, '-B', self.program, 'start', *map(str, self.dynamic), '--output-dir', self.output], stdin=subprocess.DEVNULL, stdout=write, stderr=subprocess.PIPE,
                                   env={**os.environ, 'BROKEN': 'slow'}, start_new_session=True)
        os.close(write)
        self.addCleanup(lambda: (process.kill(), process.wait(20), process.stderr.close()))
        got = b''
        while got.count(b'\n') < 2:
            self.assertTrue(part := os.read(read, 1), got)
            got += part
        os.close(read)
        self.pid.with_name('go').touch()
        code, text = self.said(process)
        folder = Path(got.decode().splitlines()[1].removeprefix('Folder: '))
        self.assertEqual((code, 'stops again' in text, text.count('could not be written')), (0, False, 1), text)
        self.assertIn(str(folder), text)
        self.assertEqual((0, 'PASS'), (lambda code, waited: (code, waited['data']['run']['validation']))(*self.ask('wait', folder)))

    def test_the_progress_of_a_run_never_stops_it(self):
        """Its evidence does: a disk that is really full is an error."""
        for how in self.ways():
            with self.subTest(how=how):
                code, text = self.said(self.unread('run', *self.dynamic, '--json', '--output-dir', self.base/how, lost='stderr', how=how))
                found = json.loads(text)
                self.assertEqual((code, found['ok'], found['data']['run']['validation']), (0, True, 'PASS'), text)
        for broken in ('log', 'last'):
            with self.subTest(broken=broken):
                code, found = self.ask('run', *self.dynamic, '--output-dir', self.base/broken, BROKEN=broken)
                self.assertEqual((code, found['ok'], found['error']['code']), (1, False, 'DISK_LOW'), found)

    def test_a_letter_that_the_terminal_does_not_know_never_stops_a_run(self):
        for more in ('--plain', '--json'):
            for encoding in ('ascii', 'latin-1'):
                with self.subTest(more=more, encoding=encoding):
                    output = self.base/f'résultats → {encoding} {more}'
                    done = subprocess.run([sys.executable, '-B', self.program, 'run', *map(str, self.dynamic), more, '--output-dir', output], stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                                          env={**os.environ, 'PYTHONIOENCODING': encoding + ':strict'})
                    record = json.loads(next(output.glob('*/runner.json')).read_text())
                    self.assertEqual((0, 0, 'PASS'), (done.returncode, record['exit_code'], record['validation']), done.stderr)
                    self.assertNotIn(b'Traceback', done.stdout + done.stderr)
                    if more == '--plain':
                        self.assertIn(b'\\u2192', done.stdout)

    def test_a_run_says_that_it_is_valid_only_after_its_record_says_so(self):
        for more in (['--plain'], ['--json']):
            for broken in ('', 'last'):
                with self.subTest(more=more, broken=broken):
                    output = self.base/f'{more}{broken}'
                    done = subprocess.run([sys.executable, '-B', self.program, 'run', *map(str, self.dynamic), *more, '--output-dir', output], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                          timeout=60, env={**os.environ, 'BROKEN': broken})
                    folder, = output.iterdir()
                    record = json.loads((folder/'runner.json').read_text())
                    self.assertEqual((done.returncode, record['status'], 'VALIDATED' in done.stdout + done.stderr), (1, 'production-validation', False) if broken else (0, 'complete', True), done)
                    self.assertEqual((folder/'console.log').read_text().count('VALIDATED'), 1, 'the log has it once, before the record is saved')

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

    def test_a_run_goes_on_from_the_moment_when_somebody_asked_for_it(self):
        """The app is killed or its window is closed while the runner still loads, so nobody has heard which folder it gets."""
        for number in (signal.SIGKILL, signal.SIGHUP):
            with self.subTest(number=number):
                self.output = self.base/f'at once {number}'
                self.pid.unlink(missing_ok=True)
                arguments = [*map(str, self.dynamic), '--output-dir', str(self.output)]
                app = subprocess.Popen([sys.executable, '-B', '-c', 'import json, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import cloudsim, lattora_commands, lattora_jobs; '
                                        'lattora_commands.PROGRAM = Path(sys.argv[2]); given = json.loads(sys.argv[3]); lattora_jobs.launch(cloudsim.parse_args(given), given, lattora_jobs.Order())',
                                        str(Path(commands.__file__).parent), str(self.program), json.dumps(arguments)], env={**os.environ, 'BROKEN': 'late'}, start_new_session=True)
                self.until(lambda: self.pid.is_file() and self.pid.read_text())
                app.send_signal(number)
                self.assertEqual(-number, app.wait(30))
                self.assertFalse(self.output.exists(), 'it was closed before the run had a folder')
                folder = self.until(lambda: self.output.is_dir() and next(self.output.glob('*/runner.json'), None)).parent
                self.assertEqual((0, 'PASS'), (lambda code, found: (code, found['data']['run']['validation']))(*self.ask('wait', folder)))

    def test_a_run_that_was_stopped_never_goes_on_when_the_app_is_gone(self):
        """`late`: the runner still loads. `wait`: it has a folder, but the app has not heard of it. The app ends directly after the stop."""
        for number, broken in ((signal.SIGKILL, 'late'), (signal.SIGHUP, 'late'), (signal.SIGKILL, 'wait')):
            with self.subTest(number=number, broken=broken):
                self.output = self.base/f'stopped {number} {broken}'
                self.pid.unlink(missing_ok=True)
                arguments = [*map(str, self.dynamic), '--output-dir', str(self.output)]
                app = subprocess.Popen([sys.executable, '-B', '-c', """
import json, os, signal, sys, threading, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import cloudsim, lattora_commands, lattora_jobs
lattora_commands.PROGRAM = Path(sys.argv[2])
given, seen, number, order = json.loads(sys.argv[3]), Path(sys.argv[4]), int(sys.argv[5]), lattora_jobs.Order()
threading.Thread(target=lattora_jobs.launch, args=(cloudsim.parse_args(given), given, order), daemon=True).start()
end = time.monotonic() + 30
while not (seen.is_file() and seen.read_text() or list(seen.glob('*/runner.json'))) and time.monotonic() < end:
    time.sleep(.005)
order.stop()
os.kill(os.getpid(), number)
""", str(Path(commands.__file__).parent), str(self.program), json.dumps(arguments), str(self.pid if broken == 'late' else self.output), str(int(number))],
                                       env={**os.environ, 'BROKEN': broken}, start_new_session=True)
                self.assertEqual(-number, app.wait(40))
                self.until(lambda: not self.lives(int(self.pid.read_text())))
                if broken == 'late':
                    self.assertFalse(self.output.exists())
                else:
                    self.assertEqual('interrupted', json.loads(next(self.output.glob('*/runner.json')).read_text())['status'])

    async def test_a_run_that_was_stopped_before_it_had_a_folder_does_not_outlive_the_app(self):
        from lattora_run_page import Run
        for leave in (True, False):
            app, self.output = self.app(), self.base/f'stopped {leave}'
            self.pid.unlink(missing_ok=True)
            with self.subTest(leave=leave), patch.dict(os.environ, {'BROKEN': 'late'}):
                async with app.run_test(size=(100, 30)) as pilot:
                    app.start_arguments([*map(str, self.dynamic), '--output-dir', str(self.output)], 'My day')
                    page = await self.soon(pilot, lambda: isinstance(app.screen, Run) and app.screen)
                    await self.soon(pilot, lambda: self.pid.is_file() and self.pid.read_text())
                    page.stop()
                    if leave:
                        app.exit()
                    else:
                        await self.soon(pilot, lambda: page.problem)
                        self.assertEqual(('CANCELLED', False), (page.problem.code, page.live))
                self.until(lambda: not self.lives(int(self.pid.read_text())))
                self.assertFalse(self.output.exists())

    async def test_a_run_that_was_stopped_before_its_runner_never_starts(self):
        from lattora_run_page import Run
        for leave, reasons in ((True, []), (False, []), (False, ['It is big.'])):
            go, app, begun = threading.Event(), self.app(), patch.object(commands.subprocess, 'Popen')

            def prepare(options):
                go.wait(20)
                return None, reasons
            with self.subTest(leave=leave, reasons=reasons), patch('lattora_workbench.prepare', prepare), begun as begun:
                async with app.run_test(size=(100, 30)) as pilot:
                    app.start_arguments([*map(str, self.dynamic), '--output-dir', str(self.output)], 'My day')
                    page = await self.soon(pilot, lambda: isinstance(app.screen, Run) and app.screen)
                    page.stop()
                    if leave:
                        app.exit()
                    go.set()
                    if not leave:
                        await self.soon(pilot, lambda: page.problem)
                        self.assertEqual('CANCELLED', page.problem.code)
                        self.assertIs(page, app.screen)
                begun.assert_not_called()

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
            with patch.object(commands, 'leave_request', side_effect=Failure('DATA_FOLDER_READ_ONLY', 'it is read-only')):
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


class PipeTest(test_lattora_json.Call):
    """The pipe to a runner is closed on each way, at once and not when Python cleans up. What the runner read from it is in a file."""
    def setUp(self):
        for number in lattora_json.SIGNALS:         # An answer that is shown switches them off, and the tests after this one need them.
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        self.folder = Path(self.folder_for_files())
        program = self.folder/'program.py'
        self.enterContext(patch.object(commands, 'PROGRAM', program))
        self.enterContext(patch.object(shared, 'last_run', None))
        self.enterContext(patch.object(commands, 'inputs', return_value='[0]'))
        program.write_text("import json, os, sys; from pathlib import Path; here = Path(__file__).parent; print('words'); print(json.dumps(json.loads((here/'says').read_text())), flush=True)\n"
                           "read = sys.stdin.buffer.read(); (here/'part').write_bytes(read); (here/'part').rename(here/'read')\n")
        (self.folder/'says').write_text(json.dumps({'directory': str(self.folder)}))
        self.begun, self.popen = [], subprocess.Popen

        def start(*given, **keywords):
            self.begun.append(self.popen(*given, **keywords))
            return self.begun[-1]
        self.enterContext(patch.object(commands.subprocess, 'Popen', start))
        self.addCleanup(lambda: [process.wait(20) for process in self.begun])

    def read(self):
        process, = self.begun
        self.assertEqual((True, True), (process.stdin.closed, process.stdout.closed))
        process.wait(20)
        return (self.folder/'read').read_bytes()

    def test_a_runner_is_told_once_or_hears_only_the_end(self):
        for told, expected in (True, b'config1'), (False, b'config'):
            with self.subTest(told=told):
                self.begun.clear()
                folder, pipe = commands.launch('[0]', [], b'config')
                self.assertFalse(pipe.closed)
                commands.known(folder, pipe, told)
                self.assertEqual((expected, folder if told else None), (self.read(), shared.last_run))
                shared.last_run = None

    def test_a_runner_that_has_ended_is_no_error(self):
        folder, pipe = commands.launch('[0]', [])
        self.begun[0].kill()
        self.begun[0].wait(20)
        commands.known(folder, pipe, True)
        self.assertTrue(pipe.closed)

    def test_a_start_that_fails_lets_go_of_the_pipe(self):
        """Before there is a folder, while its record is read, and while the answer is written."""
        (self.folder/'says').write_text(json.dumps({'code': 'DISK_LOW', 'message': 'full'}))
        with patch.object(self.popen, 'wait', lambda process, *given: None), self.assertRaises(commands.Failure):       # This runner waits for the end of the pipe.
            commands.launch('[0]', [])
        self.assertEqual(b'', self.read())
        (self.folder/'says').write_text(json.dumps({'directory': str(self.folder)}))
        arguments = ['start', '--profile', 'smoke', '--output-dir', str(self.folder/'none')]
        for name, problem in (('read', patch.object(commands.runs, 'read', side_effect=OSError('gone'))), ('answer', patch('lattora_json.print_json', side_effect=ValueError('no answer')))):
            with self.subTest(name), patch.object(shared, 'require_memory'), patch.object(commands, 'planned', return_value=(None, [])), patch.object(commands, 'allow'), \
                 patch.object(commands.runs, 'read', return_value={'state': 'running', 'output_directory': str(self.folder)}), patch.object(commands.runs, 'row', return_value={'id': 'x', 'directory': str(self.folder)}), \
                 problem, redirect_stdout(io.StringIO()):
                self.begun.clear()
                with self.assertRaises((OSError, ValueError)):
                    lattora_json.show(commands.start(arguments[1:], None), True)
                self.assertEqual(b'', self.read())

    def test_the_app_says_it_at_once_and_does_not_keep_the_ended_process(self):
        order = lattora_jobs.Order()
        self.assertEqual(self.folder, lattora_jobs.launch(Namespace(stdin=b'config'), ['--plain'], order))
        self.assertEqual(b'config1', self.read())
        self.until(lambda: order.process.returncode == 0)

    until = BackgroundTest.until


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
