"""A signal at any moment of the start leaves the terminal as it was, with the exit code that a shell expects."""
from contextlib import suppress
import fcntl
import json
import os
from pathlib import Path
import pty
import select
import signal
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import termios
import threading
import time
import unittest

import lattora_context
from test_research_runner import process_alive

# The start of the app, with a stop at one of its steps: `libraries` are loaded, or the app is there but does not listen yet, or it works.
START = '''
import os, sys, time
sys.path.insert(0, sys.argv[1])
import cloudsim, lattora_splash as splash
step = sys.argv[2]
def ready():
    os.write(2, b'READY')           # Textual keeps what is printed.
def wait():
    ready()
    time.sleep(1)
if step == 'libraries':
    class Slow:
        def find_spec(self, name, *more):
            if name == 'lattora_workbench':
                wait()
                time.sleep(30)
    sys.meta_path.insert(0, Slow())
else:
    import lattora_workbench as workbench
    from lattora_jobs import Jobs
    Jobs.check = lambda self, java=None: None
    if step == 'app':
        first = workbench.Workbench.on_mount
        workbench.Workbench.on_mount = lambda self: (wait(), first(self))
    else:
        first = workbench.Home.opened
        workbench.Home.opened = lambda self: (first(self), ready())
if len(sys.argv) > 3:
    # What a closed terminal gives to a reader depends on the system.
    import errno, termios, traceback
    how, told, read = sys.argv[3], open(sys.argv[4] + '/told', 'a', buffering=1), os.read
    def reading(number, size):
        try:
            termios.tcgetattr(number) if number == 0 else None
        except termios.error:
            if how == 'eof':
                return b''
            if how == 'error':
                raise OSError(errno.EIO, 'Input/output error')
        return read(number, size)
    os.read = reading
    sys.excepthook = lambda *error: traceback.print_exception(*error, file=told)
sys.exit(cloudsim.main([]))
'''

# A terminal that takes some more bytes and then stands still. macOS does that; here the number is known.
STILL = '''
import fcntl, os, sys, time
sys.path.insert(0, sys.argv[1])
takes, step, there, real = sys.argv[2], sys.argv[3], sys.argv[4], os.write
left = [None if takes == 'None' else int(takes)]
def write(number, data):
    if step == 'job' and os.path.exists(there + '.job') and splash.owner.process:         # The app knows its job.
        left[0] = 0
    if left[0] is None or not os.isatty(number):
        return real(number, data)
    if not left[0]:
        if step != 'job':
            open(there, 'w').close()
        if fcntl.fcntl(number, fcntl.F_GETFL) & os.O_NONBLOCK:
            raise BlockingIOError
        while True:
            time.sleep(.05)
    part = bytes(data[:left[0]])
    left[0] -= len(part)
    return real(number, part)
os.write = write
import cloudsim, lattora_jobs as jobs, lattora_splash as splash
if step == 'job':           # It says nothing and works on.
    with open(there + '.py', 'w') as worker:
        worker.write(f'import os, time\\nwith open({there!r} + ".new", "w") as file: file.write(str(os.getpid()))\\nos.rename({there!r} + ".new", {there!r} + ".job")\\ntime.sleep(100)')
    jobs.WORKER = there + '.py'
    from textual.drivers import _writer_thread as writer
    writer.MAX_QUEUED_WRITES, WriterThread = 1, writer.WriterThread         # A slow computer would need minutes to draw 30 pictures.
    put = WriterThread.write
    def putting(self, text):
        if self._queue.full():          # Now the whole app waits.
            open(there, 'w').close()
        put(self, text)
    WriterThread.write = putting
else:
    jobs.Jobs.check = lambda self, java=None: None
first = splash.show
def show(*given):
    if left[0] is None:
        open(there, 'w').close()
    first(*given)
    open(there, 'w').close()
    time.sleep(100)
if step == 'picture':
    splash.show = show
sys.exit(cloudsim.main([]))
'''

# The real app. It writes down every key that it gets, and each time that it has chosen its colours. A computer in a test can be very slow, so the times
# between the parts of an answer do not count here.
KEYS = '''
import sys
sys.path.insert(0, sys.argv[1])
import cloudsim, lattora_ask, lattora_splash, lattora_workbench as workbench
from lattora_jobs import Jobs
from textual import events
lattora_ask.LIMIT, lattora_splash.PAUSE = float(sys.argv[3]), 2
Jobs.check = lambda self, java=None: None
told, first, usual, again = open(sys.argv[2], 'a', buffering=1), workbench.Home.opened, workbench.Workbench.on_event, workbench.Workbench.heard
workbench.Home.opened = lambda self: (first(self), print('ready', self.app.theme, file=told))
def heard(self, late=True):
    again(self, late)
    if late:
        print('now', self.theme, file=told)
workbench.Workbench.heard = heard
known = []
async def on_event(self, event):
    if isinstance(event, events.Key) and not any(event is one for one in known):         # It comes back from the screen.
        known.append(event)
        print(event.key, file=told)
    await usual(self, event)
workbench.Workbench.on_event = on_event
sys.exit(cloudsim.main([]))
'''
LIGHT, DARK = 'cloudsim-paper', 'cloudsim'


