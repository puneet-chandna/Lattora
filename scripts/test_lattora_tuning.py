"""A tuning run in the commands, the report and the app. The scores are made up, so no engine works."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import shutil
import signal
import tempfile
import unittest
from unittest.mock import patch

from textual.widgets import Static

import lattora
from lattora_cases import Scene
from lattora_details import Details
from lattora_follow import Following
import lattora_commands
import lattora_json
from lattora_pages import Runs
from lattora_run_page import Run
from lattora_run_text import working
import lattora_runs as runs
from lattora_widgets import Lattice
from lattora_workbench import Workbench
import run_report
from test_apart import setUpModule
import test_lattora_app
from test_tuning_runner import level, make, request, runner
import tuning_record
import tuning_text
import tuning_validator

TITLE = 'Use HO with population 4 and 25 iterations'


def lattora_says(*arguments):
    """(exit code, what is printed, errors) of one command."""
    usual = {number: signal.getsignal(number) for number in lattora_json.SIGNALS}
    with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as errors:
        try:
            code = lattora.main([str(argument) for argument in arguments])
        except SystemExit as stop:
            code = stop.code
        finally:
            for number, handler in usual.items():
                signal.signal(number, handler)
    return code, out.getvalue(), errors.getvalue()


def answered(*arguments):
    code, out, _ = lattora_says(*arguments, '--json')
    return code, json.loads(out)


class CommandTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix='tuning commands ')
        cls.addClassCleanup(folder.cleanup)
        cls.base = Path(folder.name).resolve()
        _, cls.folder, cls.data, _ = make(cls.base/'results', score=level(HO4=.8, FirstFit=2.))

    def test_the_list_has_the_run_and_none_of_its_parts(self):
        code, found = answered('results', '--output-dir', self.base/'results')
        self.assertEqual((code, [row['id'] for row in found['data']['results']]), (0, [self.folder.name]))

    def test_every_command_that_shows_a_result_starts_with_what_to_use(self):
        for command in (('results', 'show'), ('wait',), ('compare',)):
            with self.subTest(command=command):
                code, text, _ = lattora_says(*command, self.folder)
                self.assertEqual(code, 0)
                self.assertIn(TITLE + '.', text)
                self.assertIn('How sure is that?', text)
                code, found = answered(*command, self.folder)
                self.assertEqual(code, 0)
                self.assertIn(TITLE, json.dumps(found))
        code, found = answered('explain', self.folder)
        self.assertIn('The recommendation', json.dumps(found))
        self.assertIn('the choice was made with these numbers', json.dumps(found))
        self.assertIn('complete', lattora_says('status', self.folder)[1])

    def test_the_same_run_can_be_started_again(self):
        _, folder, data, _ = make(self.base/'again', options=('--populations', '4'))
        again, warning = runs.repeat(runs.read(folder))
        self.assertIsNone(warning)
        self.assertIn(' run --profile tuning ', again)
        self.assertIn(' --populations 4', again)
        self.assertIn('tuning-request.json', again)

    def test_a_part_leads_to_its_run_and_a_placement_needs_a_scenario(self):
        part = self.folder/'tuning/N10T10'
        self.assertIn(self.folder.name, lattora_says('status', part)[1])
        for path in (self.folder, part):
            code, found = answered('placement', path)
            self.assertEqual(found['error']['code'], 'NOT_SUPPORTED')
            self.assertIn('each part of this run', found['error']['fix'])

    def test_a_run_that_was_stopped_has_no_answer_in_any_command(self):
        def stop(stage, command):
            if stage == 'evaluation':
                raise runner.shared.Interrupted(signal.SIGINT)
        folder = make(self.base/'stopped', before=stop)[1]
        for command in (('results', 'show'), ('status',), ('explain',), ('compare',), ('report',), ('wait',)):
            with self.subTest(command=command):
                code, text, errors = lattora_says(*command, folder)
                self.assertNotIn('To use it', text + errors)
                self.assertRegex(text + errors, 'cancel|stopped|not complete')
        self.assertFalse(folder.with_name(folder.name + '-report').exists())

    def test_the_plan_is_shown_before_the_start_and_a_big_one_needs_a_yes(self):
        path = self.base/'mine.json'
        path.write_text(json.dumps(request()))
        arguments = '--profile', 'tuning', '--config', path, '--output-dir', self.base/'none', '--skip-build'
        code, text, _ = lattora_says('run', *arguments, '--dry-run')
        found = json.loads(text)
        self.assertEqual((code, found['planned_work']['expected_runs'], found['planned_work']['workloads_for_the_test']), (0, 7, 10))
        self.assertNotIn('expected.cases', found['effective_config'])           # Those of one part would look like those of all.
        self.assertIn('population 10, iterations 10 (default)', text)
        disk = answered('run', *arguments, '--dry-run')[1]['data']['needs']['disk_mib']
        self.assertIn(f' and {disk} MiB of disk: 10 workloads for the choice', found['summary'])
        with patch('lattora_commands.shutil.disk_usage', return_value=shutil._ntuple_diskusage(1 << 50, 0, 1 << 50)):
            code, found = answered('start', *arguments, '--set', 'optimizer.population=50', '--set', 'optimizer.iterations=1000', '--set', 'replications=100')
        self.assertEqual((code != 0, found['error']['code']), (True, 'CONFIRMATION_NEEDED'))
        self.assertIn('--yes', found['error']['fix'])
        self.assertFalse((self.base/'none').exists())

    def test_a_very_large_plan_is_asked_about_before_its_workloads_are_drawn(self):
        arguments = ('--profile', 'tuning', '--preset', 'heterogeneous-hosts', '--set', 'replications=10000', '--set', 'vms.count=9999', '--set', 'hosts.0.count=5000',
                     '--output-dir', self.base/'none', '--skip-build')
        with patch('lattora_commands.shutil.disk_usage', return_value=shutil._ntuple_diskusage(1 << 50, 0, 1 << 50)), patch.object(runner.scenario, 'generated_inputs', side_effect=runner.scenario.generated_inputs) as drawn:
            code, found = answered('start', *arguments)
            self.assertEqual((code, found['error']['code']), (2, 'CONFIRMATION_NEEDED'))
            code, found = answered('run', *arguments, '--dry-run')
            self.assertEqual((code, found['data']['feasible'], found['data']['work']['workloads_for_the_choice']), (0, 'unknown', 10000))
            code, text, _ = lattora_says('run', *arguments, '--dry-run')
            self.assertRegex(json.loads(text)['summary'], '193,663 MiB of disk')
        self.assertLess(drawn.call_count, 10)
        self.assertFalse((self.base/'none').exists())

    def test_wrong_options_are_refused_before_the_start(self):
        for arguments, words in ((('--profile', 'scenario', '--preset', 'heterogeneous-hosts', '--populations', '4'), 'requires --profile tuning'),
                                 (('--profile', 'tuning'), 'exactly one of --config or --preset'), (('--profile', 'tuning', '--preset', 'heterogeneous-hosts'), 'replications=30'),
                                 (('--profile', 'tuning', '--preset', 'heterogeneous-hosts', '--set', 'replications=10', '--populations', '4,x'), 'numbers with commas')):
            code, text, errors = lattora_says('run', *arguments)
            self.assertEqual(code, 2)
            self.assertIn(words, errors)

    def test_no_single_value_of_the_record_can_change_what_is_said(self):
        """Each value of runner.json is changed once. A command then either refuses the run or says what it said before. If somebody also makes the hash again, what follows from the other
        files is still compared. What only this file knows can then change: times, settings of the command and what it says about earlier runs."""
        def leaves(value, path=()):
            entries = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
            found = [leaf for key, entry in entries for leaf in leaves(entry, (*path, key))]
            return found or [path]

        def other(value):
            return not value if isinstance(value, bool) else value + 90001 if isinstance(value, int) else value * 7 + 1 if isinstance(value, float) else 'x' if value is None else value + 'x' if isinstance(
                value, str) else ['x'] if isinstance(value, list) else {'x': 1}

        def said():
            data = runs.read(folder)
            if data is None:            # No run of Lattora any more.
                return None
            try:
                found = runs.result(data)
                return json.dumps([found.get('answer'), {key: value for key, value in found.items() if key not in ('run', 'answer')}, runs.build_result_summary(data)['overview']]), lattora_commands.show_text(data, {**found, 'repeat': 'x', 'no_repeat_because': None})
            except runs.Failure as error:
                self.assertIn(error.code, ('VALIDATION_FAILED', 'RUN_MOVED'))
                return None
        folder = self.base/'changed values'/self.folder.name
        shutil.copytree(self.folder, folder)
        path = folder/'runner.json'
        good = json.loads(path.read_text().replace(str(self.folder), str(folder)))
        tuning_record.seal(good)
        path.write_text(json.dumps(good))
        first, shown = said(), set()
        self.assertIsNotNone(first)
        one_part = [leaf for leaf in leaves(good) if leaf[0] not in ('parts', 'invocation') or leaf[1] in (0, 'arguments')]        # The parts are all alike.
        self.assertGreater(len(one_part), 150)
        for leaf in one_part:
            for sealed in (False, True):
                changed = json.loads(json.dumps(good))
                inner = changed
                for key in leaf[:-1]:
                    inner = inner[key]
                inner[leaf[-1]] = other(inner[leaf[-1]])
                if sealed and leaf != (tuning_record.SEAL,):
                    tuning_record.seal(changed)
                path.write_text(json.dumps(changed))
                found = said()
                with self.subTest(leaf=leaf, sealed=sealed):
                    if not sealed and leaf != ('status',):
                        self.assertIsNone(found)
                    elif found not in (None, first):
                        shown.add(leaf[-1] if leaf[0] == 'parts' else leaf[0])
        self.assertLessEqual(shown, {'status', 'started_at', 'finished_at', 'arguments', 'changes', 'tested_before', 'same_experiment_as', 'not_checked', *tuning_record.MEASURED})
        changed = {**good, 'status': 'completex'}
        path.write_text(json.dumps(changed))
        self.assertNotIn('answer', runs.result(runs.read(folder)))          # A run that does not say it is complete has no answer.

    def test_a_copied_run_names_the_folder_of_the_whole_run(self):
        copy = self.base/'copied'/self.folder.name
        shutil.copytree(self.folder, copy)
        said = f'This run was made in {self.folder} and then moved or copied.'
        logs = '--output-dir', self.base/'logs'
        for command in (('results', 'show', copy), ('compare', copy), ('explain', copy), ('wait', copy), ('report', copy), ('validate', copy, *logs)):
            with self.subTest(command=command[0]):
                found = answered(*command)[1]
                self.assertEqual((found['error']['code'], found['error']['message']), ('RUN_MOVED', said))
        self.assertEqual(Scene(runs.read(copy)).problem.message, said)

    def test_a_clock_that_was_set_back_gives_no_negative_time(self):
        folder = self.base/'clock'/self.folder.name
        shutil.copytree(self.folder, folder)
        path = folder/'runner.json'
        data = json.loads(path.read_text().replace(str(self.folder), str(folder)))
        data.update(started_at='2026-12-31T12:00:00+00:00', finished_at='2026-12-31T11:00:00+00:00')
        tuning_record.seal(data)
        path.write_text(json.dumps(data))
        found = runs.result(runs.read(folder))
        self.assertIsNone(found['run']['elapsed_s'])
        self.assertNotIn(' in ', found['answer']['cost'])
        self.assertNotIn('-3600', json.dumps(found) + lattora_says('results', '--output-dir', folder.parent)[1] + lattora_says('results', 'show', folder)[1])

    def test_the_report_has_the_answer_and_every_comparison(self):
        whole = tuning_validator.validate
        with patch.object(tuning_validator, 'validate', lambda directory, replay=False: whole(directory, replay, parts=False)), \
             patch.object(run_report.run_validation, 'validation_targets', return_value=[(self.folder, 'tuning')]):
            before = {path: path.read_bytes() for path in self.folder.rglob('*') if path.is_file()}
            for name in ('one', 'two'):
                code, _, errors = lattora_says('report', self.folder, '--output', self.base/name)
                self.assertEqual(code, 0, errors)
            changed = self.base/'changed'/self.folder.name
            shutil.copytree(self.folder, changed)
            result = json.loads((changed/runner.RESULT).read_text())
            result['use']['population'] = 18
            (changed/runner.RESULT).write_bytes(runner.file_bytes(result))
            with patch.object(run_report.run_validation, 'validation_targets', return_value=[(changed, 'tuning')]):
                code, _, errors = lattora_says('report', changed, '--output', self.base/'three')
        self.assertEqual((code != 0, (self.base/'three').exists()), (True, False))
        self.assertIn('result.json', errors)
        self.assertEqual(before, {path: path.read_bytes() for path in self.folder.rglob('*') if path.is_file()})
        files = [{path.relative_to(self.base/name).as_posix(): path.read_bytes() for path in (self.base/name).rglob('*') if path.is_file()} for name in ('one', 'two')]
        self.assertEqual(*files)
        text = files[0]['report.md'].decode()
        self.assertNotIn('not new', text)
        self.assertIn(TITLE, text.partition('## Short answer')[2].partition('\n## ')[0])
        self.assertIn('CLAIM_RULES_MET', text)
        for name in ('HO', 'GA', *runner.RULES):
            self.assertIn(name, text)
        self.assertNotIn(str(self.base), text)

    def test_a_test_that_is_not_new_is_said_wherever_the_answer_is(self):
        make(self.base/'twice', score=level(HO4=.8, FirstFit=2.), options=('--populations', '4'))
        _, folder, data, _ = make(self.base/'twice', score=level(HO4=.8, FirstFit=2.), options=('--populations', '4,18'))
        name, = data['tested_before']
        whole = tuning_validator.validate
        with patch.object(tuning_validator, 'validate', lambda directory, replay=False: whole(directory, replay, parts=False)), \
             patch.object(run_report.run_validation, 'validation_targets', return_value=[(folder, 'tuning')]):
            code, _, errors = lattora_says('report', folder, '--output', self.base/'not new')
        self.assertEqual(code, 0, errors)
        report = (self.base/'not new/report.md').read_text()
        short, limits, test = (report.partition(f'## {title}')[2].partition('\n## ')[0] for title in ('Short answer', 'Limits', 'The test'))
        page = '\n'.join(text for _, texts in tuning_text.blocks(Scene(runs.read(folder)).words) for text in texts)
        for text in (short, limits, test, page, *(lattora_says(*command, folder)[1] for command in (('results', 'show'), ('compare',), ('wait',)))):
            self.assertEqual(''.join(text.split()).count(f'{name} has tested on the same workloads already'.replace(' ', '')), 1, text)
            self.assertNotIn('Very sure', text)
        self.assertNotIn('These numbers count, because', report)
        for command in (('results', 'show'), ('compare',)):
            found = answered(*command, folder)[1]['data']
            self.assertEqual(found['answer']['tested_before'], [name])
            self.assertIn('the test is not new', json.dumps(found['claims']))
        _, folder, data, _ = make(self.base/'twice', score=level(HO4=.8, FirstFit=2.), options=('--populations', '4,18'))
        say = json.dumps(answered('explain', folder)[1])
        self.assertIn(f'This is the same experiment as {data["same_experiment_as"][0]}', say)
        self.assertNotIn('same answer', say)         # Nobody has compared them.


class FollowTest(unittest.TestCase):
    def test_the_count_never_goes_back(self):
        """The record and the files of a part are written at other moments, so a part can be new, ended or both."""
        seen = []
        with tempfile.TemporaryDirectory() as base:
            following = []

            def look(stage, command):
                folder, = Path(base).glob('tuning-*')
                if not following:
                    following.append(Following(folder, 'tuning'))
                for part in folder.glob('*/*/artifacts/scenario-*'):
                    if not (part/'progress.json').exists():
                        data = json.loads((part/'run.json').read_text())
                        (part/'progress.json').write_text(json.dumps({name: data[name] for name in ('expected_cases', 'successful_cases', 'expected_evaluations', 'completed_evaluations')}))
                following[0].look()
                seen.append((following[0].counts(), working(following[0], 3)[0]))
            make(base, before=look)
        counts = [found for found, _ in seen]
        self.assertEqual([found[0] for found in counts], sorted(found[0] for found in counts))
        self.assertEqual([found[2] for found in counts], sorted(found[2] for found in counts))
        self.assertEqual((counts[-1][0], counts[-1][2]), (counts[-1][1], counts[-1][3]))
        self.assertTrue(all(done <= total and tried <= most for done, total, tried, most in counts))
        self.assertTrue({'Trying every setting', 'Testing the choice on new sets of VMs'} <= {str(title) for _, title in seen}, seen)


class ScreenTest(unittest.IsolatedAsyncioTestCase):
    asyncSetUp, until, until_page_of = (getattr(test_lattora_app.ScreenTests, name) for name in ('asyncSetUp', 'until', 'until_page_of'))

    async def test_the_page_of_a_run_has_its_answer_in_words(self):
        folder = make(self.root/'results', score=level(HO4=.8, FirstFit=2.))[1]
        for size in ((120, 45), (80, 24), (50, 16)):
            self.app = app = Workbench(self.root/'results')
            async with app.run_test(size=size) as pilot:
                app.open_page(Runs())
                page = await self.until_page_of(app, pilot, Runs)
                await self.until(pilot, lambda: page.query_one('#w-list').value == str(folder))
                await pilot.press('enter')
                page = await self.until_page_of(app, pilot, Run)
                await self.until(pilot, lambda: page.scene and page.query_one('#w-over').display)
                await pilot.pause()
                self.assertIn(TITLE, str(page.query_one('#w-title', Static).content))
                self.assertIn('less power than its default', str(page.query_one('#w-text', Static).content))
                self.assertIn('--profile scenario', str(page.query_one('#w-over-text', Static).content))
                self.assertFalse(page.query_one(Lattice).display)
                over = page.query_one('#w-over')
                self.assertGreater(over.region.height, 2)
                if over.max_scroll_y:
                    await pilot.press('down')
                    await self.until(pilot, lambda: over.scroll_y > 0)
                for key in ('m', 'right', 'comma', 'full_stop'):        # Keys of a picture that is not here.
                    await pilot.press(key)
                await pilot.press('e')
                details = await self.until_page_of(app, pilot, Details)
                await self.until(pilot, lambda: details.query(Static))
                await pilot.press('escape')
                self.assertIs(await self.until_page_of(app, pilot, Run), page)

    async def test_the_details_of_a_copied_run_do_not_call_it_changed(self):
        folder = make(self.root/'results', score=level(HO4=.8))[1]
        copy = self.root/'copied'/folder.name
        shutil.copytree(folder, copy)
        self.app = app = Workbench(self.root/'results')
        async with app.run_test(size=(250, 60)) as pilot:
            app.push_screen(Details(runs.read(copy)))
            page = await self.until_page_of(app, pilot, Details)
            await self.until(pilot, lambda: page.found)
            shown = test_lattora_app.words(page, '#w-words', 400)
            self.assertIn('This run was moved', shown)
            self.assertIn(f'This run was made in {folder} and then', shown)
            self.assertNotIn('were changed', shown)

    def test_a_changed_answer_is_not_shown(self):
        folder = make(self.root/'results', score=level(HO4=.8))[1]
        self.assertEqual(Scene(runs.read(folder)).words['title'], TITLE)
        path = folder/runner.RESULT
        path.write_text(path.read_text().replace('"BETTER_SETTING"', '"NOTHING_BETTER"'))
        scene = Scene(runs.read(folder))
        self.assertIsNone(scene.words)
        self.assertTrue(scene.problem)


if __name__ == '__main__':
    unittest.main()
