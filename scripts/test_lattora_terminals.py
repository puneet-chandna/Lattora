"""What Lattora finds out about a terminal, in Python and in the installer: both must decide the same."""
from argparse import Namespace
from contextlib import suppress
import fcntl
import io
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
import time
import unittest
from unittest.mock import patch

from lattora_palette import abilities, depth_of, few_signs, ground, halves
import lattora_ask
import lattora_context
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
                # The installer does not ask.
                script = f'uname() {{ if [[ $1 == -s ]]; then echo {system[0]}; else echo {system[1]}; fi; }}\n{PART}\nappearance; echo "$depth $light $few"'
                done = subprocess.run([BASH, '-euc', script], env={'PATH': os.environ['PATH'], **env}, capture_output=True, text=True)
                self.assertEqual(done.stdout.split(), [str(depth), str(int(ground(env) == 'light')), str(int(few_signs(env)))], done.stderr)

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
            for sign in set(halves(path.read_text())) - set('…•–—‹›×√→←↑↓·°®'):
                if not sign.isascii():
                    sign.encode('cp437')
        self.assertEqual(halves('▙ Lattora ▁▆ ✓ ━╾─ ⠋'), '█ Lattora ▄█ √ ══─ •')


LIGHT, DARK, END = b'\x1b]11;rgb:fcfc/fcfc/fcfc\x1b\\', b'\x1b]11;rgb:0c0c/0c0c/0c0c\x07', b'\x1b[?62;22c'
# A computer in a test can be very slow, so here it waits longer for a late answer than usual.
PATIENT = 'import lattora_ask\nlattora_ask.LATE = 10\n'
# While the app stops, after its last look at the keys, there is time for an answer.
STOPPING = 'import os, threading, time\nfirst = threading.Thread.join\ndef join(self, *given):\n    first(self, *given)\n    if self.name == "textual-input":\n        os.write(1, b"STOPPING")\n        time.sleep(1)\nthreading.Thread.join = join\n'
REAL = PATIENT + 'import cloudsim\nfrom lattora_jobs import Jobs\nJobs.check = lambda self, java=None: None\ncloudsim.main([])\nprint("went", "on", flush=True)\n'
PAPER = b'48;2;246;243;236'          # The ground of the light colours.
PLACES = b'\x1b[3;1R\x1b[3;2R'
RUBBISH = r'rgb:|fcfc|62;22|;1R|;2R|not found'
APP = 'import sys, lattora_splash as splash\nwith splash.guarded():\n    splash.show("auto")\n    splash.hide()\nimport os\nprint("went", "on", os.environ.get("LATTORA_TERMINAL"), flush=True)\n'