class KeyTests(unittest.TestCase):
    ANSWER = b'\x1b[3;1R', b'\x1b[3;2R', b'\x1b]11;rgb:ffff/ffff/ffff\x1b\\', b'\x1b[?62;22c'

    def told(self, *said, expected, size=(30, 100), env=(), ahead=b'', limit=30):
        """What the app hears. `said` comes after the question: bytes, or a sign that the terminal must get or the app must write down before the rest.
        At the end comes one more key, so that everything before it has arrived."""
        with TemporaryDirectory() as home:
            process, master = pty.fork()
            if not process:
                fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack('HHHH', *size, 0, 0))
                os.execve(sys.executable, [sys.executable, '-B', '-c', KEYS, str(Path(__file__).parent), home + '/told', str(limit)],
                          {'PATH': os.environ['PATH'], 'HOME': home, 'TERM': 'xterm-256color', 'LANG': 'C.UTF-8', **dict(env)})
            os.write(master, ahead)
            got, told, end = b'', Path(home, 'told'), time.monotonic() + 100

            def until(there):
                nonlocal got
                while not there():
                    self.assertLess(time.monotonic(), end, (heard(), got[-300:]))
                    if select.select([master], [], [], .01)[0]:
                        got += os.read(master, 65536)

            def heard():
                return told.read_text().split('\n')[:-1] if told.exists() else []
            try:
                until(lambda: b'\x1b[c' in got)
                for part in said:
                    if isinstance(part, bytes):
                        os.write(master, part)
                    else:
                        until(lambda: part.encode() in got if part[0] == '\x1b' else any(line.startswith(part) for line in heard()))
                until(lambda: any(line.startswith('ready') for line in heard()) and len(heard()) >= len(expected))
                os.write(master, b'z')
                until(lambda: 'z' in heard())
                lines = ['ready' if 'ready' in expected and line.startswith('ready') else line for line in heard()[:-1]]
                self.assertCountEqual(lines, expected)
                pressed = [[line for line in some if line in ('n', 'down', 'escape')] for some in (lines, expected)]
                self.assertEqual(*pressed)          # A key and new colours can overtake each other, but no key another one.
                return got
            finally:
                os.kill(process, signal.SIGKILL)
                os.close(master)
                os.waitpid(process, 0)

    def test_an_answer_in_time_decides_the_first_picture(self):
        whole = b''.join(self.ANSWER)
        for name, said, after in (('at once', [whole], []), ('after a key', [b'n', whole], ['n']), ('in pieces', [b'n', self.ANSWER[0], b'\x1b[B', *(whole[at:at + 1] for at in range(6, len(whole)))], ['n', 'down'])):
            with self.subTest(name):
                got = self.told(*said, expected=[f'ready {LIGHT}', *after])
                self.assertNotIn(b'48;5;233', got)          # Never dark.

    def test_without_an_answer_the_first_picture_does_not_wait(self):
        """And whatever comes later is no key."""
        whole, picture = b''.join(self.ANSWER), '\x1b[?1049h'
        for name, said, after in (('never', [b'n'], ['n']), ('late', [b'n', picture, whole], ['n', f'now {LIGHT}']), ('while the app is loaded', [picture, whole], [f'now {LIGHT}']),
                                  ('when it is there', ['ready', whole], [f'now {LIGHT}']), ('in pieces, with keys', ['ready', b'n', 'n', *(whole[at:at + 1] for at in range(len(whole))), 'now', b'\x1b', 'escape'], ['n', f'now {LIGHT}', 'escape']),
                                  ('the colour last', [self.ANSWER[3], picture, 'ready', b'n', self.ANSWER[2]], ['n', f'now {LIGHT}'])):
            with self.subTest(name):
                got = self.told(*said, expected=['ready' if picture in said else f'ready {DARK}', *after], limit=.05)
                self.assertNotRegex(got.partition(b'\x1b[?1049h')[2], rb'\^\[|rgb:')           # The terminal does not show the answer while the app is loaded.

    def test_no_byte_ends_the_app(self):
        """Half a character, the answer, and only then the other half. Then bytes that are no text, and codes that Textual does not understand."""
        whole = b''.join(self.ANSWER)
        self.told('ready', b'\xc3', whole, 'now', b'\xa9', 'é', b'\xa9', 'replacement_character', b'\x1b[:R', b'\x1b[1114112u', b'\x1b[99999999999999999999u', b'n', 'n', limit=.05,
                  expected=['ready', f'now {LIGHT}', 'é', 'replacement_character', 'n'])

    def test_the_app_remembers_what_it_has_heard(self):
        """For `lattora run` and `lattora update`, which do not ask. Other settings stay. Nothing is written without a colour, or if others have the same name."""
        ghostty, whole = {'TERM': 'xterm-ghostty', 'TERM_PROGRAM': 'ghostty'}, b''.join(self.ANSWER)
        entry = {'terminal': {'name': 'ghostty xterm-ghostty', 'said': 'light 1'}}
        for env, said, limit, before, after in ((ghostty, [whole], 30, {'heap_mib': 2048}, {'heap_mib': 2048, **entry}), (ghostty, ['ready', whole], .05, None, entry), (ghostty, [self.ANSWER[3]], 30, None, None),
                                                ({}, [whole], 30, None, None), ({'WT_SESSION': '1b', 'WSL_DISTRO_NAME': 'Ubuntu'}, [whole], 30, None, None)):
            with self.subTest(env=env, before=before), TemporaryDirectory() as folder:
                home = {'HOME': folder, 'XDG_CONFIG_HOME': folder + '/config'}
                config = lattora_context.ExecutionContext(bundled=True, env=home).config        # macOS has another folder for it.
                if before:
                    config.parent.mkdir(parents=True)
                    config.write_text(json.dumps(before))
                self.told(*said, limit=limit, env={'LATTORA_BUNDLED': '1', **home, **env},
                          expected=[f'ready {DARK}', f'now {LIGHT}'] if limit < 1 else [f'ready {LIGHT if whole in said else DARK}'])
                self.assertEqual(json.loads(config.read_text()) if config.exists() else None, after)

    def test_keys_from_before_the_question_do_not_stop_it(self):
        self.told(b''.join(self.ANSWER), ahead=b'n', expected=[f'ready {LIGHT}', 'n'])

    def test_a_small_window_knows_its_ground_too(self):
        for size in ((20, 48), (13, 100)):
            with self.subTest(size):
                self.told(b''.join(self.ANSWER), size=size, expected=[f'ready {LIGHT}'])


