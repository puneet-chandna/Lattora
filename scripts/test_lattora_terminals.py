"""What Lattora finds out about a terminal, in Python and in the installer: both must decide the same."""
from argparse import Namespace
import fcntl
import io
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
import time
import unittest
from unittest.mock import patch

from lattora_palette import abilities, depth_of, few_signs, ground, halves
import lattora_ask
from lattora_shell import Shell
from lattora_workbench import Workbench

ROOT = Path(__file__).resolve().parents[1]
BASH = os.environ.get('LATTORA_TEST_BASH', 'bash')
TEXT = (ROOT/'packaging/install.sh.in').read_text()
PART = TEXT[TEXT.index('# What the terminal can do.'):TEXT.index('can_paint() {')]          # The functions that decide, without the work.
LINUX, NEW_MAC, OLD_MAC = ('Linux', '7.0.0'), ('Darwin', '25.1.0'), ('Darwin', '24.6.0')
X = {'TERM': 'xterm-256color'}
WSL = {**X, 'WSL_DISTRO_NAME': 'Ubuntu'}
MAC = {**X, 'TERM_PROGRAM': 'Apple_Terminal'}
TERMINALS = [       # (Name, variables, kernel, what it said, bits of a colour, ground, only halves of a cell.)
    ('Warp', {**X, 'COLORTERM': 'truecolor', 'TERM_PROGRAM': 'WarpTerminal'}, LINUX, 'dark 1', 24, 'dark', False),
    ('Ghostty, cmux', {'TERM': 'xterm-ghostty', 'COLORTERM': 'truecolor', 'TERM_PROGRAM': 'ghostty'}, NEW_MAC, 'light 1', 24, 'light', False),
    ('Ghostty over ssh', {'TERM': 'xterm-ghostty'}, LINUX, 'dark 1', 24, 'dark', False),
    ('kitty over ssh', {'TERM': 'xterm-kitty'}, LINUX, '', 24, '', False),
    ('Alacritty over ssh', {'TERM': 'alacritty'}, LINUX, '', 24, '', False),
    ('foot over ssh', {'TERM': 'foot-extra'}, LINUX, '', 24, '', False),
    ('WezTerm over ssh', {'TERM': 'wezterm'}, LINUX, '', 24, '', False),
    ('a name with -direct', {'TERM': 'xterm-direct'}, LINUX, '', 24, '', False),
    ('iTerm2', {**X, 'COLORTERM': 'truecolor', 'TERM_PROGRAM': 'iTerm.app', 'LC_TERMINAL': 'iTerm2', 'COLORFGBG': '0;15'}, OLD_MAC, '', 24, 'light', False),
    ('iTerm2 over ssh', {**X, 'LC_TERMINAL': 'iTerm2'}, LINUX, 'light 1', 24, 'light', False),
    ('macOS Terminal', MAC, OLD_MAC, 'light 1', 8, 'light', False),
    ('macOS Terminal with a wrong hint', {**MAC, 'COLORTERM': 'truecolor'}, OLD_MAC, 'light 1', 8, 'light', False),
    ('macOS 26 Terminal', MAC, NEW_MAC, 'light 1', 24, 'light', False),
    ('kitty, started in macOS Terminal', {'TERM': 'xterm-kitty', 'COLORTERM': 'truecolor', 'TERM_PROGRAM': 'Apple_Terminal'}, OLD_MAC, 'dark 1', 24, 'dark', False),
    ('macOS Terminal over ssh', X, LINUX, 'light 1', 8, 'light', False),
    ('Windows Terminal', {**WSL, 'WT_SESSION': '1b'}, LINUX, 'dark 1', 24, 'dark', False),
    ('an old Windows Terminal', {**WSL, 'WT_SESSION': '1b'}, LINUX, 'unknown 1', 24, '', False),
    ('Ubuntu from the start menu', WSL, LINUX, 'dark 1', 24, 'dark', False),
    ('the old console of Windows', WSL, LINUX, 'unknown 1', 24, '', True),
    ('VS Code in WSL', {**WSL, 'TERM_PROGRAM': 'vscode', 'COLORTERM': 'truecolor'}, LINUX, 'unknown 1', 24, '', False),
    ('tmux', {'TERM': 'tmux-256color', 'COLORTERM': 'truecolor', 'TERM_PROGRAM': 'tmux', 'TMUX': '/tmp/x'}, LINUX, 'dark 1', 24, 'dark', False),
    ('an older tmux in WSL', {'TERM': 'tmux-256color', 'TMUX': '/tmp/x', 'WT_SESSION': '1b', 'WSL_DISTRO_NAME': 'Ubuntu'}, LINUX, '', 8, '', False),
    ('tmux without colours in its name', {'TERM': 'tmux', 'TMUX': '/tmp/x'}, LINUX, '', 8, '', False),
    ('GNU screen in a good terminal', {'TERM': 'screen.xterm-256color', 'STY': '12.pts', 'COLORTERM': 'truecolor'}, LINUX, '', 8, '', False),
    ('GNU screen', {'TERM': 'screen', 'STY': '12.pts'}, LINUX, '', 8, '', False),
    ('xterm', {'TERM': 'xterm'}, LINUX, 'light 1', 8, 'light', False),
    ('PuTTY, a container', {'TERM': 'xterm'}, LINUX, 'unknown 1', 8, '', False),
    ('an old terminal', {'TERM': 'vt220'}, LINUX, '', 4, '', False),
    ('rxvt', {'TERM': 'rxvt-unicode-256color', 'COLORFGBG': '0;default;15'}, LINUX, '', 8, 'light', False),
    ('the answer counts more than an inherited hint', {**X, 'COLORFGBG': '15;0'}, LINUX, 'light 1', 8, 'light', False),
    ('the word of the user counts most', {**X, 'COLORFGBG': '15;0', 'LATTORA_THEME': 'light'}, LINUX, 'dark 1', 8, 'light', False)]


