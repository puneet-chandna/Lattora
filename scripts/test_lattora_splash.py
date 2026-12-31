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

# The real app. It writes down every key that it gets, and that it is there.
KEYS = '''
import sys
sys.path.insert(0, sys.argv[1])
import cloudsim, lattora_workbench as workbench
from lattora_jobs import Jobs
from textual import events
Jobs.check = lambda self, java=None: None
told, first, usual = open(sys.argv[2], 'a', buffering=1), workbench.Home.opened, workbench.Workbench.on_event
workbench.Home.opened = lambda self: (first(self), print('ready', self.app.theme, file=told))
heard = []
async def on_event(self, event):
    if isinstance(event, events.Key) and not any(event is one for one in heard):         # It comes back from the screen.
        heard.append(event)
        print(event.key, file=told)
    await usual(self, event)
workbench.Workbench.on_event = on_event
sys.exit(cloudsim.main([]))
'''


class KeyTests(unittest.TestCase):
    ANSWER = b'\x1b[3;1R', b'\x1b[3;2R', b'\x1b]11;rgb:ffff/ffff/ffff\x1b\\', b'\x1b[?62;22c'

    def told(self, *said, size=(30, 100), env=(), ahead=b''):
        """What the app hears when this comes at these seconds after the question."""
        with TemporaryDirectory() as home:
            process, master = pty.fork()
            if not process:
                time.sleep(.1)
                os.execve(sys.executable, [sys.executable, '-B', '-c', KEYS, str(Path(__file__).parent), home + '/told'],
                          {'PATH': os.environ['PATH'], 'HOME': home, 'TERM': 'xterm-256color', 'LANG': 'C.UTF-8', **dict(env)})
            fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack('HHHH', *size, 0, 0))
            os.write(master, ahead)
            got, asked, said, told, end = b'', None, sorted(said), Path(home, 'told'), time.monotonic() + 40
            try:
                while not (asked and not said and time.monotonic() > last and 'ready' in told.read_text()):
                    self.assertLess(time.monotonic(), end, got[-300:])
                    if select.select([master], [], [], .01)[0]:
                        got += os.read(master, 65536)
                    if not asked and b'\x1b[c' in got:
                        asked = time.monotonic()
                    while asked and said and time.monotonic() - asked >= said[0][0]:
                        os.write(master, said.pop(0)[1])
                        last = time.monotonic() + 1.2
                    if 'ready' not in (told.read_text() if told.exists() else ''):
                        last = time.monotonic() + 1.2
                return told.read_text().split('\n')[:-1]
            finally:
                os.kill(process, signal.SIGKILL)
                os.close(master)
                os.waitpid(process, 0)

    def test_the_keys_of_the_question_reach_the_app_and_its_answer_never(self):
        whole = b''.join(self.ANSWER)
        pieces = lambda at: [(at + .01 * number, whole[number:number + 1]) for number in range(len(whole))]
        for name, theme, said in (
                ('soon', 'light', [(.05, b'n'), (.1, whole)]), ('slow', 'light', [(.2, b'n'), (.8, whole)]), ('in pieces', 'light', [(.1, b'n'), (.2, self.ANSWER[0]), (.3, b'\x1b[B'), *pieces(.4)]),
                ('never', 'dark', [(.2, b'n')]), ('the colour last', 'dark', [(.1, b'n'), (.2, self.ANSWER[3]), (.3, self.ANSWER[2])]), ('too late', 'dark', [(.2, b'n'), (4.5, whole)]), ('too late, in pieces, with a key', 'dark', [(3.8, b'n'), *pieces(4.6), (6, b'\x1b')])):
            with self.subTest(name):
                heard = self.told(*said)
                self.assertEqual([line for line in heard if line.startswith('ready')][:1], [{'light': 'ready cloudsim-paper', 'dark': 'ready cloudsim'}[theme]])
                self.assertEqual([line for line in heard if not line.startswith('ready')], ['n'] + ['down'] * (name == 'in pieces') + ['escape'] * ('with a key' in name))

    def test_the_app_remembers_what_it_has_heard(self):
        """For `lattora run` and `lattora update`, which do not ask. Other settings stay, and without a colour nothing is written."""
        for answer, before, after in ((b''.join(self.ANSWER), {'heap_mib': 2048}, {'heap_mib': 2048, 'terminal': {'name': 'xterm-256color', 'said': 'light 1'}}), (self.ANSWER[3], None, None)):
            with self.subTest(before=before), TemporaryDirectory() as folder:
                config = Path(folder, 'lattora/settings.json')
                if before:
                    config.parent.mkdir()
                    config.write_text(json.dumps(before))
                self.told((0, answer), env={'LATTORA_BUNDLED': '1', 'XDG_CONFIG_HOME': folder})
                self.assertEqual(json.loads(config.read_text()) if config.exists() else None, after)

    def test_keys_from_before_the_question_do_not_stop_it(self):
        self.assertEqual(self.told((.1, b''.join(self.ANSWER)), ahead=b'n'), ['ready cloudsim-paper', 'n'])

    def test_a_small_window_knows_its_ground_too(self):
        for size in ((20, 48), (13, 100)):
            with self.subTest(size):
                self.assertEqual(self.told((0, b''.join(self.ANSWER)), size=size), ['ready cloudsim-paper'])


class SignalTests(unittest.TestCase):
    def left(self, step, number):
        """(the exit code as a shell gives it, what the terminal got, was its mode put back) of an app that gets this signal at this step."""
        with TemporaryDirectory() as home:
            master, slave = pty.openpty()
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 100, 0, 0))
            before, got = termios.tcgetattr(slave), bytearray()
            process = subprocess.Popen([sys.executable, '-B', '-c', START, str(Path(__file__).parent), step], stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                                       env={**os.environ, 'HOME': home, 'TERM': 'xterm-256color', 'COLORTERM': 'truecolor', 'LANG': 'C.UTF-8', 'LC_ALL': '', 'LATTORA_TERMINAL': 'unknown 1'})

            def read():
                try:
                    while data := os.read(master, 65536):
                        got.extend(data)
                except OSError:
                    pass
            reader = threading.Thread(target=read, daemon=True)
            reader.start()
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
            for number in (signal.SIGTERM, signal.SIGINT):
                with self.subTest(step=step, number=number):
                    code, got, same = self.left(step, number)
                    self.assertEqual(code, 128 + number)
                    self.assertTrue(same)
                    self.assertGreater(got.rfind(b'\x1b[?1049l'), got.rfind(b'\x1b[?1049h'))
                    self.assertGreater(got.rfind(b'\x1b[?25h'), got.rfind(b'\x1b[?25l'))
                    self.assertNotIn(b'Traceback', got)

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
