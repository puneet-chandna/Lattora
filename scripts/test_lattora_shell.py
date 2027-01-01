"""What `lattora run` shows to somebody at a terminal, and that nobody else gets it."""
from argparse import Namespace
import io
import json
import os
from pathlib import Path
import pty
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

import cloudsim
import lattora_ask
from lattora_palette import ground
import lattora_shell
import test_dynamic_runner

COLOUR = re.compile(r'\x1b\[[0-9;]*m')


class Terminal(io.StringIO):
    encoding = 'utf-8'

    def isatty(self): return True


class ShellTests(unittest.TestCase):
    def setUp(self):
        fixture = test_dynamic_runner.DynamicRunnerTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.folder = fixture.run_with('complete', '--config', str(fixture.write()))[2]
        self.options = Namespace(profile='dynamic', preset=None, changes=[], heap_mib=1024, dynamic_options=Namespace(resolved={'name': 'my-day'}))

    def shown(self, columns=100, code=0, settings=(), out=None, during=lambda dashboard: None, **env):
        """(what the terminal gets, the exit code) of a run that ends with the record in the folder. `during` is called while it works."""
        out = out or Terminal()

        def execute(options, dashboard, on_complete):
            dashboard.console = (self.folder/'console.log').open('a')
            self.addCleanup(dashboard.console.close)
            dashboard.render('preflight', {'detail': 'x'}, force=True)
            for _ in range(3):
                dashboard.last = 0
                dashboard.poll(None)
            during(dashboard)
            dashboard.last = 0
            dashboard.poll(None)
            dashboard.close()
            on_complete({'output_directory': str(self.folder)})
            return code
        with patch.dict(os.environ, {'TERM': 'xterm-256color', 'COLORTERM': 'truecolor', 'LANG': 'C.UTF-8', 'LC_ALL': '', 'COLORFGBG': '', **env}), \
             patch('shutil.get_terminal_size', return_value=os.terminal_size((columns, 30))), patch.object(sys, 'stdout', out), patch.object(cloudsim, 'execute', execute), patch.object(lattora_ask, 'lattora_context', Mock(load_json=lambda path: dict(settings))):
            os.environ.pop('NO_COLOR', None) if 'NO_COLOR' not in env else None
            ended = lattora_shell.run(self.options)
        return out.getvalue(), ended

    def test_a_result_has_its_picture_its_comparison_and_the_next_commands(self):
        text, code = self.shown()
        self.assertEqual(code, 0)
        last = COLOUR.sub('', text.rpartition('\x1b[?25h')[2])
        for part in ('Drain', 'None', 'Checked by a second program', 'In ', 'only.', '0 h', f'lattora results show {self.folder.name.rpartition("-")[2]}'):
            self.assertIn(part, last)
        self.assertIn('my-day', text)
        self.assertLessEqual(max(map(len, last.splitlines())), 100)

    def test_no_control_character_of_a_path_or_a_name_reaches_the_terminal(self):
        folder = self.folder.parent.parent/'a\x1b[31m\x1b]0;b\x07\u202ec\nd'
        shutil.move(self.folder.parent, folder)
        self.folder = folder/self.folder.name
        for whole in (False, True):             # Moved, which is an error of its own, and then as if it had been made there.
            if whole:
                record = json.loads((self.folder/'runner.json').read_text())
                record['run_directory'] = str(next(self.folder.rglob('run.json')).parent)
                (self.folder/'runner.json').write_text(json.dumps(record))
            self.options.dynamic_options.resolved['name'] = 'my\x1b[2J-day'
            text, code = self.shown()
            last = COLOUR.sub('', text.rpartition('\x1b[?25h')[2])
            self.assertIn('Checked by a second program' if whole else 'This run was moved', last)
            self.assertNotRegex(last, '[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e]')
            self.assertNotIn('\x1b[2J', text)
            self.assertNotIn('\x1b[31m', text)
            self.assertNotIn('\x1b]', text)
            self.assertIn(self.folder.name, ''.join(last.split()))
        with patch.object(lattora_shell.runs, 'read', side_effect=ValueError('x\x1b[31m')):
            self.assertNotRegex(COLOUR.sub('', self.shown()[0].rpartition('\x1b[?25h')[2]), '[\x00-\x09\x0b-\x1f\x7f]')

    def test_the_moving_lines_go_away_and_the_cursor_comes_back(self):
        text, _ = self.shown()
        moving, _, last = text.rpartition('\x1b[?25h')
        self.assertIn('ctrl+c stops it', moving)
        self.assertNotIn('ctrl+c stops it', last)
        self.assertRegex(moving, r'\x1b\[3F\x1b\[J\x1b\[0m$')
        self.assertEqual(moving.count('\x1b[?25l'), moving.count('\x1b[?2026l'))

    def test_a_terminal_that_goes_away_at_any_moment_never_changes_the_exit_code(self):
        class Gone(Terminal):
            """It gives an error from this flush on, as a terminal does when its window is closed."""
            def __init__(self, left):
                super().__init__()
                self.left = left

            def flush(self):
                self.left -= 1
                if self.left < 0:
                    raise OSError(5, 'Input/output error')
        for left in (*range(8), 20, 40):
            for code in (0, 1):
                log = self.folder/'console.log'
                log.write_text('')
                self.assertEqual(self.shown(out=Gone(left), code=code)[1], code, left)
                self.assertLessEqual(log.read_text().count('UI_WARNING'), 1)
                if left < 4:
                    self.assertIn('the picture of the run was given up: [Errno 5]', log.read_text())

    def test_what_cannot_be_drawn_is_told_once_and_the_result_still_comes(self):
        def during(dashboard):
            dashboard.now.look = lambda: [][0]
        text, code = self.shown(during=during)
        self.assertEqual(code, 0)
        self.assertEqual(text.count('The run goes on, but its picture cannot be drawn.'), 1)
        self.assertIn('Checked by a second program', text)
        self.assertEqual((self.folder/'console.log').read_text().count('UI_WARNING'), 1)

    def test_ctrl_c_and_the_time_limit_are_no_errors_of_the_picture(self):
        shell = lattora_shell.Shell(self.options, Terminal())
        for error in (lattora_shell.shared.Interrupted(2), lattora_shell.shared.DeadlineExceeded('x')):
            def end(): raise error
            with self.assertRaises(type(error)):
                shell.safely(end)
            self.assertFalse(shell.broken)

    def moving(self, usual=signal.SIG_DFL):
        """A run that draws for ever, in a group of its own. (process, what the terminal got, a wait for a part of it, the terminal)"""
        master, slave = pty.openpty()
        code = ('import sys, time; sys.path.insert(0, sys.argv[1]); from argparse import Namespace; import lattora_shell\n'
                "shell = lattora_shell.Shell(Namespace(profile='stress', heap_mib=1024), sys.stdout); shell.hold(); shell.draw()\n"
                'while True: shell.poll(); time.sleep(.01)')
        process = subprocess.Popen([sys.executable, '-B', '-c', code, str(Path(lattora_shell.__file__).parent)], stdin=slave, stdout=slave, stderr=slave, env={**os.environ, 'TERM': 'xterm-256color', 'LANG': 'C.UTF-8'},
                                   process_group=0, preexec_fn=lambda: signal.signal(signal.SIGTSTP, usual))       # A group without a parent in its session is never stopped.
        got = bytearray()

        def read():                     # All the time: the terminal of macOS keeps little, and a program that waits for it cannot stop or end.
            try:
                while data := os.read(master, 65536):
                    got.extend(data)
            except OSError:
                pass
        reader = threading.Thread(target=read, daemon=True)
        reader.start()

        def close():
            process.kill()
            process.wait(20)
            os.close(slave)
            reader.join(5)
            os.close(master)
        self.addCleanup(close)

        def until(part, count=1):
            end = time.monotonic() + 20
            while got.count(part) < count:
                self.assertLess(time.monotonic(), end, bytes(got[-400:]))
                time.sleep(.01)
        return process, got, until, slave

    def test_ctrl_z_waits_for_the_end_of_a_picture_and_fg_draws_below_the_shell(self):
        process, got, until, slave = self.moving()
        until(b'\x1b[?2026l', 3)
        process.send_signal(signal.SIGTSTP)
        end = time.monotonic() + 20
        while not (found := os.waitpid(process.pid, os.WUNTRACED | os.WNOHANG))[0]:
            self.assertLess(time.monotonic(), end, 'Ctrl+Z did not stop it')
            time.sleep(.01)
        self.assertTrue(os.WIFSTOPPED(found[1]))
        os.write(slave, b'the shell\r\n')
        until(b'the shell')
        before = got.partition(b'the shell')[0]
        self.assertTrue(before.endswith(b'\x1b[?25h\x1b[?2026l'), before[-60:])      # A whole picture, and the cursor can be seen.
        process.send_signal(signal.SIGCONT)
        shown = got.count(b'\x1b[?2026l')
        until(b'\x1b[?2026l', shown + 2)
        first, second = got.partition(b'the shell')[2].split(b'\x1b[?2026h')[1:3]
        self.assertNotIn(b'F\x1b[J', first)
        self.assertIn(b'\x1b[3F\x1b[J', second)

    def test_ctrl_z_that_is_switched_off_stays_off(self):
        process, got, until, _ = self.moving(signal.SIG_IGN)
        until(b'\x1b[?2026l', 3)
        process.send_signal(signal.SIGTSTP)
        until(b'\x1b[?2026l', got.count(b'\x1b[?2026l') + 5)
        self.assertEqual(os.waitpid(process.pid, os.WUNTRACED | os.WNOHANG)[0], 0)

    def test_the_ground_of_the_terminal_is_never_painted(self):
        for env, painted in (({}, '0;0;0'), ({'COLORFGBG': '0;15'}, '246;243;236'), ({'COLORFGBG': '15;0'}, '13;23;27')):
            text = self.shown(**env)[0]
            self.assertNotIn(f'48;2;{painted}', text)
            self.assertNotIn('48;2;0;0;0', text)

    def test_what_counts_more_for_the_colours(self):
        """LATTORA_THEME, the chosen Paper, what the terminal says itself, and at the end what the app has heard in it. A terminal without its own name has not said that."""
        light, dark, paper, own = '38;2;38;122;111', '38;2;114;209;189', {'theme': 'cloudsim-paper'}, {'TERM_PROGRAM': 'ghostty'}
        heard, other = {'terminal': {'name': 'ghostty xterm-256color', 'said': 'dark 1'}}, {'terminal': {'name': 'xterm-256color', 'said': 'dark 1'}}
        for settings, env, expected in ((paper, {}, light), (paper, {'LATTORA_THEME': 'dark'}, dark), ({**paper, **heard}, {**own, 'COLORFGBG': '15;0'}, light), (heard, {**own, 'COLORFGBG': '0;15'}, light), (heard, own, dark),
                                        ({**paper, **other}, {}, light), (other, {'COLORFGBG': '0;15'}, light), (other, {}, None), (heard, {}, None), ({}, {}, None)):
            with self.subTest(settings, env=env):
                text = self.shown(settings=settings, **{'TERM_PROGRAM': '', **env})[0]
                self.assertEqual([colour for colour in (light, dark) if colour in text], [expected] if expected else [])

    def test_no_colour_and_no_utf_8(self):
        text = self.shown(NO_COLOR='1')[0]
        self.assertFalse(re.search(r'\x1b\[[0-9;]*[34][0-9;]*m', text))
        self.assertIn('░', text)
        self.assertTrue(self.shown(LANG='C')[0].isascii())

    def test_a_failed_run_says_what_helps_and_keeps_its_exit_code(self):
        path = self.folder/'runner.json'
        path.write_text(json.dumps({**json.loads(path.read_text()), 'status': 'failed', 'exit_code': 1, 'error_code': 'INFEASIBLE',
                                    'error': 'replication 0 total ram_mib demand 8192 exceeds total host ram_mib capacity 4096'}))
        for columns in (40, 100):
            text, code = self.shown(columns, 1)
            self.assertEqual(code, 1)
            for part in ('cannot fit', '8.0 GiB', '4.0 GiB', 'What helps', 'lattora explain'):
                self.assertIn(part, COLOUR.sub('', text))

    def test_a_record_that_cannot_be_drawn_never_changes_the_exit_code(self):
        path = self.folder/'runner.json'
        path.write_text(json.dumps({**json.loads(path.read_text()), 'resolved_config': 7}))
        self.assertEqual(self.shown()[1], 0)

    def test_only_a_terminal_gets_it(self):
        arguments = ['--profile', 'dynamic', '--preset', 'day-hosts-off']
        for more, out, term, wanted in (([], Terminal(), 'xterm', True), (['--plain'], Terminal(), 'xterm', False), ([], io.StringIO(), 'xterm', False), ([], Terminal(), 'dumb', False)):
            with patch.object(sys, 'stdout', out), patch.dict(os.environ, {'TERM': term}), patch('lattora_shell.run', return_value=5) as shell, patch.object(cloudsim, 'execute', return_value=6):
                self.assertEqual(cloudsim.main([*arguments, *more]), 5 if wanted else 6)
                self.assertEqual(shell.called, wanted)

    def test_the_ground_comes_from_the_user_or_the_terminal(self):
        self.assertEqual([ground(env) for env in ({}, {'COLORFGBG': '15;0'}, {'COLORFGBG': '0;default;15'}, {'COLORFGBG': '15;0', 'LATTORA_THEME': 'light'})],
                         ['', 'dark', 'light', 'light'])


if __name__ == '__main__':
    unittest.main()
