"""What a tuning run says about the runs that are in its results folder already: only checked ones are believed, and the others are named."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import tempfile
import threading
import unittest
from unittest.mock import patch

import lattora_runs as runs
import research_runner as shared
from test_apart import setUpModule
from test_tuning_runner import ENGINE, answer, level, make, request
import tuning_earlier
import tuning_record
import tuning_runner as runner
import tuning_validator as validator

SCORES = level(HO4=.8, FirstFit=2.)
GONE = 'tuning-20200101T000000Z-aaaaaaaa'


def stop_at(where):
    def before(stage, command):
        if stage == where:
            raise shared.Interrupted(signal.SIGINT)
    return before


def edit(folder, change, name='runner.json', seal=False):
    path = folder/name
    data = json.loads(path.read_text())
    change(data)
    if seal:
        tuning_record.seal(data)
    path.write_text(json.dumps(data))


class EarlierTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='earlier runs ')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()/'results'

    def run_again(self, *options, **others):
        code, folder, data, _ = make(self.base, score=SCORES, options=options, **others)
        self.assertEqual(code, 0, data.get('error'))
        validator.validate(folder, parts=False)
        return folder, data, answer(folder)[1]['how_sure']

    def lock(self, folder):
        """As the runner of a run that still works does it."""
        for name in ('run.lock', 'runner.lock'):
            lock = (folder/name).open('wb')
            self.addCleanup(lock.close)
            fcntl.flock(lock, fcntl.LOCK_EX)
        self.assertIn(runs.read(folder)['state'], runs.WORKING)

    def expect(self, data, tested=(), same=(), not_checked=()):
        self.assertEqual({name: data.get(name, []) for name in ('tested_before', 'same_experiment_as', 'not_checked')},
                         {'tested_before': list(tested), 'same_experiment_as': list(same), 'not_checked': list(not_checked)})

    def test_a_damaged_run_is_named_and_what_it_says_is_not_repeated(self):
        first, data, sure = self.run_again()
        self.expect(data)
        self.assertIn('Very sure', sure)
        edit(first, lambda data: data.update(tested_before=[GONE]))
        with self.assertRaises(runs.Failure):
            runs.result(runs.read(first))
        second, data, sure = self.run_again()
        self.expect(data, not_checked=[first.name])
        self.assertNotIn(GONE, (second/'runner.json').read_text())
        options = runner.parse_args(['--config', str(first/'tuning-request.json'), '--output-dir', str(self.base)])
        self.assertIn('Only if such a run has ended and you know that it has not tested on these workloads, move its folder out of the results folder. Otherwise use a new seed.',
                      ' '.join(tuning_earlier.warnings(options)))
        self.assertIn(f'It is not known if this test is new. {first.name} could not be checked, so it is not known if it has tested on the same workloads.', sure)
        self.assertNotIn('Very sure', sure)
        self.assertIn(f'{first.name} could not be checked', ' '.join(runs.result(runs.read(second))['claims']['say']))

    def test_a_run_that_is_gone_is_not_called_tested_only_because_another_one_says_so(self):
        first, *_ = self.run_again()
        second, data, _ = self.run_again('--populations', '4')
        self.expect(data, tested=[first.name])
        self.expect(self.run_again('--populations', '4')[1], tested=[first.name], same=[second.name])       # It is there and was looked at again.
        shutil.rmtree(first)
        third, data, sure = self.run_again('--populations', '4')
        self.assertEqual((data['tested_before'], data['not_checked']), ([], [first.name]))
        self.assertNotIn('Very sure', sure)
        for folder in self.base.iterdir():
            if folder != third:
                shutil.rmtree(folder)
        self.expect(self.run_again('--populations', '4')[1], same=[third.name], not_checked=[first.name])       # And so on.

    def test_every_kind_of_earlier_run(self):
        """(what is done with an earlier run of another experiment on the same workloads, what the next run says about it)."""
        def lost(folder): edit(folder, lambda data: [data.pop(name) for name in ('exit_code', 'finished_at', 'record_sha256')] and data.update(status='evaluation')); (folder/'run.lock').write_text('')
        def works(folder):
            lost(folder)
            self.lock(folder)
        def choosing(folder): lost(folder); edit(folder, lambda data: data.update(parts=[part for part in data['parts'] if part['phase'] == 'tuning']))
        def works_on_its_choice(folder): choosing(folder); self.lock(folder)
        def drawing(folder): works_on_its_choice(folder); edit(folder, lambda data: data.update(status='workloads', parts=[]) or data.pop('artifact_sha256')); (folder/runner.PLAN).unlink()
        def another_computer(folder): choosing(folder); edit(folder, lambda data: data.update(host='another')); (folder/'run.lock').unlink()
        def renamed(folder): folder.rename(folder.with_name('my best run'))
        def newer(folder):
            edit(folder, lambda plan: plan.update(tuning_version=runner.VERSION + 1), runner.PLAN)
            edit(folder, lambda data: data['files'].update({runner.PLAN: shared.sha256(folder/runner.PLAN)}), seal=True)
        def hidden(folder): edit(folder, lambda plan: plan['config'].update(master_seed=99) or plan['sets']['evaluation'].update(workloads=['0' * 64]), runner.PLAN)
        kinds = {'as it was': (lambda folder: None, 'tested_before'), 'deleted': (shutil.rmtree, None), 'lost': (lost, 'not_checked'), 'works': (works, 'not_checked'), 'lost in its choice': (choosing, None),
                 'works on its choice': (works_on_its_choice, 'not_checked'), 'draws its workloads': (drawing, 'not_checked'), 'another computer': (another_computer, 'not_checked'),
                 'moved': (renamed, 'not_checked'), 'newer version': (newer, 'not_checked'), 'changed plan': (hidden, 'not_checked'), 'no plan': (lambda folder: (folder/runner.PLAN).unlink(), 'not_checked'),
                 'no record': (lambda folder: (folder/'runner.json').unlink(), 'not_checked'), 'no JSON': (lambda folder: (folder/'runner.json').write_text('{'), 'not_checked'),
                 'wrong kind': (lambda folder: edit(folder, lambda data: data.update(parts=7), seal=True), 'not_checked'),
                 'changed case': (lambda folder: edit(folder, lambda data: data['parts'][0].update(cases=9), seal=True), 'not_checked')}
        _, original, _, _ = make(self.base, score=SCORES)
        plan = runner.parse_args(['--config', str(original/'tuning-request.json'), '--populations', '4']).plan
        kept = self.base.parent/'kept'
        original.rename(kept)
        for name, (change, expected) in kinds.items():
            with self.subTest(name):
                shutil.rmtree(self.base)
                shutil.copytree(kept, original)
                change(original)
                there = [folder.name for folder in self.base.iterdir()]
                self.expect(tuning_earlier.earlier_runs(self.base, plan, 'x'), **{'tested' if expected == 'tested_before' else 'not_checked': there} if expected else {})

    def test_a_run_that_was_stopped_counts_if_its_test_had_begun(self):
        for where, options, expected in (('tuning', (), {}), ('evaluation', (), {}), ('tuning', ('--populations', '4'), {}), ('evaluation', ('--populations', '4'), 'tested'), ('evaluation-validation', ('--populations', '4'), 'tested')):
            with self.subTest(where=where, options=options):
                _, folder, _, _ = make(self.base, score=SCORES, options=options, before=stop_at(where))
                self.expect(self.run_again()[1], **{expected: [folder.name]} if expected else {})
                if expected:        # Its record has a hash too.
                    edit(folder, lambda data: data.update(error='x'))
                    data = self.run_again()[1]
                    self.assertEqual((data['tested_before'], data['not_checked']), ([], [folder.name]))
                shutil.rmtree(self.base)

    def test_two_runs_at_the_same_time_know_of_each_other(self):
        """The second one runs from its start to its end while the first one works on its choice."""
        second = []
        def during(stage, command):
            if stage == 'tuning' and not second:
                second.append(None)
                second[0] = make(self.base, score=SCORES, options=('--populations', '4'))
        first, data, sure = self.run_again(before=during)
        _, later, found, _ = second[0]
        self.expect(found, not_checked=[first.name])
        self.assertIn('It is not known if this test is new', answer(later)[1]['how_sure'])
        self.expect(data, tested=[later.name])
        self.assertIn('This test is not new', sure)

    def test_a_run_looks_again_directly_before_its_test(self):
        _, other, _, _ = make(self.base, score=SCORES, options=('--populations', '4'))
        away = self.base.parent/other.name
        def working(folder): edit(folder, lambda data: [data.pop(name) for name in ('exit_code', 'finished_at', 'record_sha256')] and data.update(status='tuning', parts=[], started_at='2999-01-01T00:00:00+00:00')); self.lock(folder)
        def back(change=lambda folder: None):
            def during(stage, command):
                if stage == 'tuning' and away.exists():
                    change(away)
                    away.rename(other)
            return during
        def gone(stage, command):
            if stage == 'tuning' and other.exists():
                other.rename(away)
        def killed(stage, command):         # New files, so nobody holds the locks.
            for name in ('run.lock', 'runner.lock'):
                (other/name).unlink()
                (other/name).write_text('')
        kept = self.base.parent/'kept'
        shutil.copytree(other, kept)
        for name, before, there, change, expected in (('starts now', back(working), False, None, 'not_checked'), ('was tested and is deleted', gone, True, None, 'tested'),
                                                      ('worked and is deleted', gone, True, working, 'not_checked'), ('worked and was killed', killed, True, working, None)):
            with self.subTest(name):
                shutil.rmtree(self.base)
                shutil.rmtree(away, ignore_errors=True)
                shutil.copytree(kept, other if there else away)
                if change:
                    change(other)
                self.expect(self.run_again(before=before)[1], **{expected: [other.name]} if expected else {})

    def test_the_same_experiment_is_not_named_while_it_works(self):
        def during(stage, command):
            if stage == 'tuning' and not second:
                second.append(None)
                second[0] = make(self.base, score=SCORES)
        second = []
        first, data, _ = self.run_again(before=during)
        self.expect(second[0][2])
        self.expect(data, same=[second[0][1].name])

    def test_a_newer_version_only_matters_with_the_same_workloads(self):
        folder, *_ = self.run_again()
        edit(folder, lambda plan: plan.update(tuning_version=runner.VERSION + 1), runner.PLAN)
        edit(folder, lambda data: data['files'].update({runner.PLAN: shared.sha256(folder/runner.PLAN)}), seal=True)
        self.expect(self.run_again(document=request(master_seed=9))[1])
        self.assertEqual(self.run_again()[1]['not_checked'], [folder.name])

    def test_other_folders_say_nothing(self):
        self.run_again()
        make(self.base, request(master_seed=7))
        (self.base/'tuning-x-report').mkdir()
        (self.base/'tuning-x-report/report.md').write_text('x')
        (self.base/'scenario-x').mkdir()
        (self.base/'scenario-x/runner.json').write_text('{')
        (self.base/'tuning-file').write_text('x')
        for name in ('terraform', 'tuning-terraform'):
            (self.base/name).mkdir()
            for file in ('plan.json', 'result.json', 'main.tf'):
                (self.base/name/file).write_text('{}')
        self.expect(self.run_again(document=request(master_seed=8))[1])

    def test_a_folder_that_cannot_be_read_stops_nothing(self):
        """Before Python 3.14 also `Path.is_file` and `Path.is_dir` fail for something in such a folder. The system calls are replaced, because root can read everything."""
        folder, *_ = self.run_again()
        foreign = self.base/'other-user'
        foreign.mkdir()
        plan = runner.parse_args(['--config', str(folder/'tuning-request.json'), '--populations', '4']).plan
        real = {name: getattr(os, name) for name in ('stat', 'listdir', 'scandir', 'open')}
        for closed, expected in ((foreign, {'tested': [folder.name]}), (folder, {'not_checked': [folder.name]}), (self.base, {'not_checked': [self.base.name]})):
            def refuse(call):
                def instead(path, *arguments, **options):
                    place = Path(path) if isinstance(path, (str, Path)) else Path('/')
                    if closed in place.parents or place == closed and call in ('listdir', 'scandir'):
                        raise PermissionError(13, 'Permission denied', str(path))
                    return real[call](path, *arguments, **options)
                return instead
            with self.subTest(closed=closed.name), patch.multiple(os, **{name: refuse(name) for name in real}):
                self.expect(tuning_earlier.earlier_runs(self.base, plan, 'x'), **expected)
        self.expect(tuning_earlier.earlier_runs(self.base/'none', plan, 'x'))

    def in_time(self, work, pipe):
        """What `work` returns. If it waits at the pipe, the test fails and the pipe is opened, so nothing hangs."""
        found = []
        thread = threading.Thread(target=lambda: found.append(work()), daemon=True)
        thread.start()
        thread.join(60)
        waits = thread.is_alive()
        while thread.is_alive():
            os.close(os.open(pipe, os.O_RDWR | os.O_NONBLOCK))
            thread.join(.1)
        self.assertFalse(waits, f'It waits at {pipe.name}')
        return found[0]

    def test_a_pipe_in_the_place_of_a_file_stops_nothing(self):
        """To open a pipe waits for ever if nobody writes into it."""
        folder, data, _ = self.run_again()
        plan = runner.parse_args(['--config', str(folder/'tuning-request.json'), '--populations', '4']).plan
        search = lambda: tuning_earlier.earlier_runs(self.base, plan, 'x')
        blocked = self.base/'tuning-blocked'
        blocked.mkdir()
        os.mkfifo(blocked/'runner.json')
        self.expect(self.in_time(search, blocked/'runner.json'), tested=[folder.name], not_checked=[blocked.name])
        self.assertEqual([], self.in_time(lambda: runs.earlier({'profile': 'tuning', 'config_sha256': 'f' * 64}, self.base), blocked/'runner.json'))      # The time that --dry-run guesses.
        shutil.rmtree(blocked)
        part = folder/data['parts'][0]['directory']
        for file in (*(folder/name for name in ('runner.json', *runner.FILES, 'tuning-request.json', 'tuning.jar')), part/'validation.log', next(part.glob('artifacts/*/run.json'))):
            with self.subTest(file=file.name):
                file.rename(self.base/'kept')
                os.mkfifo(file)
                self.expect(self.in_time(search, file), not_checked=[folder.name])
                file.unlink()
                (self.base/'kept').rename(file)
        self.expect(search(), tested=[folder.name])
        edit(folder, lambda data: [data.pop(name) for name in ('exit_code', 'finished_at', 'record_sha256')] and data.update(status='evaluation'))
        for name in ('run.lock', 'runner.lock'):
            with self.subTest(file=name):
                (folder/name).unlink(missing_ok=True)
                os.mkfifo(folder/name)
                self.expect(self.in_time(search, folder/name), not_checked=[folder.name])
                (folder/name).unlink()

    def test_runs_for_which_there_is_no_time_are_named(self):
        folders = [make(self.base, score=SCORES)[1].name for _ in range(2)]
        (self.base/'tuning-x-report').mkdir()
        plan = runner.parse_args(['--config', str(self.base/folders[0]/'tuning-request.json'), '--populations', '4']).plan
        self.expect(tuning_earlier.earlier_runs(self.base, plan, 'x', 0), not_checked=sorted(folders, reverse=True))
        self.expect(tuning_earlier.earlier_runs(self.base, plan, 'x'), tested=sorted(folders, reverse=True))


if __name__ == '__main__':
    unittest.main()
