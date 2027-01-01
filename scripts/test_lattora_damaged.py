"""Records in which somebody has changed any value to anything: no page may end the app, and no healthy run beside them may disappear."""
from argparse import ArgumentParser, Namespace
from contextlib import redirect_stderr, redirect_stdout
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import random
import shutil
import signal
import unittest
from unittest.mock import patch

from textual.widgets import Static

import lattora
from lattora_cases import Scene, waiting
from lattora_computer import Computer
from lattora_details import Details
import lattora_json
from lattora_names import results_table
from lattora_page import Log
import lattora_pages
from lattora_pages import Home, New, Runs
import lattora_placement
from lattora_run_page import Run
import lattora_runs as runs
from lattora_shell import Shell
from lattora_settings import Settings
from lattora_widgets import Lattice, Progress, Words
from lattora_workbench import Workbench
import test_lattora_app
import test_tuning_runner
import tuning_record

DAMAGES, SEED = (int(os.environ.get(name, usual)) for name, usual in (('LATTORA_TEST_DAMAGES', 16), ('LATTORA_TEST_SEED', 1)))       # Others for a longer search.
OTHERS = ([], {}, ['x'], [[1], {}], {'a': 1}, 17, 0, -1, 2.5, 1e300, 10 ** 30, True, None, '', 'x', '\x1b[31m\x07', '\x00', '9' * 5000, 'long ' * 40000, list(range(3000)))


NUMBERS = 0, -1, 1e309, float('nan'), 0.5, 10 ** 30


def deep(levels=400):
    found = []
    for _ in range(levels):
        found = [found]
    return found


def places(value, path=()):
    """The way to every value, at any depth."""
    for key, inside in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
        yield (*path, key)
        yield from places(inside, (*path, key))


def damage(record, chance):
    """(a copy with one other value, what was changed)."""
    found, ways = json.loads(json.dumps(record)), list(places(record))
    way = chance.choice([one for one in ways if len(one) == 1] if chance.random() < .4 else ways)       # Else the long lists of a record take nearly all.
    inside = found
    for key in way[:-1]:
        inside = inside[key]
    inside[way[-1]] = other = chance.choice((*OTHERS, deep()))
    return found, f'{way} = {str(other)[:40]!r}'


def spoiled(path, chance):
    """(another text for this file, with one other value; what was changed)."""
    text = path.read_text()
    if path.suffix == '.json':
        found, ways = json.loads(text), [way for way in places(json.loads(text)) if way[0] != 'files']
        way = inside = chance.choice(ways)
        inside = found
        for key in way[:-1]:
            inside = inside[key]
        inside[way[-1]] = other = chance.choice((*NUMBERS, *NUMBERS, *OTHERS))
        return json.dumps(found), f'{path.name} {way} = {str(other)[:40]!r}'
    rows = [line.split(',') for line in text.splitlines()]
    row, column, other = chance.randrange(min(1, len(rows) - 1), len(rows)), chance.randrange(len(rows[0])), chance.choice((*map(str, NUMBERS), '', 'x', '\x00'))
    rows[row][column] = other
    return '\n'.join(map(','.join, rows)) + '\n', f'{path.name} line {row + 1}, {rows[0][column]} = {other!r}'


def text_of(record):
    """runner.json with this content. That of a tuning run gets a hash that fits, else every damage would only be found by its hash."""
    record = dict(record)
    if tuning_record.SEAL in record:
        tuning_record.seal(record)
    return json.dumps(record)


class DamagedTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp, until_page_of = test_lattora_app.ScreenTests.asyncSetUp, test_lattora_app.ScreenTests.until_page_of

    def made(self, kind):
        """(the folder of a real finished run, its record)."""
        if kind == 'dynamic':
            folder = test_lattora_app.ScreenTests.dynamic_run(self)[0]
        elif kind == 'tuning':
            folder = test_tuning_runner.make(self.root/'made', score=test_tuning_runner.level(HO4=.8, FirstFit=2.))[1]
        elif kind.startswith('overloaded'):
            folder = test_lattora_app.ScreenTests.scenario_run(self, {(0, 'FirstFit'): [0, 1], (0, 'Given'): [0, 0]}, [{'label': name, 'pes': 8, 'mips_per_pe': 2000} for name in ('db', 'web')],
                                                               algorithms=['FirstFit', 'Given'], placement={'file': 'now.csv', 'cpu_overload': 2}, overcommit={'cpu': 2}, workload={'utilization': .8, 'release_seconds': 0.0})
        else:
            more = {'overcommit': {'cpu': 1.5}, 'workload': {'utilization': .4, 'release_seconds': 0.0}} if kind.startswith('shared') else {}
            folder = test_lattora_app.ScreenTests.scenario_run(self, {(0, 'FirstFit'): [0, 0], (0, 'BestFit'): [1, 1]}, **more)
        output = self.root/kind
        output.mkdir()
        old, folder = folder, Path(shutil.move(folder, output/folder.name))
        text = (folder/'runner.json').read_text().replace(str(old), str(folder))
        record = json.loads(text)
        run = next(path.parent for path in sorted(folder.rglob('run.json')))
        record['run_directory'] = str(run)          # In a tuning run, that of the first part.
        (folder/'runner.json').write_text(text_of(record))
        self.assertIsNone(Scene(runs.read(folder)).problem, 'the run itself is healthy')
        self.whole = record
        return folder, self.impossible(folder, record) if 'cannot' in kind else record

    def impossible(self, folder, record):
        """The same run, but its VMs were proven not to fit."""
        config = json.loads(json.dumps(record['resolved_config']))
        config['hosts'] = [{**config['hosts'][0], 'pes': 2, 'count': 1}]        # Only the cores are too few.
        record = {**record, 'resolved_config': config, 'status': 'failed', 'exit_code': 1, 'validation': 'NOT_RUN', 'error': 'x', 'error_code': 'INFEASIBLE',
                  **({'your_placement': 'Your placement (Given) overloads 1 of 1 hosts: ...'} if 'placement' in config else {})}
        (folder/'runner.json').write_text(json.dumps(record))
        self.assertIn('Your placement' if 'placement' in config else 'overcommit', runs.problem(runs.read(folder)).fix, 'the help comes from the configuration')
        return record

    async def rest(self, pilot):
        """Until no thread of the app works and everything is drawn."""
        await self.until(pilot, lambda: all(worker.is_finished for worker in self.app.workers))
        await pilot.pause()

    async def visit(self, folder, records):
        """Every page that shows runs, with one damaged record after the other beside a healthy run."""
        healthy = folder.parent/('healthy-' + folder.name)
        shutil.copytree(folder, healthy)
        record = self.whole
        (healthy/'runner.json').write_text(text_of(json.loads(json.dumps({**record, 'started_at': '2020-01-01T00:00:00+00:00'}).replace(str(folder), str(healthy)))))
        self.app = app = Workbench(folder.parent)
        app.motion = False
        async with app.run_test(size=(100, 30)) as pilot:
            home = await self.until_page_of(app, pilot, Home)
            for number, (change, said) in enumerate(records):
                change()
                try:
                    size, slim = (((100, 30), (60, 18))[::1 if number % 2 else -1])
                    await pilot.resize_terminal(*size)
                    await self.look(pilot, home, folder, healthy, slim)
                except Exception as error:
                    raise AssertionError(said) from (app._exception or error)

    async def look(self, pilot, home, folder, healthy, other):
        """Every page draws this run, and its own page and the details also in the other size."""
        app = self.app
        home.load()
        await self.rest(pilot)
        self.assertIn(str(healthy), [value for *_, value in home.query_one('#w-recent').items])
        self.assertEqual(bool(home.scene), not folder.name.startswith(('dynamic', 'tuning')), 'the healthy run is not shown')           # These have no picture there.
        if runs.read(folder):
            app.open_page(Runs())
            page = await self.until_page_of(app, pilot, Runs)
            await self.until(pilot, lambda: len(page.query_one('#w-list').items) == 2)
            shown = page.query_one('#w-list')
            shown.at = [value for *_, value in shown.items].index(str(folder))
            page.preview(str(folder))
            await self.rest(pilot)
            app.open_run(folder)
            page = await self.until_page_of(app, pilot, Run)
            await self.rest(pilot)
            for act in (page.action_resource, lambda: page.action_turn(1), lambda: page.action_workload(1), lambda: page.action_host(-1), page.action_evidence):      # The keys m, right, down, comma and e.
                act()
                await pilot.pause()
            if not page.live:
                page = await self.until_page_of(app, pilot, Details)
                await self.rest(pilot)
                page.action_record()
                await pilot.pause()
                await pilot.resize_terminal(*other)
                await pilot.pause()
                app.pop_screen()
                await self.until_page_of(app, pilot, Run)
                await pilot.pause()
        app.go_home()
        await self.until_page_of(app, pilot, Home)
        self.assertIsNone(app._exception)

    async def until(self, pilot, ready):
        """The one of the other tests, but it ends when the app does."""
        await test_lattora_app.ScreenTests.until(self, pilot, lambda: self.app._exception or ready())
        if self.app._exception:
            raise self.app._exception

    async def any_value(self, kind):
        folder, record = self.made(kind)
        chance = random.Random(f'{kind} {SEED}')

        def records():
            for change in ({'status': []}, {'resolved_config': 17}, {'exit_code': 'x'}, {'arguments': [5]}, {'status': None}):
                yield (lambda: (folder/'runner.json').write_text(json.dumps({**record, **change}))), str(change)
            for _ in range(DAMAGES):
                found, said = damage(record, chance)
                yield (lambda: (folder/'runner.json').write_text(text_of(found))), f'{kind}: {said}'
        await self.visit(folder, records())

    async def test_any_value_of_a_scenario(self):
        await self.any_value('scenario')

    async def test_any_value_of_a_scenario_with_overcommit(self):
        await self.any_value('shared')

    async def test_any_value_of_a_scenario_that_cannot_fit(self):
        await self.any_value('shared that cannot fit')

    async def test_any_value_of_an_overloaded_placement(self):
        await self.any_value('overloaded')

    async def test_any_value_of_an_overloaded_placement_that_cannot_fit(self):
        await self.any_value('overloaded that cannot fit')

    async def test_any_value_of_a_day(self):
        await self.any_value('dynamic')

    async def test_any_value_of_a_tuning_run(self):
        await self.any_value('tuning')

    def own_files(self, folder, kind):
        """The answer of a tuning run comes from its own files, so they are damaged as often as those of a part."""
        return [folder/name for name in test_tuning_runner.runner.FILES] * 4 if kind == 'tuning' else []

    async def any_file(self, kind):
        """The other files of a run, also with a hash that fits, as if somebody had made the whole folder; and the same for a run that failed."""
        folder, record = self.made(kind)
        run = Path(record['run_directory'])
        if not (run/'progress.json').exists():
            (run/'progress.json').write_text(json.dumps({'expected_cases': 2, 'successful_cases': 2, 'expected_evaluations': 4, 'completed_evaluations': 4, 'current_case': None}))
        files = [*self.own_files(folder, kind), *(path for path in sorted(run.rglob('*')) if path.suffix in ('.csv', '.json'))]
        usual, chance = {path: path.read_text() for path in (*files, folder/'runner.json')}, random.Random(f'{kind} files {SEED}')
        failed = {**record, 'status': 'failed', 'exit_code': 1, 'validation': 'NOT_RUN', 'error': 'x'}

        def write(record, path, text, fits):
            for other, whole in usual.items():
                other.write_text(whole)
            (folder/'runner.json').write_text(text_of(record))
            path.write_text(text)
            name, manifest = str(path.relative_to(folder)), json.loads(usual[run/'run.json'])
            name = str(path.relative_to(run)) if path.is_relative_to(run) else name
            if fits and name in record.get('files', ()):
                (folder/'runner.json').write_text(text_of({**record, 'files': {**record['files'], name: hashlib.sha256(path.read_bytes()).hexdigest()}}))
            elif fits and name in manifest['files']:
                manifest['files'][name] = hashlib.sha256(path.read_bytes()).hexdigest()
                (run/'run.json').write_text(json.dumps(manifest))

        def changes():
            hosts = record['resolved_config']['hosts']
            for change in ({'successful_cases': 1e309, 'completed_cases': 1e309, 'expected_cases': 3}, {'completed_cases': 5, 'successful_cases': 5, 'expected_cases': 3}):
                yield (lambda: write(failed, run/'progress.json', json.dumps(change), False)), str(change)
            for value in (0, -1, 1e309):
                yield (lambda: write({**failed, 'resolved_config': {**record['resolved_config'], 'hosts': [{**hosts[0], 'ram_mib': value}]}}, run/'progress.json', '{}', False)), f'a failed run, ram_mib = {value}'
            for number in range(DAMAGES):
                path = chance.choice(files)
                text, said = spoiled(path, chance)
                yield (lambda: write(failed if number % 4 == 3 else record, path, text, number % 4 != 2)), f'{kind}: {said}, {number % 4}'
        await self.visit(folder, changes())

    async def test_any_value_in_the_other_files_of_a_scenario(self):
        await self.any_file('shared')

    async def test_any_value_in_the_other_files_of_an_overloaded_placement(self):
        await self.any_file('overloaded')

    async def test_any_value_in_the_other_files_of_a_day(self):
        await self.any_file('dynamic')

    async def test_any_value_in_the_other_files_of_a_tuning_run(self):
        await self.any_file('tuning')

    async def test_every_page_in_any_size_of_the_window(self):
        """Also in one that is too small for a word: nothing is wrong with the run then, and the same page is there again when the window is large again."""
        chance = random.Random(f'windows {SEED}')
        for kind in ('shared', 'dynamic', 'overloaded', 'tuning'):
            folder = self.made(kind)[0]
            self.app = app = Workbench(folder.parent)
            app.motion = False
            async with app.run_test(size=(100, 30)) as pilot:
                home = await self.until_page_of(app, pilot, Home)
                await self.rest(pilot)
                pages = Runs, New, Computer, lambda: Run(runs.read(folder)), lambda: Details(runs.read(folder)), lambda: Settings('stress', 'micro'), lambda: Log('Log', folder/'runner.json')
                for make in (None, *(pages if kind == 'shared' else pages[3:5])):
                    page = make() if make else home
                    if make:
                        app.open_page(page)
                    await self.until_page_of(app, pilot, type(page))
                    await self.rest(pilot)
                    others = [(chance.randint(1, most), chance.randint(1, most // 3)) for most in (160, 30) * (DAMAGES // 8)]
                    for size in ((6, 20), *others, (1, 1), (100, 30)):
                        await pilot.resize_terminal(*size)
                        await self.rest(pilot)
                        if isinstance(page, Run):
                            page.action_turn(1)
                            page.action_resource()
                            await pilot.pause()
                        with self.subTest(page=type(page).__name__, size=size, kind=kind):
                            self.assertIsNone(app._exception)
                            self.assertIsNone(page.failed)
                            if isinstance(page, Run):
                                self.assertIsNone(page.problem)
                    if isinstance(page, Run):
                        self.assertTrue(page.query_one('#w-body').display and page.query_one('#w-over' if kind == 'tuning' else Lattice).display)
                self.assertIsNone(app._exception)

    async def test_what_cannot_be_drawn_is_no_damage_and_is_tried_again(self):
        """An error in a method of the page, and one while a part of it is painted."""
        folder = self.made('shared')[0]
        self.app = app = Workbench(folder.parent)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.until_page_of(app, pilot, Home)
            app.open_run(folder)
            page = await self.until_page_of(app, pilot, Run)
            await self.rest(pilot)
            for owner, name in ((Run, 'draw_side'), (Lattice, 'paint'), (Words, 'render'), (Static, 'get_content_height')):
                for size, key in (((90, 28), None), ((100, 30), 'z'), ((60, 18), 'right'), ((90, 30), 'comma')):
                    with self.subTest(name=name, size=size, key=key):
                        with patch.object(owner, name, side_effect=ZeroDivisionError('division by zero')):
                            await pilot.resize_terminal(*size)
                            await self.until(pilot, lambda: page.failed)
                            await pilot.pause()
                            self.assertIs(app.screen, page)
                            if owner in (Run, Lattice):
                                self.assertIn('This page could not be drawn', test_lattora_app.words(page, '#w-title'))
                                self.assertNotIn('changed', test_lattora_app.words(page))
                                self.assertFalse(page.query_one('#w-body').display)
                        await (pilot.press(key) if key else pilot.resize_terminal(100, 31))
                        await self.until(pilot, lambda: not page.failed)
                        await pilot.pause()
                        self.assertTrue(page.query_one('#w-body').display)
                        self.assertIsNone(page.problem)
                        self.assertIn('Fit uses 1 of 4 hosts', test_lattora_app.words(page, '#w-title'))
                        self.assertNotIn('could not', test_lattora_app.words(page))

    async def test_a_part_whose_width_cannot_be_measured_does_not_end_the_app(self):
        """The width of the line at the top is measured before anything is drawn."""
        folder = self.made('shared')[0]
        self.app = app = Workbench(folder.parent)
        app.motion = False
        async with app.run_test(size=(100, 30)) as pilot:
            home = await self.until_page_of(app, pilot, Home)
            for make in (None, Runs, lambda: Run(runs.read(folder))):
                page = make() if make else home
                if make:
                    app.open_page(page)
                await self.until_page_of(app, pilot, type(page))
                await self.rest(pilot)
                with self.subTest(page=type(page).__name__), patch.object(Static, 'get_content_width', side_effect=ZeroDivisionError('division by zero')) as measured:
                    await pilot.resize_terminal(90, 28)
                    await self.until(pilot, lambda: measured.called)
                    await self.rest(pilot)
                    self.assertIsNone(app._exception)
                    self.assertIs(app.screen, page)
                await pilot.resize_terminal(100, 30)
                await self.rest(pilot)
                self.assertIsNone(page.failed)
                self.assertEqual(page.query('.state').first().size.width, len(app.state_line()[0]))

    async def test_a_run_of_the_list_that_cannot_be_drawn_is_read_once(self):
        """Drawing it again must not read it again, else the app is busy for ever. The next run on the list is drawn."""
        folder = self.made('shared')[0]
        other = shutil.copytree(folder, folder.parent/'other')
        (other/'runner.json').write_text((folder/'runner.json').read_text().replace(str(folder), str(other)))
        self.app = app = Workbench(folder.parent)
        app.motion = False
        read, headline = [], lattora_pages.headline

        def reading(data):
            read.append(data['output_directory'])
            return Scene(data)

        def broken(scene, *more):
            if scene.folder == folder:
                raise ZeroDivisionError('division by zero')
            return headline(scene, *more)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.until_page_of(app, pilot, Home)
            with patch.object(lattora_pages, 'Scene', reading), patch.object(lattora_pages, 'headline', broken):
                app.open_page(Runs())
                page = await self.until_page_of(app, pilot, Runs)
                await self.until(pilot, lambda: len(page.query_one('#w-list').items) == 2)
                shown = page.query_one('#w-list')
                places = [value for *_, value in shown.items]
                for _ in range(2):
                    shown.at = places.index(str(folder))
                    page.preview(str(folder))
                    await self.until(pilot, lambda: page.failed)
                    await self.rest(pilot)
                    before = len(read)
                    for act in (lambda: pilot.press('z'), lambda: pilot.resize_terminal(90, 30), lambda: pilot.resize_terminal(100, 30), lambda: pilot.pause(.5)):
                        await act()
                        await self.rest(pilot)
                    self.assertEqual(len(read), before)
                    self.assertIn('This run could not be drawn', test_lattora_app.words(page, '#w-title'))
                    shown.at = places.index(str(other))
                    page.preview(str(other))
                    await self.until(pilot, lambda: read[-1] == str(other) and not page.failed)
                    await self.rest(pilot)
                    self.assertIn('Fit', test_lattora_app.words(page, '#w-title'))

    async def test_any_value_while_a_run_works(self):
        """The bar and the curve get only what can be drawn. What was there before stays."""
        folder = self.root/'results'/'stress-1'
        part = folder/'production/artifacts/stress-1'
        (part/'raw').mkdir(parents=True)
        (folder/'runner.json').write_text(json.dumps({'profile': 'stress', 'status': 'production', 'exit_code': None, 'output_directory': str(folder), 'started_at': '2026-01-01T00:00:00+00:00',
                                                      'host': platform.node(), 'effective_config': {'hosts': 10, 'vms': 50}}))
        locks = [(folder/name).open('ab') for name in ('runner.lock', 'run.lock')]
        for lock in locks:
            self.addCleanup(lock.close)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        good = {'expected_cases': 4, 'successful_cases': 2, 'expected_evaluations': 200, 'completed_evaluations': 60,
                'current_case': {'phase': 'x', 'scenario': 's', 'replication': 0, 'algorithm': 'HO', 'evaluation': 3, 'computing_evaluation': 5, 'population': 5, 'iterations': 6}}
        table, chance = part/'raw/evaluations.csv', random.Random(f'working {SEED}')
        table.write_text('scenario,replication,algorithm,evaluation,best_power_w\ns,0,HO,1,900\ns,0,HO,2,800\n')
        self.app = app = Workbench(folder.parent)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.until_page_of(app, pilot, Home)
            (part/'progress.json').write_text(json.dumps(good))
            app.open_run(folder)
            page = await self.until_page_of(app, pilot, Run)
            await self.until(pilot, lambda: page.query_one(Progress).share is not None)
            bar, curve = page.query_one(Progress), page.query_one('#w-curve')
            self.assertTrue(page.live and curve.display)
            for number in range(2 * DAMAGES):
                (part/'progress.json').write_text(json.dumps(good))
                said, bad = '', chance.choice(NUMBERS)
                if number % 2:
                    text, said = spoiled(part/'progress.json', chance)
                    (part/'progress.json').write_text(text)
                else:
                    with table.open('a') as file:
                        file.write(f's,0,HO,{chance.choice((bad, number + 3))},{bad}\n')
                await pilot.resize_terminal(*((100, 30), (60, 18), (140, 40))[number % 3])
                page.follow()
                await pilot.pause()
                with self.subTest(said or f'{bad} in the table'):
                    self.assertIsNone(app._exception)
                    self.assertIsNone(page.failed)
                    self.assertTrue(0 <= bar.share <= 1, bar.share)
                    self.assertTrue(all(0 <= value <= 900 for _, value in curve.values), curve.values)

    async def test_a_record_that_is_too_deep_or_no_record_at_all(self):
        folder, record = self.made('scenario')
        texts = '[' * 100000, '', '{', '[]', 'null', '{"profile": []}', '{"profile": {}}', json.dumps({**record, 'resolved_config': 0})[:-2] + '[' * 5000, '{"profile": "scenario"}', '\x00'
        await self.visit(folder, [((lambda text=text: (folder/'runner.json').write_text(text)), text[:20]) for text in texts])

    async def test_any_value_of_the_sizes_that_the_engine_wrote(self):
        """Its hash fits, as if somebody had made the whole folder."""
        folder, record = self.made('shared')
        path = next(folder.rglob('scenarios/replication-0.json'))
        whole, manifest, chance = json.loads(path.read_text()), json.loads((path.parents[1]/'run.json').read_text()), random.Random(f'sizes {SEED}')

        def change(found):
            path.write_text(text_of(found))
            manifest['files']['scenarios/replication-0.json'] = hashlib.sha256(path.read_bytes()).hexdigest()
            (path.parents[1]/'run.json').write_text(json.dumps(manifest))
        await self.visit(folder, [((lambda found=found: change(found)), said) for found, said in (damage(whole, chance) for _ in range(DAMAGES))])

    def test_no_number_takes_all_time_or_memory(self):
        """Python can count to any number, so an error does not end a loop: whatever takes a length from a file has to look at it first."""
        def late(*_):
            raise TimeoutError
        self.addCleanup(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, late))
        for kind in ('scenario', 'shared', 'dynamic', 'scenario that cannot fit', 'shared that cannot fit', 'overloaded', 'tuning'):
            folder, record = self.made(kind)
            for way in places(record):
                found = json.loads(json.dumps(record))
                inside = found
                for key in way[:-1]:
                    inside = inside[key]
                if type(inside[way[-1]]) is not int:
                    continue
                inside[way[-1]] = 10 ** 30
                (folder/'runner.json').write_text(text_of(found))
                with self.subTest(kind=kind, way=way):
                    signal.setitimer(signal.ITIMER_REAL, 20)
                    try:
                        data = runs.read(folder)
                        Scene(data)
                        for act in (lambda: runs.repeat(data), lambda: runs.row(data), lambda: runs.problem(data), lambda: waiting(data['resolved_config']), lambda: lattora_placement.answer(lattora_placement.add_options(ArgumentParser()).parse_args([str(folder)]))):
                            try:
                                act()
                            except TimeoutError:
                                raise
                            except (Exception, SystemExit):
                                pass
                    except TimeoutError:
                        self.fail('it takes too long')
                    finally:
                        signal.setitimer(signal.ITIMER_REAL, 0)

    def test_every_command_about_a_run_says_what_is_wrong(self):
        """In text and in JSON: an answer, or an error that a person and an agent can read. Never a traceback, and never a bug of Lattora."""
        self.addCleanup(signal.signal, signal.SIGHUP, signal.getsignal(signal.SIGHUP))
        usual = {number: signal.getsignal(number) for number in lattora_json.SIGNALS}
        for kind in ('shared', 'dynamic', 'shared that cannot fit', 'overloaded', 'tuning'):
            folder, record = self.made(kind)
            run, chance = Path(record['run_directory']), random.Random(f'{kind} commands {SEED}')
            files = [*self.own_files(folder, kind), *(path for path in sorted(run.rglob('*')) if path.suffix in ('.csv', '.json'))]
            whole = {path: path.read_text() for path in (*files, folder/'runner.json')}
            config = record['resolved_config']
            changes = [(folder/'runner.json', text_of({**record, 'resolved_config': {**config, name: 7}}), f'{name} is 7') for name in ('hosts', 'algorithms', 'replanners', 'vms') if name in config]
            for number in range(DAMAGES):
                path = chance.choice(files)
                found, said = damage(record, chance)
                changes.append((folder/'runner.json', text_of(found), said) if number % 2 else (path, *spoiled(path, chance)))
            for number, (path, text, said) in enumerate(changes):
                for other, before in whole.items():
                    other.write_text(before)
                path.write_text(text)
                if path.name in record.get('files', ()) and number % 4:
                    (folder/'runner.json').write_text(text_of({**record, 'files': {**record['files'], path.name: hashlib.sha256(path.read_bytes()).hexdigest()}}))
                elif path in files and number % 4:
                    manifest = json.loads(whole[run/'run.json'])
                    if (name := str(path.relative_to(run))) in manifest['files']:
                        manifest['files'][name] = hashlib.sha256(path.read_bytes()).hexdigest()
                        (run/'run.json').write_text(json.dumps(manifest))
                for command in (['results', 'show'], ['placement'], ['compare'], ['report', '--output', str(self.root/f'report {number}')], ['explain'], ['wait', '--timeout', '0'], ['status'], ['logs'], ['results']):
                    for more in ([], ['--json']):
                        arguments = [*command, *([str(folder)] if command != ['results'] else ['--output-dir', str(folder.parent)]), *more, *(['--output-dir', str(self.root/f'out {number}{more}')] if command == ['compare'] else [])]
                        with self.subTest(said, command=command[0], more=more), redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as errors:
                            try:
                                code = lattora.main(arguments)
                            except SystemExit as stop:
                                code = stop.code
                            finally:
                                for signal_, handler in usual.items():
                                    signal.signal(signal_, handler)
                            told = out.getvalue() + errors.getvalue()
                            self.assertIn(code, (0, 1, 2, 3, 4), told[-600:])
                            self.assertNotIn('\x1b', told)
                            self.assertTrue(out.getvalue() or errors.getvalue())
                            if more:
                                found = json.loads(out.getvalue())
                                self.assertNotEqual((found.get('error') or {}).get('code'), 'INTERNAL', found)

    def test_the_command_line_lists_them_and_says_what_is_wrong(self):
        folder, record = self.made('scenario')
        chance = random.Random(f'list {SEED}')
        for found, said in (({**record, 'status': []}, 'status'), ({**record, 'resolved_config': 17}, 'resolved_config'), *(damage(record, chance) for _ in range(4 * DAMAGES))):
            (folder/'runner.json').write_text(text_of(found))
            with self.subTest(said):
                every = runs.every(folder.parent)
                self.assertTrue(all('\x1b' not in line and '\x07' not in line for line in results_table(every, 100)))
                out = test_lattora_app.Terminal()
                for data in every:
                    problem = runs.problem(data)
                    self.assertTrue(problem is None or problem.message and problem.fix)
                    runs.repeat(data)
                    runs.row(data)
                    Shell(Namespace(heap_mib=1024), out).result(data)
