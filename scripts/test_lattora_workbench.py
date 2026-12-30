"""The picture of a placement, what a working run has written, and the screens of the workbench."""
import asyncio
import io
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from textual.widgets import TabbedContent

import cloudsim
from cloudsim_tui import CloudSimApp
from lattora_cases import last_improvements
from lattora_follow import Following, Table
from lattora_json import CODES, Failure
from lattora_names import GROUPS, TITLES, presets_table, results_table, titled
from lattora_pages import Home, New, Reading
from lattora_palette import COLOURS, MARK, fit
import lattora_picture as picture
from lattora_run_page import Run
from lattora_run_text import method, shortage, trouble, trouble_text
import lattora_splash as splash
from lattora_widgets import Lattice, Mark
from lattora_workbench import Workbench
import stress_runner as stress

C = {**COLOURS['cloudsim'], 'faint': '#000000'}


def placement(places):
    return picture.Placement([8, 8, 4], [4, 4, 2, 2], places, power=[100, 50, 0], peak=100)


class PictureTests(unittest.TestCase):
    def test_every_block_is_inside_its_host(self):
        drawn = picture.Picture()
        for size in ((40, 8), (76, 20), (160, 40)):
            drawn.show(placement([0, 0, 1, 1]), *size, 0, False)
            for x, y, width, height, _, host in drawn.boxes.values():
                tower = drawn.towers[host]
                self.assertEqual((x, width), (tower.x, tower.width))
                self.assertTrue(tower.foot - tower.height <= y and y + height <= tower.foot and height > 0)

    def test_a_movement_ends_with_the_same_picture_as_no_movement(self):
        moving, still = picture.Picture(), picture.Picture()
        moving.show(placement([0, 0, 1, 1]), 60, 14, 0)
        moving.show(placement([1, 0, 0, 0]), 60, 14, 5)
        still.show(placement([1, 0, 0, 0]), 60, 14, 5, False)
        self.assertTrue(moving.moving(5.1))
        self.assertFalse(moving.moving(moving.end))
        self.assertNotEqual(*(list(one.draw(C, 5.1).lines()) for one in (moving, still)))
        self.assertEqual(*(list(one.draw(C, 60).lines()) for one in (moving, still)))

    def test_a_host_that_switches_off_is_never_drawn_in_the_colour_of_an_error(self):
        drawn = picture.Picture()
        drawn.show(placement([0, 0, 1, 1]), 60, 14, 0)
        drawn.show(placement([0, 0, 0, 0]), 60, 14, 5)
        self.assertIn(1, drawn.switches)
        red = lambda colour: int(colour[1:3], 16) > 200 and int(colour[3:5], 16) < 160
        for step in range(40):
            for row in drawn.draw(C, 5 + step * (drawn.end - 5) / 40).lines():
                self.assertFalse([part for part in row if red(part[1]) or red(part[2])])

    def test_another_size_of_the_window_replays_nothing(self):
        drawn, one = picture.Picture(), placement([0, 0, 1, 1])
        drawn.show(one, 60, 14, 0)
        for size in ((3, 1), (120, 30)):        # Too small for hosts in between, so no block was visible.
            drawn.show(one, *size, 10)
            self.assertFalse(drawn.moving(10))

    def test_every_row_is_as_wide_as_the_canvas(self):
        drawn = picture.Picture()
        for hosts, size in ((3, (20, 5)), (100, (76, 12)), (4000, (76, 20))):
            drawn.show(picture.Placement([2] * hosts, [1] * hosts, list(range(hosts))), *size, 0, False)
            rows = list(drawn.draw(C, 1).lines())
            self.assertEqual(len(rows), size[1])
            self.assertEqual({sum(len(part[0]) for part in row) for row in rows}, {size[0]})

    def test_an_old_terminal_gets_grey_and_not_red_for_a_dark_brown(self):
        red, green, blue = (int(fit('#2a1f1b')[at:at + 2], 16) for at in (1, 3, 5))
        self.assertTrue(red == green == blue)