class DecisionTests(unittest.TestCase):
    def test_python_and_the_installer_find_the_same(self):
        for name, env, system, said, depth, light, few in TERMINALS:
            with self.subTest(name):
                known = {**env, 'LATTORA_TERMINAL': said}
                self.assertEqual((depth_of(env, system), ground(known), few_signs(known)), (depth, light, few))
                script = f'uname() {{ if [[ $1 == -s ]]; then echo {system[0]}; else echo {system[1]}; fi; }}\n{PART}\nask() {{ seen="{said}"; }}\nappearance; echo "$depth $light $few"'
                done = subprocess.run([BASH, '-euc', script], env={'PATH': os.environ['PATH'], **env}, capture_output=True, text=True)
                self.assertEqual(done.stdout.split(), [str(depth), str(int(light == 'light')), str(int(few))], done.stderr)

    def test_the_app_and_a_run_write_all_these_colours(self):
        """The library below them has its own idea of a terminal."""
        for name, env, _, said, depth, _, _ in TERMINALS:
            if env.get('TERM_PROGRAM') != 'Apple_Terminal':         # There it depends on this computer.
                with self.subTest(name), TemporaryDirectory() as home, patch.dict(os.environ, {'HOME': home, 'LANG': 'C.UTF-8', 'LATTORA_TERMINAL': said, **env}, clear=True):
                    names = {24: 'truecolor', 8: '256', 4: 'standard'}
                    self.assertEqual(Workbench().console.color_system, names[depth])
                    self.assertEqual(Shell(Namespace(profile='stress', heap_mib=1024), io.StringIO()).screen.color_system, names[depth])

    def test_no_colour_and_wide_blocks(self):
        class Stream:
            encoding = 'utf-8'
        self.assertEqual(abilities(Stream, {**X, 'NO_COLOR': '1', 'LANG': 'en_US.UTF-8'}), (0, True))
        self.assertEqual(abilities(Stream, {**X, 'LANG': 'ja_JP.UTF-8', 'LATTORA_TERMINAL': 'dark 2'}), (8, False))

    def test_the_old_console_gets_only_signs_that_its_font_has(self):
        """Code page 437 has all halves and shades. The rest here is in every font for the console, too."""
        for path in (ROOT/'scripts').glob('lattora_*.py'):
            for sign in set(halves(path.read_text())) - set('…•–—‹›×√→←↑↓·°'):
                if not sign.isascii():
                    sign.encode('cp437')
        self.assertEqual(halves('▙ Lattora ▁▆ ✓ ━╾─ ⠋'), '█ Lattora ▄█ √ ══─ •')


ANSWERS = {'light': b'\x1b]11;rgb:fcfc/fcfc/fcfc\x1b\\', 'dark': b'\x1b]11;rgb:0c0c/0c0c/0c0c\x07', 'glass': b'\x1b]11;rgba:0000/1111/0000/cccc\x1b\\', 'short': b'\x1b]11;rgb:ff/ff/ff\x07', 'none': b''}


