"""What a tuning run says about the runs that are in its results folder already: only checked ones are believed, and the others are named."""
import fcntl
import json
from pathlib import Path
import shutil
import signal
import tempfile
import unittest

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
            lock = (folder/'run.lock').open('rb')
            self.addCleanup(lock.close)
            fcntl.flock(lock, fcntl.LOCK_EX)
        def choosing(folder): lost(folder); edit(folder, lambda data: data.update(parts=[part for part in data['parts'] if part['phase'] == 'tuning']))
        def renamed(folder): folder.rename(folder.with_name('my best run'))
        def newer(folder):
            edit(folder, lambda plan: plan.update(tuning_version=runner.VERSION + 1), runner.PLAN)
            edit(folder, lambda data: data['files'].update({runner.PLAN: shared.sha256(folder/runner.PLAN)}), seal=True)
        def hidden(folder): edit(folder, lambda plan: plan['config'].update(master_seed=99) or plan['sets']['evaluation'].update(workloads=['0' * 64]), runner.PLAN)
        kinds = {'as it was': (lambda folder: None, 'tested_before'), 'deleted': (shutil.rmtree, None), 'lost': (lost, 'not_checked'), 'works': (works, 'not_checked'), 'still in its choice': (choosing, None),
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
                shutil.copytree(kept, original)
                change(original)
                there = [folder.name for folder in self.base.iterdir()]
                self.expect(tuning_earlier.earlier_runs(self.base, plan, 'x'), **{'tested' if expected == 'tested_before' else 'not_checked': there} if expected else {})
                shutil.rmtree(self.base)
                self.base.mkdir()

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

    def test_other_folders_say_nothing(self):
        self.run_again()
        make(self.base, request(master_seed=7))
        (self.base/'tuning-x-report').mkdir()
        (self.base/'tuning-x-report/report.md').write_text('x')
        (self.base/'scenario-x').mkdir()
        (self.base/'scenario-x/runner.json').write_text('{')
        (self.base/'tuning-file').write_text('x')
        self.expect(self.run_again(document=request(master_seed=8))[1])

    def test_runs_for_which_there_is_no_time_are_named(self):
        folders = [make(self.base, score=SCORES)[1].name for _ in range(2)]
        (self.base/'tuning-x-report').mkdir()
        plan = runner.parse_args(['--config', str(self.base/folders[0]/'tuning-request.json'), '--populations', '4']).plan
        self.expect(tuning_earlier.earlier_runs(self.base, plan, 'x', 0), not_checked=sorted(folders, reverse=True))
        self.expect(tuning_earlier.earlier_runs(self.base, plan, 'x'), tested=sorted(folders, reverse=True))


if __name__ == '__main__':
    unittest.main()
