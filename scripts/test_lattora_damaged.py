"""Records in which somebody has changed any value to anything: no page may end the app, and no healthy run beside them may disappear."""
from argparse import ArgumentParser, Namespace
import hashlib
import io
import json
import os
from pathlib import Path
import random
import shutil
import signal
import unittest

from lattora_cases import Scene, waiting
from lattora_details import Details
from lattora_names import results_table
from lattora_pages import Home, Runs
import lattora_placement
from lattora_run_page import Run
import lattora_runs as runs
from lattora_shell import Shell
from lattora_workbench import Workbench
import test_lattora_app

DAMAGES, SEED = (int(os.environ.get(name, usual)) for name, usual in (('LATTORA_TEST_DAMAGES', 16), ('LATTORA_TEST_SEED', 1)))       # Others for a longer search.
OTHERS = ([], {}, ['x'], [[1], {}], {'a': 1}, 17, 0, -1, 2.5, 1e300, 10 ** 30, True, None, '', 'x', '\x1b[31m\x07', '\x00', '9' * 5000, 'long ' * 40000, list(range(3000)))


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


class DamagedTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp, until_page_of = test_lattora_app.ScreenTests.asyncSetUp, test_lattora_app.ScreenTests.until_page_of

    def made(self, kind):
        """(the folder of a real finished run, its record)."""
        if kind == 'dynamic':
            folder = test_lattora_app.ScreenTests.dynamic_run(self)[0]
        else:
            more = {'overcommit': {'cpu': 1.5}, 'workload': {'utilization': .4, 'release_seconds': 0.0}} if kind == 'shared' else {}
            folder = test_lattora_app.ScreenTests.scenario_run(self, {(0, 'FirstFit'): [0, 0], (0, 'BestFit'): [1, 1]}, **more)
        output = self.root/kind
        output.mkdir()
        shutil.move(folder, output/folder.name)
        folder = output/folder.name
        text = (folder/'runner.json').read_text().replace(str(folder.name), folder.name)
        record = json.loads(text)
        run = next(path.parent for path in folder.rglob('run.json'))
        record['run_directory'] = str(run)
        (folder/'runner.json').write_text(json.dumps(record))
        self.assertIsNone(Scene(runs.read(folder)).problem, 'the run itself is healthy')
        return folder, record

    async def rest(self, pilot):
        """Until no thread of the app works and everything is drawn."""
        await self.until(pilot, lambda: all(worker.is_finished for worker in self.app.workers))
        await pilot.pause()

    async def visit(self, folder, records):
        """Every page that shows runs, with one damaged record after the other beside a healthy run."""
        healthy = folder.parent/('healthy-' + folder.name)
        shutil.copytree(folder, healthy)
        record = json.loads((healthy/'runner.json').read_text())
        (healthy/'runner.json').write_text(json.dumps({**record, 'run_directory': record['run_directory'].replace(str(folder), str(healthy)), 'started_at': '2020-01-01T00:00:00+00:00'}))
        self.app = app = Workbench(folder.parent)
        app.motion = False
        async with app.run_test(size=(100, 30)) as pilot:
            home = await self.until_page_of(app, pilot, Home)
            for change, said in records:
                change()
                try:
                    await self.look(pilot, home, folder, healthy)
                except Exception as error:
                    raise AssertionError(said) from (app._exception or error)

    async def look(self, pilot, home, folder, healthy):
        app = self.app
        home.load()
        await self.rest(pilot)
        self.assertIn(str(healthy), [value for *_, value in home.query_one('#w-recent').items])
        self.assertEqual(bool(home.scene), 'dynamic' not in folder.name, 'the healthy run is not shown')           # A day has no picture there.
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
                yield (lambda: (folder/'runner.json').write_text(json.dumps(found))), f'{kind}: {said}'
        await self.visit(folder, records())

    async def test_any_value_of_a_scenario(self):
        await self.any_value('scenario')

    async def test_any_value_of_a_scenario_with_overcommit(self):
        await self.any_value('shared')

    async def test_any_value_of_a_day(self):
        await self.any_value('dynamic')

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
            path.write_text(json.dumps(found))
            manifest['files']['scenarios/replication-0.json'] = hashlib.sha256(path.read_bytes()).hexdigest()
            (path.parents[1]/'run.json').write_text(json.dumps(manifest))
        await self.visit(folder, [((lambda found=found: change(found)), said) for found, said in (damage(whole, chance) for _ in range(DAMAGES))])

    def test_no_number_takes_all_time_or_memory(self):
        """Python can count to any number, so an error does not end a loop: whatever takes a length from a file has to look at it first."""
        def late(*_):
            raise TimeoutError
        self.addCleanup(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, late))
        for kind in ('scenario', 'shared', 'dynamic'):
            folder, record = self.made(kind)
            for way in places(record):
                found = json.loads(json.dumps(record))
                inside = found
                for key in way[:-1]:
                    inside = inside[key]
                if type(inside[way[-1]]) is not int:
                    continue
                inside[way[-1]] = 10 ** 30
                (folder/'runner.json').write_text(json.dumps(found))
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

    def test_the_command_line_lists_them_and_says_what_is_wrong(self):
        folder, record = self.made('scenario')
        chance = random.Random(f'list {SEED}')
        for found, said in (({**record, 'status': []}, 'status'), ({**record, 'resolved_config': 17}, 'resolved_config'), *(damage(record, chance) for _ in range(4 * DAMAGES))):
            (folder/'runner.json').write_text(json.dumps(found))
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