def read_all(master, got=None):
    """A thread that takes everything from a terminal until its other side is closed."""
    def read():
        with suppress(OSError):
            while data := os.read(master, 65536):
                if got is not None:
                    got.extend(data)
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    return reader


class SignalTests(unittest.TestCase):
    def left(self, step, number):
        """(the exit code as a shell gives it, what the terminal got, was its mode put back) of an app that gets this signal at this step."""
        with TemporaryDirectory() as home:
            master, slave = pty.openpty()
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 100, 0, 0))
            before, got = termios.tcgetattr(slave), bytearray()
            reader = read_all(master, got)
            process = subprocess.Popen([sys.executable, '-B', '-c', START, str(Path(__file__).parent), step], stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                                       env={**os.environ, 'HOME': home, 'TERM': 'xterm-256color', 'COLORTERM': 'truecolor', 'LANG': 'C.UTF-8', 'LC_ALL': '', 'LATTORA_TERMINAL': 'unknown 1'})
            try:
                end = time.monotonic() + 30
                while b'READY' not in got:
                    self.assertLess(time.monotonic(), end, bytes(got[-300:]))
                    time.sleep(.01)
                process.send_signal(number)
                code = process.wait(30)
                same = termios.tcgetattr(slave)[:4] == before[:4]
            finally:
                process.kill()
                process.wait(20)
                os.close(slave)
                reader.join(5)
                os.close(master)
        return 128 - code if code < 0 else code, bytes(got), same

    def test_the_terminal_is_as_it_was(self):
        for step in ('libraries', 'app', 'works'):
            for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                with self.subTest(step=step, number=number):
                    code, got, same = self.left(step, number)
                    self.assertEqual(code, 128 + number)
                    self.assertTrue(same)
                    self.assertGreater(got.rfind(b'\x1b[?1049l'), got.rfind(b'\x1b[?1049h'))
                    self.assertGreater(got.rfind(b'\x1b[?25h'), got.rfind(b'\x1b[?25l'))
                    self.assertNotIn(b'Traceback', got)

    def still(self, number, takes, step):
        """The exit code as a shell gives it of an app that gets this signal when its terminal stands still. That can take more text before: `takes` bytes, or
        None for what this system does. At the step `picture` there is no app yet, however much the terminal takes. At `job` the terminal stands still when
        the app has a job, and then somebody presses keys until the app itself waits, too."""
        with TemporaryDirectory() as home:
            master, slave = pty.openpty()
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 100, 0, 0))
            before = termios.tcgetattr(slave)
            if takes is None and step != 'job':
                termios.tcflow(slave, termios.TCOOFF)
            reader = read_all(master)           # How much a pseudo terminal holds depends on the system.
            process = subprocess.Popen([sys.executable, '-B', '-c', STILL, str(Path(__file__).parent), str(takes), step, home + '/there'], stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                                       env={**os.environ, 'HOME': home, 'TERM': 'xterm-256color', 'LANG': 'C.UTF-8', 'LC_ALL': ''})
            try:
                end = time.monotonic() + 60
                while not Path(home, 'there').exists():
                    self.assertLess(time.monotonic(), end)
                    if step == 'job' and Path(home, 'there.job').exists():
                        os.write(master, b't')
                    time.sleep(.03)
                time.sleep(.5)
                process.send_signal(number)
                code = process.wait(30)
                if step == 'job':
                    job = int(Path(home, 'there.job').read_text())
                    while process_alive(job):
                        self.assertLess(time.monotonic(), end + 30)
                        time.sleep(.01)
                self.assertEqual(termios.tcgetattr(slave)[:4], before[:4])
                return 128 - code if code < 0 else code
            finally:
                process.kill()
                process.wait(20)
                termios.tcflow(slave, termios.TCOON)
                os.close(slave)
                reader.join(5)
                os.close(master)

    def test_a_terminal_that_stands_still_does_not_keep_the_program(self):
        """After Ctrl+S nothing can be drawn. While the app is loaded a signal must end the program also then."""
        for takes in (None, 0, 300, 500, 2048):
            for number in (signal.SIGTERM, signal.SIGHUP):
                with self.subTest(takes=takes, number=number):
                    self.assertEqual(self.still(number, takes, 'picture'), 128 + number)

    def test_a_terminal_that_stands_still_does_not_keep_an_app_that_hangs_up(self):
        for takes in (500, 1024, 2048):
            with self.subTest(takes=takes):
                self.assertEqual(self.still(signal.SIGHUP, takes, 'app'), 128 + signal.SIGHUP)

    def test_an_app_that_hangs_up_leaves_no_job_behind(self):
        self.assertEqual(self.still(signal.SIGHUP, None, 'job'), 128 + signal.SIGHUP)

    def closed(self, step, how):
        """(the exit code, the seconds of work, what it said elsewhere) of an app whose window is closed at this step while SIGHUP is ignored."""
        with TemporaryDirectory() as home:
            pairs = [pty.openpty() for _ in range(2 if how == 'output' else 1)]
            for _, slave in pairs:
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 100, 0, 0))
            keys, window = pairs[0], pairs[-1]
            process = subprocess.Popen([sys.executable, '-B', '-c', START, str(Path(__file__).parent), step, how, home], stdin=keys[1], stdout=window[1], stderr=window[1], start_new_session=True,
                                       env={**os.environ, 'HOME': home, 'TERM': 'xterm-256color', 'LANG': 'C.UTF-8', 'LC_ALL': '', 'LATTORA_TERMINAL': 'unknown 1'}, preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
            self.addCleanup(lambda: (process.kill(), process.wait(20)))
            for _, slave in pairs:
                os.close(slave)
            got, end = b'', time.monotonic() + 30
            while b'READY' not in got:
                self.assertLess(time.monotonic(), end, got[-300:])
                if select.select([window[0]], [], [], .1)[0]:
                    got += os.read(window[0], 65536)
            os.close(window[0])
            if how == 'output':         # Nothing is written before somebody presses a key.
                os.set_blocking(keys[0], False)         # On macOS there may be nobody to write to when the app has ended: no reason to wait.
                with suppress(OSError):
                    for _ in range(20):
                        os.write(keys[0], b'?\x1b')
                        time.sleep(.05)
            used = os.times().children_user
            code = process.wait(20)
            used = os.times().children_user - used
            if how == 'output':
                os.close(keys[0])
            told = Path(home)/'told'
            return code, used, told.read_text() if told.exists() else ''

    def test_an_app_without_a_window_ends_although_sighup_is_ignored(self):
        """Else it would try to read for ever, with all of a core. A closed terminal gives an error (Linux) or the end of a file (macOS)."""
        for step, how in (('works', 'usual'), ('works', 'eof'), ('works', 'error'), ('works', 'output'), ('app', 'usual')):
            with self.subTest(step=step, how=how):
                code, used, told = self.closed(step, how)
                self.assertEqual((code, told), (128 + signal.SIGHUP, ''))
                self.assertLess(used, 10)


if __name__ == '__main__':
    unittest.main()
