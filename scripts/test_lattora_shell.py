"""What `lattora run` shows to somebody at a terminal, and that nobody else gets it."""
from argparse import Namespace
import io
import json
import os
import re
import sys
import unittest
from unittest.mock import patch

import cloudsim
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

    def shown(self, columns=100, code=0, **env):
        """(what the terminal gets, the exit code) of a run that ends with the record in the folder."""
        out = Terminal()

        def execute(options, dashboard, on_complete):
            dashboard.console = (self.folder/'console.log').open('a')
            self.addCleanup(dashboard.console.close)
            dashboard.render('preflight', {'detail': 'x'}, force=True)
            dashboard.last = 0
            dashboard.poll(None)
            on_complete({'output_directory': str(self.folder)})
            return code
        with patch.dict(os.environ, {'TERM': 'xterm-256color', 'COLORTERM': 'truecolor', 'LANG': 'C.UTF-8', 'LC_ALL': '', 'COLORFGBG': '', **env}), \
             patch('shutil.get_terminal_size', return_value=os.terminal_size((columns, 30))), patch.object(sys, 'stdout', out), patch.object(cloudsim, 'execute', execute):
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

    def test_the_moving_lines_go_away_and_the_cursor_comes_back(self):
        text, _ = self.shown()
        moving, _, last = text.rpartition('\x1b[?25h')
        self.assertIn('ctrl+c stops it', moving)
        self.assertNotIn('ctrl+c stops it', last)
        self.assertRegex(moving, r'\x1b\[3F\x1b\[J\x1b\[0m$')

    def test_the_ground_of_the_terminal_is_never_painted(self):
        for env, painted in (({}, '0;0;0'), ({'COLORFGBG': '0;15'}, '246;243;236'), ({'COLORFGBG': '15;0'}, '13;23;27')):
            text = self.shown(**env)[0]
            self.assertNotIn(f'48;2;{painted}', text)
            self.assertNotIn('48;2;0;0;0', text)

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
        self.assertEqual([ground(env) for env in ({}, {'COLORFGBG': '15;0'}, {'COLORFGBG': '0;default;15'}, {'COLORFGBG': 'default;default'}, {'COLORFGBG': '15;0', 'LATTORA_THEME': 'light'})],
                         ['', 'dark', 'light', '', 'light'])


if __name__ == '__main__':
    unittest.main()