class QuestionTests(unittest.TestCase):
    """A real shell in a real pseudo terminal, whose other side answers as a terminal does, or not."""
    def shell(self, *said, name='/bin/sh', env=(), program=APP, after=b'\x15echo went" on"\n', key=(), number=None):
        """(What the terminal got from the question on, seconds until the prompt.) `said`: (seconds after the question, or what the
        terminal has got before, bytes). `after` is for the shell, and `key` for an app that is there again: (what the terminal has got before, bytes)."""
        with TemporaryDirectory() as folder:
            Path(folder, 'program').write_text(program)
            process, master = pty.fork()
            if not process:
                os.chdir(folder)
                os.execve(name, [name, *(['--norc', '--noprofile'] if name != '/bin/sh' else []), '-i'],
                          {'PATH': os.environ['PATH'], 'HOME': folder, 'PS1': 'ready> ', 'TERM': 'xterm-256color', 'PYTHONPATH': str(ROOT/'scripts'), 'LC_ALL': 'C.UTF-8', **dict(env)})
            got, said, asked = b'', list(said), None

            def until(sign, start=0):
                """The place after this sign. Without a sign it waits until all of `said` has been said."""
                nonlocal got, asked, number
                end = time.monotonic() + 60
                while sign not in got[start:] if sign else said:
                    self.assertLess(time.monotonic(), end, got)
                    if select.select([master], [], [], .01)[0]:
                        got += os.read(master, 4096)
                    if asked is None and b'\x1b[c' in got:
                        asked = time.monotonic()
                    while asked and said and (said[0][0] in got if isinstance(said[0][0], bytes) else time.monotonic() - asked >= said[0][0]):
                        os.write(master, said.pop(0)[1])
                    if asked and number and time.monotonic() - asked > .1:
                        os.killpg(os.tcgetpgrp(master), number)
                        number = None
                return sign and got.index(sign, start) + len(sign)
            try:
                fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 100, 0, 0))
                until(b'ready> ')
                mode = termios.tcgetattr(master)
                os.write(master, f'{sys.executable} -B program\n'.encode())
                at = until(b'ready> ', until(b'program'))
                took = time.monotonic() - (asked or time.monotonic())
                until(None)
                time.sleep(.1)
                if name == '/bin/sh' and b'Stopped' not in got:
                    self.assertEqual(*(one[3] & (termios.ICANON | termios.ECHO | termios.ISIG | termios.NOFLSH) for one in (termios.tcgetattr(master), mode)))
                os.write(master, after)
                if key:
                    at = until(key[0], until(b'\x1b[?1049h', at))
                    os.write(master, key[1])
                until(b'ready> ', until(b'went on', at))
                return got[got.index(b'program') + 9:].decode(errors='replace'), took
            finally:
                for one in (signal.SIGHUP, signal.SIGCONT, signal.SIGKILL):
                    with suppress(OSError):
                        os.kill(process, one)
                os.close(master)
                os.waitpid(process, 0)

    def test_it_understands_every_way_to_say_a_colour(self):
        for colour, places, expected in ((LIGHT, PLACES, 'light 1'), (DARK, PLACES, 'dark 1'), (b'\x1b]11;rgba:0000/1111/0000/cccc\x1b\\', PLACES, 'dark 1'), (b'\x1b]11;rgb:ff/ff/ff\x07', PLACES, 'light 1'),
                                         (b'', PLACES, 'unknown 1'), (DARK, b'\x1b[3;1R\x1b[3;3R', 'dark 2'), (LIGHT, b'\x1b[3;' + b'9' * 4350 + b'R\x1b[3;2R', 'light 1'), (b'\x1b]11;?;\xff\x07', b'\x1b[;R', 'unknown 1')):
            with self.subTest(expected, colour=colour):
                self.assertEqual(lattora_ask.understood(places + colour + END), expected)
        text, _ = self.shell((0, PLACES + LIGHT + END), program='import lattora_ask\nlattora_ask.LIMIT = 30\n' + APP)
        self.assertIn('went on light 1', text)
        self.assertNotRegex(text, RUBBISH)

    def test_the_question_has_one_end(self):
        """Also if somebody holds a key, or the terminal never says the last part."""
        for said in ((), [(.1 * number, b'c') for number in range(45)], [(0, PLACES + LIGHT)]):
            with self.subTest(said[:1]):
                text, took = self.shell(*said, program='import lattora_ask\nlattora_ask.LIMIT = 2\n' + APP)
                self.assertIn('went on light 1' if said and said[0][0] == 0 and len(said) == 1 else 'went on unknown 1', text)
                self.assertLess(took, 12)

    def test_the_first_picture_waits_only_once(self):
        """The seconds that it wants to wait, because a slow computer can need more."""
        text, _ = self.shell(program="""import select, sys, lattora_ask
waits, real = [], select.select
select.select = lambda *given: (waits.append(given[3]) if given[3] else None, real(*given))[1]
lattora_ask.look(sys.stdout)
print("went", "on", "waited", len(waits), max(waits) <= .3)
""")
        self.assertIn('went on waited 1 True', text)

    def test_no_part_of_an_answer_gets_to_the_shell(self):
        """In any order, and however the program ends."""
        bash = subprocess.check_output(['/bin/sh', '-c', 'command -v "$0"', BASH], text=True).strip()
        for name in ('/bin/sh', bash):
            for how, said, number in (('slow', [(1.2, PLACES + LIGHT + END)], None), ('the colour last', [(0, PLACES + END), (.3, LIGHT)], None), ('Ctrl+C', [(.1, b'\x03'), (.8, PLACES + LIGHT + END)], None),
                                      ('Ctrl+C, the colour last', [(.1, b'\x03'), (.2, PLACES + END), (.5, LIGHT)], None), ('SIGTERM', [(.5, PLACES + LIGHT + END)], signal.SIGTERM), ('SIGHUP', [(.5, PLACES + LIGHT + END)], signal.SIGHUP), ('SIGTERM, the colour last', [(0, PLACES + END), (.8, LIGHT)], signal.SIGTERM)):
                with self.subTest(how, shell=name):
                    self.assertNotRegex(self.shell(*said, name=name, number=number, program=PATIENT + APP)[0], RUBBISH)
            with self.subTest('Ctrl+Z', shell=name):
                # The real app stops itself when it is there, and goes on.
                for said in ((.1, b'\x1a'), (.6, PLACES + LIGHT + END)), *(((b'Everything else', b'\x1a'), (sign, PLACES + LIGHT + END)) for sign in (b'\x1b[?2004l', b'STOPPING', b'\x1b[?1049l')):       # While it stops, and after that.
                    text, _ = self.shell(*said, name=name, program=(STOPPING if b'STOPPING' in said[-1] else '') + REAL, env={'COLORTERM': 'truecolor'}, after=b'fg\n', key=(PAPER, b'q'))
                    self.assertNotRegex(text, RUBBISH)
                    self.assertIn('Stopped', text)

    def test_who_is_not_asked(self):
        for env in ({'STY': '1.pts'}, {'TERM': 'screen-256color'}, {'TERM': 'vt100'}, {'TERM': 'linux'}, {'LATTORA_THEME': 'dark'}):
            with self.subTest(env):
                text, _ = self.shell(env=env)
                self.assertIn('went on None', text)
                self.assertNotIn('\x1b]11', text)

    def test_a_terminal_that_stands_still_is_not_asked(self):
        """Ctrl+C waits during the question, so nothing may hold it up. macOS says that it takes text even then, so there it goes on after a second."""
        text, _ = self.shell(program='import sys, termios, threading, lattora_ask\ntermios.tcflow(1, termios.TCOOFF)\nthreading.Timer(1, termios.tcflow, (1, termios.TCOON)).start()\nlattora_ask.look(sys.stdout)\ntermios.tcflow(1, termios.TCOON)\nprint("went", "on")\n')
        if sys.platform != 'darwin':
            self.assertNotIn('\x1b]11', text)

    def test_nobody_asks_in_the_background(self):
        """There the shell has the terminal."""
        text, _ = self.shell(program=f'import subprocess, sys\nsubprocess.run([sys.executable, "-B", "-c", "import sys, lattora_ask; lattora_ask.look(sys.stdout)"], process_group=0)\nprint("went", "on")\n')
        self.assertNotIn('\x1b]11', text)

    def test_other_commands_use_what_the_app_has_heard_in_this_terminal(self):
        with TemporaryDirectory() as home, patch.dict(os.environ, {'HOME': home, 'LATTORA_BUNDLED': '1', 'TERM': 'xterm-ghostty', 'TERM_PROGRAM': 'ghostty'}, clear=True):
            config = lattora_context.get_context().config
            self.assertTrue(config.is_relative_to(home))
            config.parent.mkdir(parents=True)
            own = {'name': 'ghostty xterm-ghostty', 'said': 'light 1'}
            for settings, env, expected in (({'terminal': own}, {}, 'light'), ({'terminal': {**own, 'said': 'dark 1'}}, {}, 'dark'), ({'terminal': {**own, 'name': 'kitty'}}, {}, ''), ({'terminal': {**own, 'said': 'x'}}, {}, ''),
                                            ({'terminal': 'light 1'}, {}, ''), ({}, {}, ''), ({'theme': 'cloudsim-paper', 'terminal': {**own, 'said': 'x'}}, {}, 'light'),
                                            # What counts more: the word of the user, the chosen Paper, what the terminal says itself, and only then this.
                                            ({'theme': 'cloudsim-paper', 'terminal': {**own, 'said': 'dark 1'}}, {'COLORFGBG': '15;0'}, 'light'), ({'theme': 'cloudsim-paper'}, {'LATTORA_THEME': 'dark'}, 'dark'),
                                            ({'terminal': own}, {'COLORFGBG': '15;0'}, 'dark'), ({'terminal': {**own, 'said': 'dark 1'}}, {'COLORFGBG': '0;15'}, 'light')):
                with self.subTest(settings, env=env):
                    config.write_text(json.dumps(settings))
                    self.assertEqual(ground(lattora_ask.recalled({**os.environ, **env})), expected)
            config.write_text(json.dumps({'terminal': {**own, 'said': 'dark 2'}}))
            self.assertFalse(abilities(sys.__stdout__, {**lattora_ask.recalled(), 'LANG': 'C.UTF-8'})[1])
            config.write_text('[')
            self.assertEqual(ground(lattora_ask.recalled({**os.environ, 'COLORFGBG': '0;15'})), 'light')

    def test_only_a_name_that_belongs_to_one_terminal_is_remembered(self):
        for env, name in (({'TERM': 'xterm-kitty'}, 'xterm-kitty'), ({'TERM': 'alacritty'}, 'alacritty'), ({**X, 'TERM_PROGRAM': 'WarpTerminal'}, 'WarpTerminal xterm-256color'), (X, ''), ({'TERM': 'xterm'}, ''), ({'TERM': 'xterm-direct'}, ''),
                          ({'TERM': 'tmux-256color', 'TERM_PROGRAM': 'tmux'}, ''), ({'TERM': 'screen-256color', 'TMUX': '1'}, ''), ({'TERM': 'xterm-kitty', 'STY': '1'}, ''), ({**WSL, 'WT_SESSION': '1b'}, ''), (WSL, ''), ({}, '')):
            with self.subTest(env):
                self.assertEqual(lattora_ask.named(env), name)
        # Windows Terminal and the old console have the same name. An entry from the one must not bring signs back that the other does not have.
        with TemporaryDirectory() as home, patch.dict(os.environ, {'HOME': home, 'LATTORA_BUNDLED': '1'}, clear=True):
            config = lattora_context.get_context().config
            config.parent.mkdir(parents=True)
            for name in ('xterm-256color', ''):
                config.write_text(json.dumps({'terminal': {'name': name, 'said': 'dark 1'}}))
                self.assertTrue(few_signs(lattora_ask.recalled(WSL)))
                self.assertEqual(ground(lattora_ask.recalled(WSL)), '')


if __name__ == '__main__':
    unittest.main()
