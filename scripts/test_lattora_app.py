"""The screens of the app: what the keys do, what starts, and what stays when something fails."""
from argparse import Namespace
import asyncio
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import PropertyMock, patch

from rich.cells import cell_len
from textual.widgets import Input, Static

import cloudsim
import lattora_context
from lattora_cases import Scene
from lattora_computer import Computer
from lattora_details import Details
from lattora_follow import Following
from lattora_jobs import Jobs
from lattora_json import Failure
from lattora_names import called, RULES
from lattora_page import Job, Log, Reading
from lattora_pages import Home, New, Runs
from lattora_palette import MARK_ROWS
import lattora_picture as picture
from lattora_run_page import Run
import lattora_runs as runs
from lattora_settings import Settings
from lattora_shell import Shell
import lattora_splash as splash
from lattora_widgets import Ask, Choices, Lattice, Mark, Words
from lattora_workbench import harmless, Workbench
from test_apart import apart
import test_dynamic_runner
import test_lattora_placement


class Terminal(io.StringIO):
    encoding = 'utf-8'
    def isatty(self): return True


def words(page, name='#w-text', width=200):
    """What a part of a page says, as plain text."""
    from rich.console import Console
    out = io.StringIO()
    Console(file=out, width=width, color_system=None).print(page.query_one(name, Static).content)
    return out.getvalue()


def runs_words(app):
    return '\n'.join(notification.message for notification in app._notifications)


class ScreenTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name).resolve()
        apart(self.root, self.addCleanup, HOME=str(self.root))
        for change in (patch.object(Jobs, 'check'),
                       patch.object(Workbench, 'NOTIFICATION_TIMEOUT', 60)):          # A busy computer must not hide a message before the test has read it.
            change.start()
            self.addCleanup(change.stop)
        self.app = Workbench(self.root/'results')

    async def until(self, pilot, ready):
        """Waits for what a thread of the app brings. The time is only a limit."""
        end = time.monotonic() + 20
        while time.monotonic() < end:
            if ready():
                return
            await pilot.pause(.01)
        self.fail('This never came.')

    async def test_the_first_picture_has_the_mark_where_the_home_screen_draws_it(self):
        for size in ((120, 34), (80, 24)):
            out = Terminal()
            with patch.dict('os.environ', {'TERM': 'xterm-256color', 'COLORTERM': 'truecolor', 'LANG': 'C.UTF-8', 'LC_ALL': ''}), \
                 patch('shutil.get_terminal_size', return_value=size), patch.object(splash, 'shown', False):
                splash.show('cloudsim', out)
                self.assertTrue(splash.shown)
                splash.hide(out)
            y, x = map(int, re.search(r'\x1b\[(\d+);(\d+)H[^▄]*' + MARK_ROWS[0], out.getvalue()).groups())
            self.assertTrue(out.getvalue().endswith(splash.LEAVE))
            app = Workbench(self.root/'results')
            async with app.run_test(size=size) as pilot:
                await self.until(pilot, lambda: app.screen.query(Mark) and app.screen.query_one(Mark).region.width)
                self.assertEqual(app.screen.query_one(Mark).region.offset, (x - 1, y - 1))

    async def until_page_of(self, app, pilot, kind):
        await self.until(pilot, lambda: isinstance(app.screen, kind) and app.screen.is_mounted)
        return app.screen

    async def until_page(self, pilot, kind):
        await self.until(pilot, lambda: isinstance(self.app.screen, kind) and self.app.screen.is_mounted)
        return self.app.screen

    async def test_every_page_is_one_key_away_and_escape_goes_back(self):
        async with self.app.run_test(size=(120, 34)) as pilot:
            home = await self.until_page(pilot, Home)
            await self.until(pilot, lambda: home.query_one(Lattice).placement)
            self.assertEqual(len(home.query_one(Lattice).placement.capacity), 18)
            for key, kind in (('n', New), ('r', Runs), ('f5', Computer), ('f4', Computer), ('f3', Runs), ('f2', New), ('question_mark', Reading)):
                await pilot.press(key)
                await self.until_page(pilot, kind)
            await pilot.press('escape', 'escape')
            self.assertIs(self.app.screen, home)
            await pilot.press('escape')
            self.assertIs(self.app.screen, home)
            await pilot.press('q')
        self.assertEqual(self.app.return_code, 0)

    async def test_other_colours_reach_every_word_that_is_there(self):
        """With `t`, or when the terminal says late that it is light. Also in the pages below, and in words that are written only once."""
        folder, output = self.dynamic_run()
        placed = self.scenario_run({(0, 'FirstFit'): [0, 0], (0, 'BestFit'): [1, 1]}, algorithms=['FirstFit', 'BestFit'])
        next(placed.glob('production/artifacts/*')).joinpath('progress.json').write_text('{}')
        ended = json.loads((placed/'runner.json').read_text())
        working = {**ended, 'state': 'running', 'status': 'production', 'exit_code': None, 'output_directory': str(placed), 'finished_at': None}

        async def recoloured(what):
            """Goes through all themes, and looks at the words of every page that is open."""
            for _ in range(3):
                self.app.action_next_theme()
                await pilot.pause()
                here = {value.lower() for value in self.app.colours.values() if isinstance(value, str) and value.startswith('#')}
                for page in self.app.pages():
                    for part in page.query(Words):
                        for segment in self.app.console.render(part.content or ''):
                            for colour in filter(None, (segment.style and segment.style.color, segment.style and segment.style.bgcolor)):
                                self.assertIn(colour.name.lower(), here, (what, self.app.theme, type(page).__name__, part.id, segment.text))

        async with self.app.run_test(size=(120, 34)) as pilot:
            home = await self.until_page(pilot, Home)
            await self.until(pilot, lambda: home.scene is False)
            await recoloured('no run')
            self.assertIn('The first run fills them', words(home, '#w-caption'))
            for key, kind in (('n', New), ('r', Runs), ('f5', Computer), ('question_mark', Reading)):
                await pilot.press(key)
                await self.until_page(pilot, kind)
                await recoloured(kind.__name__)
            self.app.adjust('stress', 'medium')
            page = await self.until_page(pilot, Settings)
            await self.until(pilot, lambda: page.plan)
            await recoloured('settings')
            page.query_one('#field-vms', Input).value = 'x'
            await self.until(pilot, lambda: page.problem)
            await recoloured('a wrong value')
        self.app = Workbench(output)
        async with self.app.run_test(size=(120, 34)) as pilot:
            await self.until_page(pilot, Home)
            self.app.open_run(folder)
            page = await self.until_page(pilot, Run)
            await self.until(pilot, lambda: page.scene)
            await recoloured('a result')
            await pilot.press('e')
            page = await self.until_page(pilot, Details)
            await self.until(pilot, lambda: page.found)
            await recoloured('details')
            page.changed(ValueError('x'))
            await recoloured('changed files')
        self.app = Workbench(placed.parent)
        async with self.app.run_test(size=(120, 34)) as pilot:
            home = await self.until_page(pilot, Home)
            await self.until(pilot, lambda: home.scene)
            await recoloured('the last run')
            with patch.object(home.scene, 'power_of', side_effect=KeyError):
                home.show_case()
                await recoloured('a run that cannot be drawn')
            with patch('lattora_runs.read', return_value=working), patch('lattora_run_page.working', return_value=('x', ['x'], None, 'search')) as step:
                self.app.open_run(placed)
                page = await self.until_page(pilot, Run)
                await self.until(pilot, lambda: page.drawn)
                page.clock.pause()          # Nothing new comes.
                await recoloured('a search')
                step.return_value = 'x', ['x'], None, 'start'
                await recoloured('between two steps')

    async def test_after_ctrl_z_and_fg_everything_is_drawn_again(self):
        async with self.app.run_test(size=(80, 24)) as pilot:
            await self.until_page(pilot, Home)
            with patch.object(self.app.screen, 'refresh') as refresh:
                self.app.app_resume_signal.publish(self.app)
                await self.until(pilot, lambda: any(call.kwargs.get('layout') for call in refresh.call_args_list))

    async def test_keys_that_come_before_the_parts_of_a_page_do_no_harm(self):
        """For example the rest of a command that somebody has typed while the app was loaded."""
        folder, output = self.dynamic_run()
        data = runs.read(folder)
        pages = New, Runs, Computer, lambda: Run(data), lambda: Details(data), lambda: Reading('x'), lambda: Log('x', folder/'console.log'), lambda: Settings('stress', 'tiny')
        self.app = Workbench(output)
        async with self.app.run_test(size=(120, 34)) as pilot:
            await self.until_page(pilot, Home)
            for make in pages:
                page = make()
                self.app.push_screen(page)
                self.assertFalse(page.complete)
                for binding in page.BINDINGS:
                    if not binding.action.startswith('app.') and binding.action != 'back':
                        await page.run_action(binding.action)
                await self.until(pilot, lambda: page.ready_for_keys)
                self.assertEqual([type(one) for one in self.app.pages()], [Home, type(page)])
                self.app.pop_screen()

    async def test_a_page_that_somebody_leaves_at_once_does_no_harm(self):
        async with self.app.run_test(size=(80, 24)) as pilot:
            home = await self.until_page(pilot, Home)
            for page in (Computer, New, Runs, lambda: Settings('stress', 'small'), lambda: Settings('smoke')) * 2:
                self.app.open_page(page())
                self.app.go_home()
            await self.until(pilot, lambda: self.app.screen is home)

    async def test_a_preset_starts_with_the_arguments_of_the_command_line(self):
        with patch('lattora_workbench.prepare', return_value=(None, [])) as prepare, patch('lattora_workbench.launch', side_effect=Failure('DISK_LOW', 'full')) as launch:
            async with self.app.run_test(size=(80, 24)) as pilot:
                await self.until_page(pilot, Home)
                await pilot.press('enter')
                page = await self.until_page(pilot, Run)
                await self.until(pilot, lambda: page.problem)
                self.assertEqual(page.problem.code, 'DISK_LOW')
                self.assertIn('The disk is full', words(page, '#w-title'))
        options, arguments, _ = launch.call_args.args
        self.assertEqual((options.profile, options.preset), ('scenario', 'heterogeneous-hosts'))
        self.assertEqual(cloudsim.parse_args(arguments).output_dir, self.root/'results')
        prepare.assert_called_once()

    async def test_a_big_run_asks_first_and_a_no_starts_nothing(self):
        with patch('lattora_workbench.prepare', return_value=(None, ['It has 10,000 VMs.'])), patch('lattora_workbench.launch', side_effect=Failure('DISK_LOW', 'full')) as launch:
            async with self.app.run_test(size=(80, 24)) as pilot:
                home = await self.until_page(pilot, Home)
                self.app.start_preset('stress', 'large')
                ask = await self.until_page(pilot, Ask)
                self.assertIn('It has 10,000 VMs.', ask.words[1])
                await pilot.press('enter')          # The safe answer has the focus.
                await self.until(pilot, lambda: self.app.screen is home)
                launch.assert_not_called()
                self.app.start_preset('stress', 'large')
                await self.until_page(pilot, Ask)
                await pilot.press('right', 'enter')
                await self.until(pilot, lambda: launch.called)

    async def test_a_start_that_fails_after_somebody_left_is_told(self):
        go = threading.Event()

        def launch(options, arguments, order):
            go.wait(20)
            raise Failure('DISK_LOW', 'No space left')
        with patch('lattora_workbench.prepare', return_value=(None, [])), patch('lattora_workbench.launch', side_effect=launch):
            async with self.app.run_test(size=(80, 24)) as pilot:
                home = await self.until_page(pilot, Home)
                self.app.start_preset('stress', 'tiny')
                await self.until_page(pilot, Run)
                await pilot.press('escape')
                await self.until(pilot, lambda: self.app.screen is home)
                go.set()
                await self.until(pilot, lambda: 'The disk is full' in runs_words(self.app))

    async def test_a_late_question_never_opens_over_another_page(self):
        for leave in (True, False):
            go = threading.Event()

            def prepare(options):
                go.wait(20)
                return None, ['It has 10,000 VMs.']
            self.app = Workbench(self.root/'results')
            with patch('lattora_workbench.prepare', side_effect=prepare), patch('lattora_workbench.launch') as launch:
                async with self.app.run_test(size=(80, 24)) as pilot:
                    home = await self.until_page(pilot, Home)
                    self.app.start_preset('stress', 'large')
                    await self.until_page(pilot, Run)
                    await pilot.press('r' if leave else 'question_mark')
                    other = await self.until_page(pilot, Runs if leave else Reading)
                    go.set()
                    if leave:
                        await self.until(pilot, lambda: 'was not started' in runs_words(self.app))
                        self.assertIs(self.app.screen, other)
                    else:
                        await self.until_page(pilot, Ask)
                        await pilot.press('enter')
                        await self.until(pilot, lambda: self.app.screen is home)
                launch.assert_not_called()

    async def test_enter_starts_from_every_setting(self):
        with patch.object(Workbench, 'start_arguments') as start:
            async with self.app.run_test(size=(80, 24)) as pilot:
                await self.until_page(pilot, Home)
                self.app.adjust('stress', 'tiny')
                page = await self.until_page(pilot, Settings)
                await self.until(pilot, lambda: page.plan)
                page.query_one('#field-build').focus()
                await pilot.press('right', 'enter')
        start.assert_called_once()
        self.assertIn('--force-build', start.call_args.args[0])

    def installed(self):
        """The app as an installation has it: with settings."""
        for name, value in (('bundled', True), ('version', '2.1.0')):
            change = patch(f'lattora_context.ExecutionContext.{name}', new_callable=PropertyMock, return_value=value)
            change.start()
            self.addCleanup(change.stop)
        return Workbench().context.config

    async def test_two_open_apps_keep_each_others_settings(self):
        config = self.installed()
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text('{"mine": 1}')
        first, second = Workbench(), Workbench()
        first.remember(heap_mib=2048)
        second.remember(theme='cloudsim-paper')
        first.remember('/one')
        second.remember('/two')
        self.assertEqual(json.loads(config.read_text()), {'mine': 1, 'heap_mib': 2048, 'theme': 'cloudsim-paper', 'folders': ['/one', '/two']})
        self.assertEqual([path.name for path in config.parent.iterdir()], [config.name])

    async def test_the_settings_keep_their_mode_and_their_place(self):
        config, own = self.installed(), self.root/'own.json'
        own.write_text('{}')
        own.chmod(0o600)
        config.parent.mkdir(parents=True, exist_ok=True)
        config.symlink_to(own)
        Workbench().remember(heap_mib=2048)
        self.assertEqual((json.loads(own.read_text()), own.stat().st_mode & 0o777, config.is_symlink()), ({'heap_mib': 2048}, 0o600, True))

    async def test_apps_with_links_to_the_same_settings_wait_for_each_other(self):
        config, own = self.installed(), self.root/'shared/own.json'
        own.parent.mkdir()
        own.write_text('{}')
        config.parent.mkdir(parents=True, exist_ok=True)
        config.symlink_to(own)
        app, load, seen = Workbench(), lattora_context.load_json, []

        def loaded(path):
            place = os.open(own.parent, os.O_RDONLY)
            try:
                fcntl.flock(place, fcntl.LOCK_EX | fcntl.LOCK_NB)
                seen.append('free')
            except BlockingIOError:
                seen.append('locked')
            finally:
                os.close(place)
            return load(path)
        with patch('lattora_context.load_json', loaded):
            app.remember(heap_mib=2048)
        self.assertEqual((seen, json.loads(own.read_text())), (['locked'], {'heap_mib': 2048}))

    async def test_read_only_settings_stay_as_they_are(self):
        """The app does not say so if it only wanted to remember the terminal."""
        config = self.installed()
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text('{"mine": 1}')
        config.chmod(0o444)
        app, before = Workbench(), config.stat()
        with patch.object(app, 'notify') as notify:
            app.remember(terminal={'name': 'kitty', 'said': 'light 1'})
            notify.assert_not_called()
            app.remember(heap_mib=2048)
            self.assertIn('read-only', notify.call_args.args[0])
        self.assertEqual((config.read_text(), config.stat().st_mode, config.stat().st_ino), ('{"mine": 1}', before.st_mode, before.st_ino))
        self.assertEqual(app.preferences['heap_mib'], 2048)         # Until the app is closed.

    async def test_a_chosen_folder_is_there_after_a_restart_and_is_never_forgotten(self):
        config, chosen = self.installed(), self.root/'drive/runs'
        folder, output = self.dynamic_run()
        async with (app := Workbench()).run_test(size=(80, 24)):
            with patch.object(app, 'prepare_run'):
                app.start_arguments(['--profile', 'stress', '--preset', 'tiny', '--output-dir', str(chosen)], 'x')
                app.start_arguments(['--profile', 'stress', '--preset', 'tiny', '--output-dir', str(output)], 'x')
        self.assertEqual(json.loads(config.read_text())['folders'], [str(chosen), str(output)])
        app = Workbench()
        async with app.run_test(size=(80, 24)) as pilot:         # `chosen` is not there now.
            home = await self.until_page_of(app, pilot, Home)
            await self.until(pilot, lambda: home.found)
            self.assertEqual([data['output_directory'] for data in home.found], [str(folder)])
            await pilot.press('t')
            self.assertFalse(app._notifications)
        self.assertEqual(json.loads(config.read_text())['folders'], [str(chosen), str(output)])
        chosen.parent.mkdir()
        shutil.copytree(folder, chosen/folder.name)              # The drive is back.
        self.assertEqual(len(Workbench().every_run()), 2)
        for damaged in ('x', [5, None, '', 'relative', '\x00', '/a\x00b'], {'a': 1}):
            config.write_text(json.dumps({'folders': damaged}))
            self.assertEqual(Workbench().every_run(), [])

    @unittest.skipIf(os.getuid() == 0, 'root can read everything')
    async def test_a_folder_that_cannot_be_read_hides_only_itself(self):
        folder, output = self.dynamic_run()
        for name in ('closed', 'results'):
            (self.root/name/'scenario-1').mkdir(parents=True)
        self.app = Workbench(output)
        self.app.places[self.root/'closed'] = None
        for path in (self.root/'closed', self.root/'results/scenario-1'):
            path.chmod(0)
            self.addCleanup(path.chmod, 0o700)
        with patch('lattora_context.ExecutionContext.results', new_callable=PropertyMock, return_value=self.root/'results'):
            async with self.app.run_test(size=(80, 24)) as pilot:
                home = await self.until_page(pilot, Home)
                await self.until(pilot, lambda: home.found)
                await pilot.press('r')
                await self.until(pilot, lambda: isinstance(self.app.screen, Runs) and getattr(self.app.screen, 'data', None))
                self.assertEqual(list(self.app.screen.data), [str(folder)])
                self.assertEqual(runs_words(self.app).count('cannot be listed'), 1)
                self.assertIsNone(self.app.return_code)

    async def test_the_list_of_runs_can_be_left_before_its_run_is_read(self):
        """The reader goes on in the short moment when the list has gone and nobody has stopped its threads yet."""
        folder, output = self.dynamic_run()
        self.app = Workbench(output)
        asleep, gone = threading.Event(), threading.Event()
        def until_the_list_is_gone(seconds):
            page, end = self.app.screen, time.monotonic() + 20
            asleep.set()
            while page.query('#w-list'):
                if time.monotonic() > end:
                    return
                time.sleep(.001)        # Without it this loop slows down the app that it waits for.
            gone.set()
        async with self.app.run_test(size=(80, 24)) as pilot:
            home = await self.until_page(pilot, Home)
            await self.until(pilot, lambda: home.found)
            with patch('lattora_pages.Scene') as read, patch('lattora_pages.time', Namespace(**{**vars(time), 'sleep': until_the_list_is_gone})):
                await pilot.press('r')
                await self.until(pilot, asleep.is_set)
                self.assertEqual(self.app.screen.wanted, str(folder))
                await pilot.press('escape')
                await self.until(pilot, gone.is_set)
                await pilot.pause(.1)
            read.assert_not_called()         # Reading a large run takes a while, and the app would wait for it when it closes.
            self.assertEqual((self.app.return_code, self.app.screen), (None, home))

    async def test_the_page_of_a_run_can_be_left_while_the_run_is_asked_to_stop(self):
        folder, output = self.dynamic_run()
        self.app = Workbench(output)
        asked, left = threading.Event(), threading.Event()
        def cancel(folder):
            asked.set()
            left.wait(20)
            raise Failure('RUN_LOST', 'Nobody works on it.')
        async with self.app.run_test(size=(80, 24)) as pilot:
            home = await self.until_page(pilot, Home)
            self.app.open_run(str(folder))
            page = await self.until_page(pilot, Run)
            await self.until(pilot, lambda: page.scene)
            page.live = page.stopping = True          # As if it had ended by itself at this moment.
            page.following = Following(str(folder), 'dynamic')
            with patch('lattora_workbench.cancel', cancel):
                self.app.follow_stop(page.data, page)
                await self.until(pilot, asked.is_set)
                await pilot.press('escape')
                await self.until(pilot, lambda: self.app.screen is home and not page.query('#w-title'))
                left.set()
                await self.until(pilot, lambda: not page.stopping)
            await pilot.pause(.1)
            self.assertIsNone(self.app.return_code)
            self.assertEqual([message.message for message in self.app._notifications], ['Nobody works on it.'])

    async def test_a_thread_that_brings_something_while_the_app_closes_does_no_harm(self):
        brought = []
        async with self.app.run_test(size=(80, 24)) as pilot:
            await self.until_page(pilot, Home)
            loop, main = self.app._loop, threading.current_thread()
            def closing(app):
                """Still open for the thread that asks. Then the app has closed, and has forgotten its loop."""
                app._loop = None
                return threading.current_thread() is not main
            try:
                with patch.object(Workbench, 'is_running', property(closing)):
                    await asyncio.wait_for(asyncio.to_thread(self.app.hand_over, brought.append, 1), 20)
            finally:
                self.app._loop = loop
            await asyncio.wait_for(asyncio.to_thread(self.app.hand_over, brought.append, 2), 20)
        self.assertEqual(brought, [2])

    async def test_a_file_with_a_mistake_gets_a_page_and_no_run(self):
        path = self.root/'mine.json'
        path.write_text('{ not json')
        with patch('lattora_workbench.launch') as launch:
            async with self.app.run_test(size=(100, 30)) as pilot:
                self.app.start_arguments([*self.app.preset_arguments('scenario', ''), '--config', str(path)], 'mine')
                page = await self.until_page(pilot, Run)
                self.assertEqual(page.problem.code, 'CONFIG_INVALID')
                self.assertIn('mine.json', words(page))
        launch.assert_not_called()

    async def test_the_settings_of_a_stress_run(self):
        with patch.object(Workbench, 'start_arguments') as start:
            async with self.app.run_test(size=(80, 24)) as pilot:
                await self.until_page(pilot, Home)
                self.app.adjust('stress', 'small')
                page = await self.until_page(pilot, Settings)
                await self.until(pilot, lambda: page.plan)
                self.assertIn('37,554 are tried', words(page))
                page.query_one('#field-population', Input).value = 'many'
                await pilot.press('enter')
                self.assertIn('Population', words(page))
                self.assertEqual(page.focused.id, 'field-population')
                start.assert_not_called()
                page.query_one('#field-population', Input).value = '10'
                await pilot.press('down')
                self.assertEqual(page.focused.id, 'field-iterations')
                await self.until(pilot, lambda: page.plan and '13,354 are tried' in words(page))
                await pilot.press('escape')
                self.app.adjust('stress', 'small')
                page = await self.until_page(pilot, Settings)
                self.assertEqual(page.query_one('#field-population', Input).value, '10')         # What was typed stays.
                page.query_one('#field-vms', Input).value = '600'
                await pilot.press('enter')
        arguments, title = start.call_args.args
        options = cloudsim.parse_args(arguments)
        self.assertEqual((options.vms, options.hosts, options.population, options.heap_mib, title), (600, 100, 10, 1024, '600 VMs on 100 hosts'))

    async def test_a_frozen_profile_shows_its_protocol_and_changes_only_the_seed(self):
        file = self.root/'seed.properties'
        async with self.app.run_test(size=(120, 34)) as pilot:
            await self.until_page(pilot, Home)
            self.app.adjust('research', '')
            page = await self.until_page(pilot, Settings)
            await self.until(pilot, lambda: page.plan)
            self.assertFalse(page.query('#field-population'))
            self.assertIn('450', words(page))
            file.write_text('population=2')
            page.query_one('#field-config', Input).value = str(file)
            await self.until(pilot, lambda: page.problem)
            self.assertEqual(page.wrong(), 'config')
            file.write_text('master.seed=77')
            page.changed()
            await self.until(pilot, lambda: page.plan and '77' in words(page))

    async def test_an_installed_app_has_no_builds_and_a_checkout_has_them(self):
        for bundled in (True, False):
            with patch('lattora_context.ExecutionContext.bundled', new_callable=PropertyMock, return_value=bundled), patch('lattora_context.ExecutionContext.version', new_callable=PropertyMock, return_value='2.1.0'):
                self.app = Workbench()
                if bundled:
                    self.assertEqual(self.app.output_parent, (self.root/('Library/Application Support/lattora/results' if sys.platform == 'darwin' else '.local/share/lattora/results')).resolve())
                async with self.app.run_test(size=(80, 24)) as pilot:
                    await self.until_page(pilot, Home)
                    await pilot.press('f5')
                    page = await self.until_page(pilot, Computer)
                    offered = {row[3] for row in page.query_one(Choices).items}
                    self.assertEqual({'build', 'test', 'setup', 'java'} & offered, set() if bundled else {'build', 'test', 'setup', 'java'})
                    self.app.adjust('smoke', '')
                    page = await self.until_page(pilot, Settings)
                    self.assertEqual(bool(page.query('#field-build')), not bundled)
                    if not bundled:
                        page.query_one('#field-build').focus()
                        await pilot.press('right')
                        self.assertIn('--force-build', page.arguments())
                        await pilot.press('space')
                        self.assertIn('--skip-build', page.arguments())
                        self.assertNotIn('--force-build', page.arguments())

    async def test_a_computer_that_is_not_ready_says_why_and_what_helps(self):
        async with self.app.run_test(size=(80, 24)) as pilot:
            home = await self.until_page(pilot, Home)
            self.app.checked = {'action': 'check', 'status': 'failed', 'exit_code': 1, 'error': 'Insufficient usable memory: 900 MiB available, 3072 MiB required'}
            self.app.job_ended('check', self.app.checked, None)
            self.assertIn('press F5', str(home.query('.state').first(Static).content))
            await pilot.press('f5')
            page = await self.until_page(pilot, Computer)
            self.assertIn('Not enough free memory', words(page, '#w-title'))
            self.assertIn('900 MiB', words(page))
            self.assertIn('then check again', words(page).lower())

    async def test_the_memory_for_java_is_saved_only_if_it_is_a_number(self):
        with patch('lattora_context.ExecutionContext.bundled', new_callable=PropertyMock, return_value=True), patch('lattora_context.ExecutionContext.version', new_callable=PropertyMock, return_value='2.1.0'):
            self.app = Workbench()
            async with self.app.run_test(size=(80, 24)) as pilot:
                await self.until_page(pilot, Home)
                await pilot.press('f5')
                page = await self.until_page(pilot, Computer)
                for value in ('lots', '100', '2048'):
                    page.heap(value)
                await pilot.press('t')
            self.assertEqual(json.loads(self.app.context.config.read_text()), {'heap_mib': 2048, 'theme': 'cloudsim-ember'})
            self.assertIn('2048', self.app.preset_arguments('stress', 'small'))

    def dynamic_run(self):
        fixture = test_dynamic_runner.DynamicRunnerTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        return fixture.run_with('complete', '--config', str(fixture.write()))[2], fixture.output

    async def test_a_finished_run_from_the_list_to_its_details_and_its_validation(self):
        folder, output = self.dynamic_run()
        self.app = Workbench(output)
        async with self.app.run_test(size=(120, 34)) as pilot:
            await self.until_page(pilot, Home)
            await pilot.press('r')
            page = await self.until_page(pilot, Runs)
            await self.until(pilot, lambda: page.query_one('#w-list').value == str(folder))
            await pilot.press('enter')
            page = await self.until_page(pilot, Run)
            await self.until(pilot, lambda: page.scene)
            await pilot.press('e')
            page = await self.until_page(pilot, Details)
            await self.until(pilot, lambda: page.found)
            text = words(page, '#w-words')
            for part in ('Drain', 'None', 'What was checked', str(folder.name), 'lattora run --profile dynamic' if self.app.context.bundled else 'run --profile dynamic'):
                self.assertIn(part, text)
            narrow = words(page, '#w-words', 60)
            checked = narrow[narrow.index('What was checked\n'):narrow.index('What it means')].splitlines()[1:]
            self.assertEqual([line for line in checked if line.strip() and not line.startswith(('✓ ', '  '))], [])      # A long line goes on below its start.
            await pilot.press('escape')
            await self.until_page(pilot, Run)
            await pilot.press('e')                                  # A second time: the old app then showed the list again.
            page = await self.until_page(pilot, Details)
            await self.until(pilot, lambda: page.found)
            await pilot.pause(.3)
            self.assertIs(self.app.screen, page)
            self.assertEqual(words(page, '#w-words'), text)
            await pilot.press('m')
            self.assertIn('"validation": "PASS"', words(page, '#w-words'))
            with patch.object(self.app, 'start_job') as start:
                await pilot.press('v')
            self.assertEqual(start.call_args.args[1][:2], ['--validate', str(folder)])
            self.app.job_ended('validate', {'action': 'validate', 'status': 'complete', 'exit_code': 0, 'validation': 'PASS'}, None)
            self.assertEqual(self.app.state_line()[0], 'The second program came to the same result')
            self.assertIs(self.app.screen, page)
            self.app.job_ended('validate', {'action': 'validate', 'status': 'failed', 'exit_code': 1, 'validation': 'NOT_RUN', 'error': 'Independent replay validation failed'}, None)
            page = await self.until_page(pilot, Job)
            self.assertIn('does not agree', words(page, '#w-title'))

    async def test_words_of_a_file_are_shown_and_never_obeyed(self):
        names = ('\x1b[31mred\x1b[0m\x07', '[bold]x[/] [@click=app.exit]y[/]', '\u202eabc\u202c مرحبا', '日本語' * 40, 'a' * 400, 'two\nlines\r\t')
        for number, name in enumerate(names):
            folder = self.root/'results'/f'scenario-2026123{number}T100000Z-{number:08}'
            folder.mkdir(parents=True)
            (folder/'runner.json').write_text(json.dumps({'profile': 'scenario', 'status': 'failed', 'exit_code': 1, 'started_at': f'2026-12-3{number}', 'arguments': ['--config', name],
                                                          'resolved_config': {'name': name}, 'error': name, 'error_code': 'ENGINE_FAILED'}))
            (folder/'console.log').write_text(name)
        async with self.app.run_test(size=(80, 24)) as pilot:
            await self.until_page(pilot, Home)
            for folder in sorted((self.root/'results').iterdir()):
                self.app.open_run(folder)
                page = await self.until_page(pilot, Run)
                await self.until(pilot, lambda: page.problem)
                await pilot.press('e')
                await self.until(pilot, lambda: getattr(self.app.screen, 'found', None))
                for text in (page.place, words(self.app.screen, '#w-words')):
                    self.assertNotRegex(text, '[\x00-\x09\x0b-\x1f\x7f\u202a-\u202e]')
                await pilot.press('m', 'l')
                self.app.notify((folder/'console.log').read_text())
                self.app.go_home()
            self.assertIn('[@click=app.exit]y[/]', runs_words(self.app))
            await pilot.press('r')
            page = await self.until_page(pilot, Runs)
            await self.until(pilot, lambda: len(page.query_one('#w-list').items) == len(names))
            for line in page.query_one('#w-list').paint(40, 20):
                self.assertEqual(sum(cell_len(part[0]) for part in line), 40)
            self.assertIsNone(self.app.return_code)

    async def test_no_control_character_reaches_the_terminal_from_anywhere(self):
        bad = 'a\x1b[31m\x07\x9b2J\u202eb'
        async with self.app.run_test(size=(80, 24)) as pilot:
            home = await self.until_page(pilot, Home)
            home.query_one('#w-caption').update(bad)
            self.app.say(bad)
            self.app.open_page(Reading(bad, bad))
            for page in (await self.until_page(pilot, Reading), home):
                self.app.go_home() if page is home else None
                await pilot.pause()
                shown = '\n'.join(''.join(part.text for part in line) for line in self.app.screen._compositor.render_strips())
                self.assertRegex(shown, r'a.*b')
                self.assertNotRegex(shown, '[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e]')
        self.assertEqual(harmless('日本\x1b x'), '日本' + ' ' * cell_len('\x1b') + ' x')

    async def test_what_was_said_about_an_older_run_goes_when_another_one_starts(self):
        async with self.app.run_test(size=(80, 24)) as pilot:
            await self.until_page(pilot, Home)
            self.app.say('small: lost', 'warm')
            with patch.object(self.app, 'prepare_run'):
                self.app.start_arguments(['--profile', 'stress', '--preset', 'tiny'], 'x')
            await self.until_page(pilot, Run)
            self.assertNotIn('lost', self.app.state_line()[0])
            self.app.say('This is new')
            await pilot.pause(.1)
            self.assertEqual(self.app.state_line()[0], 'This is new')

    async def test_a_damaged_record_never_ends_the_app(self):
        folder, output = self.dynamic_run()
        path = folder/'runner.json'
        whole = json.loads(path.read_text())
        self.app = Workbench(output)
        async with self.app.run_test(size=(120, 34)) as pilot:
            await self.until_page(pilot, Home)
            for change in ({'resolved_config': None}, {'resolved_config': 'x'}, {'resolved_config': {}}, {'results': None}, {'production': 7}, {'run_directory': None}, {'arguments': 'x'},
                           {'started_at': 5}, {'execution': []}, {'status': 'failed', 'exit_code': 1, 'resolved_config': {'hosts': 3}}, {'status': 'production', 'exit_code': None, 'resolved_config': []}):
                path.write_text(json.dumps({**whole, **change}))
                self.app.open_run(folder)
                page = await self.until_page(pilot, Run)
                await self.until(pilot, lambda: page.problem or page.scene)
                self.app.details(page.data)
                page = await self.until_page(pilot, Details)
                await self.until(pilot, lambda: page.found)
                await pilot.press('r')
                await self.until_page(pilot, Runs)
                self.app.go_home()
            # A run that ended badly, or still works, with what a crash can leave in its other files.
            path.write_text(json.dumps({**whole, 'profile': 'stress', 'status': 'failed', 'exit_code': 1, 'error': 'x'}))
            part = next(folder.glob('production/artifacts/*'))
            for name, text in (('raw/evaluations.csv', ''), ('raw/evaluations.csv', 'a,b\n1,2\n'), ('raw/cases.csv', '\x00\n\n'), ('progress.json', '[]'), ('progress.json', '{"current_case": 5, "expected_cases": "x"}'), ('progress.json', '')):
                (part/name).write_text(text)
                self.app.open_run(folder)
                page = await self.until_page(pilot, Run)
                await self.until(pilot, lambda: page.problem)
                self.app.go_home()
            self.assertIsNone(self.app.return_code)

    def scenario_run(self, cases, vms=({'label': 'db'}, {'label': 'web'}), **more):
        fixture = test_lattora_placement.PlacementTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.make(test_lattora_placement.config(list(vms), **more), cases)
        run = Path(fixture.folder)/'production/artifacts/scenario-1'
        record = json.loads((run/'run.json').read_text())
        for name in ('raw/cases.csv', 'raw/placements.csv'):       # The engine also writes the name of the scenario.
            head, *rows = (run/name).read_text().splitlines()
            if 'scenario' not in head.split(','):
                (run/name).write_text('\n'.join([head + ',scenario', *(row + ',own' for row in rows)]) + '\n')
                record['files'][name] = hashlib.sha256((run/name).read_bytes()).hexdigest()
        (run/'run.json').write_text(json.dumps(record))
        return Path(fixture.folder)

    async def test_the_placement_of_the_user_comes_first_and_has_no_tries_and_no_time(self):
        folder = self.scenario_run({(0, 'FirstFit'): [0, 0], (0, 'BestFit'): [1, 1], (0, 'Given'): [0, 1]}, algorithms=['FirstFit', 'BestFit', 'Given'], placement={'file': 'now.csv'})
        for size in ((120, 34), (80, 24)):
            self.app = Workbench(folder.parent)
            async with self.app.run_test(size=size) as pilot:
                await self.until_page(pilot, Home)
                self.app.open_run(folder)
                page = await self.until_page(pilot, Run)
                await self.until(pilot, lambda: page.scene)
                self.assertIsNone(page.problem and page.problem.message)
                self.assertEqual(page.key[2], 'Given')
                self.assertIn('Your placement uses 2 of', words(page, '#w-title'))
                text, side = words(page), words(page, '#w-side-text')
                self.assertIn('The best one that was found, by FirstFit, uses 1 host', text)
                self.assertIn('not proven', text)
                self.assertIn('Your placement', side)
                self.assertNotIn('Given', side + text)
                self.assertNotIn('tries', side)
                self.assertNotIn('one try', side)
                await pilot.press('left')
                await self.until(pilot, lambda: 'uses 1 of' in words(page, '#w-title'))
                await pilot.press('e')
                page = await self.until_page(pilot, Details)
                await self.until(pilot, lambda: page.found)
                self.assertRegex(words(page, '#w-words'), r'Your placement +1 .* –\n')
        out = Terminal()
        Shell(Namespace(heap_mib=1024), out).result(runs.read(folder))
        text = ' '.join(re.sub(r'\x1b\[[^m]*m', '', out.getvalue()).split())
        self.assertIn('Your placement uses 2 of', text)
        self.assertNotIn('see the details', text)               # A shell has none, so the text is there.
        self.assertIn('The watts are calculated with', text)

    async def test_a_run_in_which_nothing_was_placed_says_so(self):
        folder = self.scenario_run({(0, 'FirstFit'): None, (0, 'BestFit'): None}, algorithms=['FirstFit', 'BestFit'])
        self.app = Workbench(folder.parent)
        async with self.app.run_test(size=(120, 34)) as pilot:
            await self.until_page(pilot, Home)
            self.app.open_run(folder)
            page = await self.until_page(pilot, Run)
            await self.until(pilot, lambda: page.scene)
            self.assertIn('No algorithm found a place', words(page, '#w-title'))
            self.assertIn('FirstFit: no placement', words(page, '#w-side-text'))
            await pilot.press('left', 'down', 'm', 'x', 'full_stop')
            self.assertIsNone(self.app.return_code)

    async def test_up_and_down_show_the_other_workloads(self):
        still = self.scenario_run({(number, 'FirstFit'): [0, 1] for number in range(2)}, algorithms=['FirstFit'], replications=2)
        for folder, days in ((still, False), (self.dynamic_run()[0], True)):
            self.app = Workbench(folder.parent)
            with self.subTest(days=days):
                async with self.app.run_test(size=(120, 34)) as pilot:
                    await self.until_page(pilot, Home)
                    self.app.open_run(folder)
                    page = await self.until_page(pilot, Run)
                    await self.until(pilot, lambda: page.scene)
                    many = page.workloads()
                    where = lambda: many.index(page.key[0] if days else page.key[:2])
                    first = where()
                    for key, by in (('down', 1), ('up', 0), ('up', -1), ('pagedown', -1), ('home', -1)):
                        await pilot.press(key)
                        self.assertEqual(where(), (first + by) % len(many), key)
                    if not days:
                        self.assertEqual(len(many), 2)

    async def test_a_small_window_cuts_nothing_that_belongs_to_the_result(self):
        names = ['GreedyDecreasing', 'BestFit', 'RuleStartHO', 'HO', 'GA', 'RandomSearch', 'RandomRepair', 'FirstFit', 'Greedy']
        places = [[0, 2], [0, 3], [1, 2], [2, 3], [1, 3], [3, 1], [2, 1], [1, 0], [2, 2]]
        for count, sets, unplaced in ((5, 1, 0), (9, 1, 0), (9, 2, 0), (9, 2, 1)):
            cases = {(0, name): place for name, place in zip(names[:count], places)}
            if sets > 1:
                cases |= {(1, name): None if unplaced and name == 'HO' else place for (_, name), place in cases.items()}
            folder = self.scenario_run(cases, algorithms=names[:count], replications=sets, optimizer={'population': 10, 'iterations': 4})
            self.app = Workbench(folder.parent)
            with patch.object(Scene, 'tries_of', lambda scene, key: 1 if key[2] in RULES else 130), patch.dict(os.environ, {'LATTORA_MOTION': 'off'}):
                async with self.app.run_test(size=(60, 18)) as pilot:
                    await self.until_page(pilot, Home)
                    self.app.open_run(folder)
                    page = await self.until_page(pilot, Run)
                    await self.until(pilot, lambda: page.scene)
                    await pilot.pause()
                    first = '\n'.join(strip.text for strip in page._compositor.render_strips())
                    self.assertIn('Checked by a second program', first)
                    self.assertIn('e details', first)
                    self.assertEqual('workload 1 of 2' in first, sets > 1)
                    page.scene.improved = {key: (123, .05) for key in page.scene.cases if key[2] not in RULES}
                    for size in ((60, 18), (80, 24), (100, 20))[:3 if count == 9 else 1]:
                        await pilot.resize_terminal(*size)
                        for name in [name for name in names[:count] if size == (60, 18) and sets > unplaced or name in ('BestFit', 'HO', 'GA')]:
                            for part in ('#w-title', '#w-text'):            # As at the first time: these two were shorter before.
                                page.query_one(part).update('')
                            await pilot.pause()
                            page.key = 'own', 0, name
                            page.draw()
                            await pilot.pause()
                            shown = [strip.text.rstrip() for strip in page._compositor.render_strips()]
                            seen, side = ' '.join(' '.join(shown).split()), ' '.join(words(page, '#w-side-text').split())
                            with self.subTest(size=size, algorithms=count, unplaced=unplaced, algorithm=name):
                                self.assertIn('Checked by a second program', seen)
                                self.assertIn('esc back', seen)
                                self.assertIn('▌' + called(name), seen)
                                self.assertEqual(len(shown), size[1])
                                for line in words(page, '#w-side-text').splitlines():        # All of it is on the screen.
                                    self.assertIn(' '.join(line.split()), seen)
                                if name not in RULES:
                                    self.assertRegex(side, r'too short.*still saved 5.0 %|still saved 5.0 %: too short')
                                if unplaced:
                                    self.assertIn('HO: no placement for 1 workload', seen)
                                    self.assertIn('are compared.', side)
                                elif 'more: see the details' not in seen:
                                    self.assertEqual(count, sum(bool(re.search(rf'[ ▌]{called(name)} +▄', seen)) for name in names[:count]))
                                self.assertTrue(sets > 1 or size == (100, 20) or 'more: see' not in seen)
                                for line in shown:         # The words below the picture are a whole sentence.
                                    if re.search('A tile is|Each tile|Blocks are', line):
                                        self.assertTrue(line.endswith('.'), line)

    async def test_a_line_and_a_tile_say_for_how_many_hosts_they_stand(self):
        day, lines = self.dynamic_run()[0], picture.day_lines
        packed = self.scenario_run({(0, 'FirstFit'): [0, 0]})
        for folder, single, many in ((day, 'Each line is a host, lit while VMs are on it', 'Each line is 3 hosts, lit while VMs are on one'), (packed, 'A tile is a host: brighter is fuller', 'A tile is 3 hosts: brighter is fuller')):
            for each, said in ((1, single), (3, many)):
                self.app = Workbench(folder.parent)
                with patch.object(picture, 'day_lines', lambda *given: (lines(*given)[0], each)), patch('lattora_run_page.towers', return_value=None), patch.object(picture, 'tile_size', return_value=(2, 8, each)):
                    async with self.app.run_test(size=(60, 24)) as pilot:
                        await self.until_page(pilot, Home)
                        self.app.open_run(folder)
                        page = await self.until_page(pilot, Run)
                        await self.until(pilot, lambda: page.scene and said in words(page, '#w-caption'))

    async def test_algorithms_that_placed_different_vms_are_not_compared(self):
        folder = self.scenario_run({(0, 'FirstFit'): [0, 0], (0, 'BestFit'): None, (1, 'FirstFit'): None, (1, 'BestFit'): [2, 3]}, algorithms=['FirstFit', 'BestFit'], replications=2)
        for size in ((120, 34), (60, 18)):
            self.app = Workbench(folder.parent)
            async with self.app.run_test(size=size) as pilot:
                await self.until_page(pilot, Home)
                self.app.open_run(folder)
                page = await self.until_page(pilot, Run)
                await self.until(pilot, lambda: page.scene)
                side = words(page, '#w-side-text')
                self.assertIn('cannot be compared', ' '.join(side.split()))
                self.assertIn('BestFit: placed 1 of 2 workloads', side)
                self.assertNotRegex(side + words(page), r'\d %|█|▄|least')
                await pilot.press('right', 'down', 'left')
                await pilot.press('e')
                page = await self.until_page(pilot, Details)
                await self.until(pilot, lambda: page.found)
                self.assertIn('so do not compare them', words(page, '#w-words'))

    async def test_changed_files_show_no_number(self):
        folder, output = self.dynamic_run()
        cases = next(folder.glob('production/artifacts/*/raw/cases.csv'))
        cases.write_text(cases.read_text().replace('Drain', 'Draim'))
        self.app = Workbench(output)
        async with self.app.run_test(size=(120, 34)) as pilot:
            await self.until_page(pilot, Home)
            self.app.open_run(folder)
            page = await self.until_page(pilot, Run)
            await self.until(pilot, lambda: page.problem)
            self.assertEqual(page.problem.code, 'VALIDATION_FAILED')
            await pilot.press('e')
            page = await self.until_page(pilot, Details)
            await self.until(pilot, lambda: page.found)
            self.assertIn('were changed or are missing', words(page, '#w-words'))
            self.assertNotIn('Averages of all cases', words(page, '#w-words'))

    async def test_only_a_finished_experiment_can_be_checked_again(self):
        async with self.app.run_test() as pilot:
            await self.until_page(pilot, Home)
            with patch.object(self.app, 'start_job') as start:
                for data in (None, {'profile': 'stress', 'status': 'failed', 'exit_code': 1, 'output_directory': '/x'}):
                    self.app.validate(data)
                    self.assertEqual(self.app.state_line()[1], 'warm')
                self.app.job = 'build'
                self.app.validate({'profile': 'stress', 'status': 'complete', 'exit_code': 0, 'validation': 'PASS', 'output_directory': '/x'})
                self.app.job = None
            start.assert_not_called()

    async def test_a_job_has_a_page_with_its_log_and_its_end(self):
        log = self.root/'setup.log'
        log.write_text('Downloading\n')
        async with self.app.run_test(size=(80, 24)) as pilot:
            await self.until_page(pilot, Home)
            with patch.object(self.app, 'start_job'):
                self.app.start('test')
                page = await self.until_page(pilot, Job)
            self.app.job, self.app.log_path = 'test', log
            page.look()
            self.assertIn('Downloading', words(page, '#w-words'))
            await pilot.press('q')
            self.assertIn('Stop this job', (await self.until_page(pilot, Ask)).words[0])
            await pilot.press('escape')
            self.app.job = None
            self.app.job_ended('test', {'action': 'test', 'status': 'failed', 'exit_code': 1, 'error': 'Build/check failed: 1 test'}, None)
            self.assertFalse(page.live)
            self.assertIn('Build/check failed', words(page))

    async def test_a_run_that_works_goes_on_when_somebody_leaves(self):
        folder, output = self.dynamic_run()
        path = folder/'runner.json'
        ended = json.loads(path.read_text())
        self.app = Workbench(output)
        working = {**ended, 'state': 'running', 'status': 'production', 'exit_code': None, 'output_directory': str(folder), 'finished_at': None}
        with patch.object(self.app, 'stop_run') as stop, patch('lattora_runs.read', return_value=working):
            async with self.app.run_test(size=(120, 34)) as pilot:
                await self.until_page(pilot, Home)
                self.app.open_run(folder)
                page = await self.until_page(pilot, Run)
                self.assertTrue(page.live)
                self.assertTrue(page.plan)
                await pilot.press('ctrl+c')
                await self.until_page(pilot, Ask)
                await pilot.press('enter')
                stop.assert_not_called()
                await pilot.press('ctrl+c')
                await self.until_page(pilot, Ask)
                await pilot.press('right', 'enter')
                await self.until(pilot, lambda: stop.called)
                await pilot.press('q')
                self.assertIn('goes on without this window', (await self.until_page(pilot, Ask)).words[1])
                await pilot.press('right', 'enter')
                await self.until(pilot, lambda: self.app.return_code is not None)
            self.assertEqual(stop.call_count, 1)

    async def test_a_log_follows_its_end_until_somebody_reads_it(self):
        path = self.root/'console.log'
        path.write_text('\n'.join(map(str, range(200))))
        async with self.app.run_test(size=(80, 24)) as pilot:
            await self.until_page(pilot, Home)
            self.app.push_screen(Log('Log', path, live=True))
            page = await self.until_page(pilot, Log)
            await self.until(pilot, lambda: page.paper.scroll_offset.y and page.paper.scroll_offset.y == page.paper.max_scroll_y)
            await pilot.press('pageup')
            place = page.paper.scroll_offset.y
            path.write_text('\n'.join(map(str, range(300))))
            page.look()
            await self.until(pilot, lambda: page.paper.max_scroll_y > 250)
            self.assertEqual(page.paper.scroll_offset.y, place)
            await pilot.press('end')
            await self.until(pilot, lambda: page.paper.scroll_offset.y == page.paper.max_scroll_y)


if __name__ == '__main__':
    unittest.main()