class QuestionTests(unittest.TestCase):
    """A real pseudo terminal whose other side answers as a terminal does, or not."""
    def ask(self, how, colour='light', wide=1, wait=0, works=0, end=b'\x1b[?62;22c', typed=b'', env=()):
        """(What was found, what the program wrote, seconds, what somebody finds in the terminal after it.)"""
        if how == 'python':
            command = [sys.executable, '-B', '-c', 'import os, sys, lattora_ask\nlattora_ask.look(sys.stdout)\nimport time\ntime.sleep(' + str(works) + ')\nprint("found", os.environ.get("LATTORA_TERMINAL"))']
        else:
            command = [BASH, '-euc', PART + '\nask || true; sleep ' + str(works) + '; tidy; echo "found ${seen:-None}"']
        code = 'import os, subprocess, sys, termios, time\nbefore = termios.tcgetattr(0)\ntime.sleep(.05)\nsubprocess.run(sys.argv[1:])\n' \
               'print("same" if termios.tcgetattr(0) == before else "changed", flush=True)\nq = termios.tcgetattr(0); q[3] &= ~(termios.ICANON | termios.ECHO); q[6][termios.VMIN] = q[6][termios.VTIME] = 0\n' \
               'termios.tcsetattr(0, termios.TCSANOW, q); time.sleep(.1); print("left", os.read(0, 999), flush=True)'
        process, master = pty.fork()
        if not process:
            os.environ.pop('LATTORA_TERMINAL', None)
            for name in ('STY', 'TMUX', 'LATTORA_THEME', 'SSH_CONNECTION', 'SSH_TTY'):
                os.environ.pop(name, None)
            os.environ.update({'TERM': 'xterm-256color', 'PYTHONPATH': str(ROOT/'scripts'), 'LC_ALL': 'C.UTF-8', **dict(env)})
            os.execvp(sys.executable, [sys.executable, '-B', '-c', code, *command])
        try:
            fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack('HHHH', 24, 80, 0, 0))
            got, answered, began, took = b'', False, time.monotonic(), None
            if typed:
                os.write(master, typed)
            while time.monotonic() - began < 20:
                if not select.select([master], [], [], .2)[0]:
                    continue
                try:
                    part = os.read(master, 4096)
                except OSError:
                    break
                if not part:
                    break
                got += part
                if not answered and b'\x1b[c' in got:
                    answered, began_ = True, time.monotonic()
                    time.sleep(wait)
                    if end or ANSWERS[colour]:
                        os.write(master, b'\x1b[3;1R' + b'\x1b[3;%dR' % (1 + wide) + ANSWERS[colour] + end)
                if answered and took is None and b'found' in got:
                    took = time.monotonic() - began_
        finally:
            os.close(master)
            try:
                os.kill(process, signal.SIGKILL)
            except OSError:
                pass
            os.waitpid(process, 0)
        text = got.decode(errors='replace')
        lines = [line for line in text.replace('\r', '').split('\n') if line]
        self.assertIn('same', lines, text)
        return next(line for line in lines if 'found' in line).rpartition('found ')[2], text, took, next(line for line in lines if line.startswith('left'))

    def test_it_understands_every_way_to_say_a_colour(self):
        for how in ('python', 'bash'):
            for colour, wide, expected in (('light', 1, 'light 1'), ('dark', 1, 'dark 1'), ('glass', 1, 'dark 1'), ('short', 1, 'light 1'), ('none', 1, 'unknown 1'), ('dark', 2, 'dark 2')):
                with self.subTest(how=how, colour=colour, wide=wide):
                    found, _, took, left = self.ask(how, colour, wide)
                    self.assertEqual((found, left), (expected, "left b''"))
                    self.assertLess(took, .8)

    def test_a_silent_terminal_costs_only_a_few_seconds(self):
        for how in ('python', 'bash'):
            with self.subTest(how):
                found, _, took, left = self.ask(how, 'none', end=b'')
                self.assertEqual((found, left), ('unknown 1', "left b''"))
                self.assertLess(took, 7)

    def test_a_slow_answer_counts_and_one_that_comes_too_late_is_not_left_in_the_shell(self):
        for how in ('python', 'bash'):
            for wait, works, expected in ((1.2, 0, 'light 1'), (4.6, 1.5, 'unknown 1')):
                with self.subTest(how=how, wait=wait):
                    found, _, _, left = self.ask(how, 'light', wait=wait, works=works)
                    self.assertEqual((found, left), (expected, "left b''"))

    def in_a_shell(self, shell, how, key, wait):
        """What a shell shows after somebody pressed `key` during the question. The terminal answers after `wait` seconds, or never."""
        with TemporaryDirectory() as folder:
            program = Path(folder)/'program'
            if how == 'bash':
                program.write_text(PART + '\nask || true; tidy; echo "went on"\n')
            else:
                program.write_text('import sys, time, lattora_ask, lattora_splash as splash\n' + ('with splash.guarded():\n    splash.show("auto")\n    splash.hide()\n' if how == 'app' else 'lattora_ask.look(sys.stdout)\n') + 'print("went", "on")\n')
            process, master = pty.fork()
            if not process:
                os.chdir(folder)
                os.execve(shell[0], [*shell, '-i'], {'PATH': os.environ['PATH'], 'HOME': folder, 'PS1': 'ready> ', 'TERM': 'xterm-256color', 'PYTHONPATH': str(ROOT/'scripts'), 'LC_ALL': 'C.UTF-8'})
            got = b''

            def until(sign, start=0):
                nonlocal got
                end = time.monotonic() + 20
                while sign not in got[start:]:
                    self.assertLess(time.monotonic(), end, got)
                    if select.select([master], [], [], .1)[0]:
                        got += os.read(master, 4096)
                return got.index(sign, start) + len(sign)
            try:
                fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 100, 0, 0))
                until(b'ready> ')
                os.write(master, f'{BASH if how == "bash" else sys.executable + " -B"} program\n'.encode())
                at = until(b'\x1b[c')
                time.sleep(.1)
                os.write(master, key)
                if wait is not None:
                    time.sleep(wait)
                    os.write(master, b'\x1b[3;1R\x1b[3;2R' + ANSWERS['light'] + b'\x1b[?62;22c')
                until(b'ready> ', at)
                time.sleep(.2)
                os.write(master, b'fg\n' if key == b'\x1a' else b'echo "went" "on"\n')
                until(b'ready> ', until(b'went on\r\n', at))
                return got[at:].decode(errors='replace')
            finally:
                for number in (signal.SIGHUP, signal.SIGCONT, signal.SIGKILL):
                    try:
                        os.kill(process, number)
                    except OSError:
                        break
                os.close(master)
                os.waitpid(process, 0)

    def test_ctrl_c_and_ctrl_z_during_the_question_leave_a_clean_shell(self):
        """The answer never gets to the prompt, and the shell is still there: `sh` ends if it finds a terminal that gives nothing."""
        for shell in (['/bin/sh'], [subprocess.check_output(['/bin/sh', '-c', 'command -v "$0"', BASH], text=True).strip(), '--norc', '--noprofile']):
            for how in ('app', 'python', 'bash'):
                for key, wait in ((b'\x03', .7), (b'\x1a', .3)):
                    with self.subTest(shell=shell[0], how=how, key=key):
                        text = self.in_a_shell(shell, how, key, wait)
                        self.assertNotRegex(text, r'rgb:|fcfc|62;22|;1R|not found')
                        self.assertEqual(text.count('went on'), 1, text)
        self.assertEqual(self.in_a_shell(['/bin/sh'], 'app', b'\x03', None).count('went on'), 1)

    def test_who_is_not_asked(self):
        for how in ('python', 'bash'):
            for env in ({'STY': '1.pts'}, {'TERM': 'screen-256color'}, {'TERM': 'vt100'}, {'TERM': 'linux'}, {'LATTORA_THEME': 'dark'}):
                with self.subTest(how=how, env=env):
                    found, text, _, _ = self.ask(how, env=env)
                    self.assertEqual(found, 'None')
                    self.assertNotIn('\x1b', text)

    @unittest.skipIf(subprocess.run([BASH, '-c', 'echo $BASH_VERSINFO'], capture_output=True, text=True).stdout.strip() == '3', 'Bash 3.2 cannot look without reading')
    def test_what_somebody_typed_ahead_is_kept(self):
        for how in ('python', 'bash'):
            with self.subTest(how):
                found, text, _, left = self.ask(how, typed=b'ls')
                self.assertNotIn('\x1b]11', text)
                self.assertEqual(left, "left b'ls'")

    def test_nobody_asks_in_the_background(self):
        """There the shell has the terminal."""
        self.assertIsNone(lattora_ask.look(sys.__stdout__, env := {'TERM': 'xterm', 'STY': '1'}))
        self.assertNotIn(lattora_ask.ASKED, env)
        found, text, _, _ = self.ask('python', env={'PYTHONSTARTUP': ''})
        self.assertIn('\x1b]11', text)
        code = f'set -m; {sys.executable} -B -c "import sys, lattora_ask; lattora_ask.look(sys.stdout); print(42)" & wait; echo'
        process, master = pty.fork()
        if not process:
            os.environ.update({'TERM': 'xterm', 'PYTHONPATH': str(ROOT/'scripts')})
            os.environ.pop('LATTORA_TERMINAL', None)
            os.execvp(BASH, [BASH, '-c', code])
        got = b''
        try:
            while part := os.read(master, 999):
                got += part
        except OSError:
            pass
        os.close(master)
        os.waitpid(process, 0)
        self.assertIn(b'42', got)
        self.assertNotIn(b'\x1b]11', got)


if __name__ == '__main__':
    unittest.main()