class FollowingTests(unittest.TestCase):
    def test_a_line_that_is_being_written_is_read_once_and_only_when_it_is_complete(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'rows.csv'
            table = Table(path)
            self.assertEqual(list(table.rows()), [])
            path.write_text('a,b\n1,2\n3,')
            self.assertEqual(list(table.rows()), [{'a': '1', 'b': '2'}])
            with path.open('a') as file:
                file.write('4\n')
            self.assertEqual(list(table.rows()), [{'a': '3', 'b': '4'}])
            self.assertEqual(list(table.rows()), [])

    def test_the_tries_are_counted_before_the_engine_writes_their_rows(self):
        with TemporaryDirectory() as folder:
            part = Path(folder)/'production/artifacts/stress-1'
            (part/'raw').mkdir(parents=True)
            (Path(folder)/'runner.json').write_text('{"status": "production"}')
            (part/'progress.json').write_text(json.dumps({'expected_evaluations': 100, 'completed_evaluations': 42, 'expected_cases': 4}))
            now = Following(folder, 'stress')
            now.look()
            self.assertEqual((now.evaluations, now.expected), (42, 100))
            (part/'progress.json').write_text(json.dumps({'expected_evaluations': 100, 'completed_evaluations': 0, 'current_case': {'algorithm': 'HO', 'evaluation': 0, 'computing_evaluation': 45}}))
            now.look()
            self.assertEqual((now.evaluations, now.tried), (45, 45))
            rows = ''.join(f's,0,HO,{number},5.0\n' for number in range(1, 51))
            (part/'raw/evaluations.csv').write_text('scenario,replication,algorithm,evaluation,best_power_w\n' + rows)
            now.look()
            now.look()
            self.assertEqual(now.evaluations, 50)

    def test_the_engine_says_what_is_missing(self):
        kind, need, there = shortage('replication 0 total ram_mib demand 8192 exceeds total host ram_mib capacity 4096')
        self.assertEqual((kind[0], need, there), ('memory', 8192, 4096))
        self.assertIsNone(shortage('Java is missing'))


class TextTests(unittest.TestCase):
    def test_a_search_that_still_improved_at_its_end_is_called_too_short(self):
        def scene(last, gain=0): return SimpleNamespace(day=None, improved={('s', 0, 'GA'): (last, gain)} if last else {}, tries_of=lambda key: 1 if key[2] == 'FirstFit' else 130)
        self.assertIn('130 tries. The second half still saved 5.0 %: too short to show what GA can do.', method(scene(123, .05), ('s', 0, 'GA')))
        self.assertTrue(method(scene(77), ('s', 0, 'GA')).endswith('Nothing better after try 77.'))
        self.assertTrue(method(scene(123, .0001), ('s', 0, 'GA')).endswith('The second half saved less than 0.1 %.'))
        self.assertEqual(method(scene(None), ('s', 0, 'GA')), 'GA: a search, 130 tries.')
        self.assertEqual(method(scene(None), ('s', 0, 'FirstFit')), 'FirstFit: a rule, takes the first host with room.')
        self.assertEqual(method(scene(None), ('s', 0, 'Mine')), 'Mine: an algorithm, 130 tries.')

    def test_a_late_step_that_saves_almost_nothing_does_not_make_a_search_too_short(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'evaluations.csv'
            path.write_text('scenario,replication,algorithm,evaluation,best_fitness_w\n' + ''.join(
                f's,0,{name},{number},{value}\n' for name, last in (('HO', 99.9), ('GA', 80)) for number, value in ((1, 200), (50, 100), (95, last), (100, last))))
            found = last_improvements(path)
        self.assertEqual([found['s', 0, name][0] for name in ('HO', 'GA')], [95, 95])
        self.assertAlmostEqual(found['s', 0, 'HO'][1], .001)
        self.assertAlmostEqual(found['s', 0, 'GA'][1], .2)

    def test_every_error_has_a_title_and_something_that_helps(self):
        for code in CODES:
            found = trouble(Failure(code, 'the reason', value=100, allowed='2000 MiB or more'))
            self.assertTrue(found.title and found.said and found.help, code)
            self.assertEqual(found.calm, code == 'CANCELLED')
            for width in (30, 90):
                self.assertTrue(trouble_text(found, C, width).plain.startswith(found.said))

    def test_a_shortage_is_a_bar_whose_missing_part_is_red(self):
        found = trouble(Failure('INFEASIBLE', 'total ram_mib demand 8192 exceeds total host ram_mib capacity 4096'))
        text = trouble_text(found, C, 72)
        red = sum(span.end - span.start for span in text.spans if span.style == C['error'])
        self.assertEqual(red, 20)
        self.assertIn('8.0 GiB', text.plain)

    def test_files_are_called_kept_only_if_there_are_some(self):
        self.assertIn('No case was finished', trouble(Failure('RUN_LOST', 'x'), None, (0, 20)).said)
        self.assertIn('are kept, but they are no result', trouble(Failure('RUN_LOST', 'x'), None, (4, 20)).said)


class NameTests(unittest.TestCase):
    def data(self, **more):
        return {'profile': 'scenario', 'state': 'complete', 'validation': 'PASS', 'arguments': [], 'resolved_config': {'name': 'small'}, 'output_directory': '/r/scenario-1-abcd1234', **more}

    def test_every_preset_is_in_the_app_with_a_plain_name(self):
        known = {(profile, name) for profile, module in (('stress', stress), *cloudsim.CONFIGURED.items()) for name in module.PRESETS}
        self.assertEqual({(profile, name) for _, profile, names in GROUPS if profile for name in names}, known)
        self.assertTrue(all(TITLES[name] for _, name in known))

    def test_a_file_of_the_user_keeps_its_own_name(self):
        self.assertEqual(titled(self.data()), 'small')
        ready = self.data(arguments=['--preset', 'order-sensitive'], resolved_config={'name': 'order-sensitive'})
        self.assertEqual(titled(ready), TITLES['order-sensitive'])
        self.assertEqual(titled({**ready, 'changes': ['replications=2']}), 'order-sensitive')

    def test_the_lists_fit_the_terminal_and_show_the_real_names(self):
        rows = [self.data(resolved_config={'name': 'x' * 300}), self.data(arguments=['--preset', 'heterogeneous-hosts'], resolved_config={'name': 'heterogeneous-hosts'}, validation='FAIL')]
        for width in (80, 120):
            lines = results_table(rows, width)
            self.assertLessEqual(max(map(len, lines)), width)
            self.assertTrue(all(line.endswith('abcd1234') for line in lines[1:]))
            self.assertIn('complete, check FAIL', lines[2])
        self.assertIn('heterogeneous-hosts', lines[2])
        lines = presets_table([{'name': name, 'cases': 4} for _, profile, names in GROUPS if profile for name in names])
        self.assertLessEqual(max(map(len, lines)), 80)


class Terminal(io.StringIO):
    def isatty(self): return True


class ScreenTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        for name in ('check_readiness', 'save_settings'):
            if hasattr(CloudSimApp, name):
                patcher = patch.object(CloudSimApp, name)
                patcher.start()
                self.addCleanup(patcher.stop)

    async def until(self, pilot, ready):
        """Waits for what a thread of the app brings. The time is only a limit."""
        for _ in range(1000):
            if ready():
                return
            await asyncio.sleep(.01)
            await pilot.pause()
        self.fail('This never came.')

    async def test_the_first_picture_has_the_mark_where_the_home_screen_draws_it(self):
        for size in ((120, 34), (80, 24)):
            out = Terminal()
            with patch.dict('os.environ', {'TERM': 'xterm-256color', 'COLORTERM': 'truecolor'}), patch('locale.getpreferredencoding', return_value='UTF-8'), \
                 patch('shutil.get_terminal_size', return_value=size), patch.object(splash, 'shown', False):
                splash.show('cloudsim', out)
                self.assertTrue(splash.shown)
                splash.hide(out)
            y, x = map(int, re.search(r'\x1b\[(\d+);(\d+)H[^█]*' + MARK[0], out.getvalue()).groups())
            self.assertTrue(out.getvalue().endswith(splash.LEAVE))
            app = Workbench(Path(self.folder.name))
            async with app.run_test(size=size) as pilot:
                await self.until(pilot, lambda: app.screen.query(Mark) and app.screen.query_one(Mark).region.width)
                self.assertEqual(app.screen.query_one(Mark).region.offset, (x - 1, y - 1))

    async def test_a_file_with_a_mistake_gets_a_page_and_no_run(self):
        path = Path(self.folder.name)/'mine.json'
        path.write_text('{ not json')
        app = Workbench(Path(self.folder.name))
        with patch.object(CloudSimApp, 'begin') as begin:
            async with app.run_test(size=(100, 30)) as pilot:
                app.start_arguments([*app.preset_arguments('scenario', ''), '--config', str(path)], 'mine')
                await self.until(pilot, lambda: isinstance(app.screen, Run) and app.screen.is_mounted and app.screen.problem)
                self.assertEqual(app.screen.problem.code, 'CONFIG_INVALID')
                self.assertIn('mine.json', str(app.screen.query_one('#w-text').render()))
        begin.assert_not_called()

    async def test_a_run_that_could_not_start_shows_why_on_its_page(self):
        app = Workbench(Path(self.folder.name))
        async with app.run_test(size=(100, 30)) as pilot:
            app.checked, app.ready, app.not_ready = True, False, 'Insufficient usable memory: 900 MiB available, 2048 MiB required'
            with patch.object(app, 'check_readiness'):
                app.start_preset('scenario', 'heterogeneous-hosts')
                await self.until(pilot, lambda: isinstance(app.screen, Run) and app.screen.is_mounted and app.screen.problem)
            self.assertEqual(app.screen.problem.code, 'MEMORY_LOW')
            self.assertFalse(app.screen.live)

    async def test_home_choice_help_and_back(self):
        app = Workbench(Path(self.folder.name))
        async with app.run_test(size=(120, 34)) as pilot:
            await self.until(pilot, lambda: isinstance(app.screen, Home) and app.screen.query(Lattice) and app.screen.query_one(Lattice).placement)
            self.assertEqual(len(app.screen.query_one(Lattice).placement.capacity), 18)
            await pilot.press('n')
            self.assertIsInstance(app.screen, New)
            await pilot.press('question_mark')
            self.assertIsInstance(app.screen, Reading)
            await pilot.press('escape', 'escape')
            self.assertIsInstance(app.screen, Home)
            await pilot.press('f5')
            self.assertEqual(app.query_one(TabbedContent).active, 'setup')
            await pilot.press('escape')
            self.assertIsInstance(app.screen, Home)

    async def test_a_preset_starts_the_worker_with_the_arguments_of_the_command_line(self):
        app = Workbench(Path(self.folder.name))
        with patch.object(CloudSimApp, 'begin') as begin:
            async with app.run_test(size=(80, 24)) as pilot:
                await self.until(pilot, lambda: isinstance(app.screen, Home) and app.screen.query('#w-start'))
                app.checked = app.ready = True
                await pilot.press('enter')
                await self.until(pilot, lambda: begin.called)
                arguments = begin.call_args.args[1] if len(begin.call_args.args) > 1 else begin.call_args.args[0]
        self.assertIn('--preset', arguments)
        self.assertEqual(arguments[arguments.index('--preset') + 1], 'heterogeneous-hosts')
        self.assertEqual(app.parsed(arguments).profile, 'scenario')


if __name__ == '__main__':
    unittest.main()
