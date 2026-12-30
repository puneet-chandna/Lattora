"""A signal at any moment of the start leaves the terminal as it was, with the exit code that a shell expects."""
import fcntl
import os
from pathlib import Path
import pty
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
sys.exit(cloudsim.main([]))
'''


class SignalTests(unittest.TestCase):
    def left(self, step, number):
        """(the exit code as a shell gives it, what the terminal got, was its mode put back) of an app that gets this signal at this step."""
        with TemporaryDirectory() as home:
            master, slave = pty.openpty()
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 100, 0, 0))
            before, got = termios.tcgetattr(slave), bytearray()
            process = subprocess.Popen([sys.executable, '-B', '-c', START, str(Path(__file__).parent), step], stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                                       env={**os.environ, 'HOME': home, 'TERM': 'xterm-256color', 'COLORTERM': 'truecolor', 'LANG': 'C.UTF-8', 'LC_ALL': ''})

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


if __name__ == '__main__':
    unittest.main()
