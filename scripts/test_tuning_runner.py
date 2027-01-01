"""Tuning runs: the plan, the choice, the test, their independent checker and the words of the answer. The engine is replaced; the scores come from a function."""
from contextlib import redirect_stderr, redirect_stdout
import csv
import errno
import hashlib
import io
import json
from pathlib import Path
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cloudsim_results
import lattora_jobs
import lattora_runs as runs
import run_validation
import research_runner as shared
import scenario_runner as scenario
import tuning_earlier
import tuning_runner as runner
import tuning_record
import tuning_text
import tuning_validator as validator

ENGINE = b'the engine'
MANY = '2,4,6,8,12,14,16,18,22,28,30,40,42,44,70,72,74,76'


def java_heap(mib):
    """What Java 21 says about -Xmx with G1: rounded up to regions of 1 to 32 MiB, and at least to 2 MiB. Measured for 512 to 200001 MiB."""
    step = next(size for size in (2, 4, 8, 16, 32) if size * 2048 >= mib or size == 32)
    return -(-mib // step) * step * shared.MIB


def request(**changes):
    return {**scenario.preset_config('heterogeneous-hosts'), 'name': 'mine', 'replications': 10, 'algorithms': ['HO', 'GA'], 'optimizer': {'population': 10, 'iterations': 10}, **changes}


ROOMY = 1 << 40


class Disk:
    """A small disk for everything that Path writes at once into a folder. What does not fit is cut off, as on a real one."""
    def __init__(self, folder, size=ROOMY):
        self.folder, self.size = folder, size

    def used(self):
        return sum(path.stat().st_size for path in self.folder.rglob('*') if path.is_file())

    def __enter__(self):
        write = Path.write_bytes

        def write_bytes(path, data):
            if not path.is_relative_to(self.folder):
                return write(path, data)
            write(path, b'')            # The old content is gone first.
            used = self.used()
            write(path, data[:max(0, self.size - used)])
            if used + len(data) > self.size:
                raise OSError(errno.ENOSPC, 'No space left on device')
            return len(data)
        self.patches = [patch.multiple(Path, write_bytes=write_bytes, write_text=lambda path, text, *_, **__: write_bytes(path, text.encode())),
                        patch.object(shutil, 'disk_usage', lambda path: SimpleNamespace(free=self.size - self.used()))]
        for change in self.patches:
            change.start()
        return self

    def __exit__(self, *_):
        for change in self.patches:
            change.stop()


def level(**levels):
    """Scores with a small chance in them. `levels`: the size for GA, GA4 (with population 4), FirstFit and so on; None is no placement."""
    def score(name, population, part, number):
        size = levels.get(f'{name}{population}', levels.get(name, 1.0))
        return None if size is None else size * (1 + number / 100) * random.Random(f'{name} {population} {part} {number}').uniform(.99, 1.01)
    return score


def write_run(parent, document, score, jar, command):
    """What the engine leaves behind, as far as a tuning run and its checker read it."""
    resolved, run = scenario.resolve_config(document), parent/'scenario-made-up'
    for name in ('config', 'raw', 'scenarios'):
        (run/name).mkdir(parents=True)
    data, part = scenario.request_bytes(document), resolved['name'].rpartition('.')[2]
    (run/'config/requested.json').write_bytes(data)
    (run/'config/resolved.json').write_text(json.dumps(resolved))
    for number in range(resolved['replications']):
        (run/f'scenarios/replication-{number}.json').write_text(json.dumps(scenario.generated_spec(resolved, number)))
    placed = 0
    with (run/'raw/cases.csv').open('w', newline='') as file:
        writer = csv.writer(file)
        writer.writerow(('algorithm', 'replication', 'population', 'status', 'objective_score'))
        for number in range(resolved['replications']):
            for name in sorted(resolved['algorithms']):         # Another order than in the configuration.
                population = '' if name in runner.RULES else resolved['optimizer']['population']
                value = score(name, population, part, number)
                placed += value is not None
                writer.writerow((name, number, population, 'NO_PLACEMENT' if value is None else 'RUN_OK', '' if value is None else repr(value)))
    work, digest = scenario.planned_work(resolved), hashlib.sha256(data).hexdigest()
    value = lambda start: next((word.removeprefix(start) for word in command if word.startswith(start)), None)
    (run/'run.json').write_text(json.dumps({
        'experiment_kind': 'static_scenario', 'scenario_schema_version': scenario.schema_version(resolved), 'protocol': scenario.PROTOCOL, 'profile': 'scenario', 'state': 'COMPLETE',
        'error': None, 'artifact_sha256': jar, 'config_name': resolved['name'], 'master_seed': resolved['master_seed'], 'expected_cases': work['expected_cases'],
        'attempted_cases': work['expected_cases'], 'successful_cases': placed, 'no_placement_cases': work['expected_cases'] - placed, 'failed_cases': 0, 'unattempted_cases': 0,
        'expected_evaluations': work['expected_evaluations'], 'completed_evaluations': work['expected_evaluations'], 'expected_simulations': work['expected_cases'],
        'completed_simulations': placed, 'search_simulations': 0, 'objective': resolved['objective'], 'config_sha256': digest, 'effective_config': scenario.effective(resolved, digest),
        'feasibility': scenario.feasibilities(resolved), 'resolved_config': resolved, 'git_dirty': False, 'git_revision': 'a' * 40,
        'source_version': '1.0', 'max_heap_bytes': java_heap(int(value('-Xmx').removesuffix('m'))), 'execution_workers': int(value('-Dcloudsim.workers=') or 1), 'java_version': '21', 'cloudsim_version': '8.5.7', 'run_id': run.name,
        'files': {path.relative_to(run).as_posix(): shared.sha256(path) for path in sorted(run.rglob('*')) if path.is_file()}}))
    return run


def make(output, document=None, score=level(), options=(), before=lambda stage, command: None, engine=ENGINE, on_complete=None, module=runner):
    """(exit code, folder, runner.json) of one run. `before` is called instead of every program and can break something or return an exit code, also with what the program said."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/'mine.json'
        path.write_bytes(scenario.request_bytes(document or request()))

        def run(self, command, log, stage, **others):
            self.last_measurement = {'wall_seconds': 1.0, 'sampled_peak_rss_bytes': 1024}
            if code := before(stage, command):
                code, said = code if isinstance(code, tuple) else (code, None)
                if said is not None:
                    Path(log).write_text(said)
                return code
            if 'tuning_validator.py' in ' '.join(map(str, command)):
                Path(log).write_text(validator.VALID_PREFIX + validator.validate(Path(command[3]), parts=False) + '\n')
            elif 'scenario_validator.py' in ' '.join(map(str, command)):
                Path(log).write_text(scenario.VALID_PREFIXES[0] + 'REPLAYED: all\n')
            else:
                block = Path(others['cwd'])
                Path(log).write_text('')
                write_run(block/'artifacts', json.loads(Path(command[command.index('--config') + 1]).read_text()), score, hashlib.sha256(engine).hexdigest(), command)
            return 0

        def artifact(args, metadata, control, outer, profile, root):
            (outer/f'{profile}.jar').write_bytes(engine)
            return outer/f'{profile}.jar', outer/f'{profile}.jar'

        with patch.object(shared.ProcessControl, 'run', run), patch.object(shared, 'check_environment', return_value=(Path('java'), 4 * 1024 ** 3)), patch.object(shared, 'require_memory'), \
             patch.object(shared, 'capture_provenance', side_effect=lambda control, metadata, outer, root: metadata.update(source_dirty=False, source_revision='a' * 40)), \
             patch.object(shared, 'prepare_artifact', side_effect=artifact), redirect_stdout(io.StringIO()) as printed:
            there = set(Path(output).iterdir()) if Path(output).is_dir() else set()
            code = module.main(['--config', str(path), '--plain', '--output-dir', str(output), *options], on_complete=on_complete)
        found = min(set(Path(output).iterdir()) - there, key=lambda folder: json.loads((folder/'runner.json').read_text())['started_at'])        # `before` can have made others.
        return code, found, json.loads((found/'runner.json').read_text()), printed.getvalue()


def answer(folder):
    plan, selection, result = (json.loads((folder/name).read_text()) for name in runner.FILES)
    return result, tuning_text.answer(plan, selection, result, json.loads((folder/'runner.json').read_text()))


class RunTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='tuning runs ')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()

    def test_the_recommendation_follows_from_the_test_and_the_answer_says_it(self):
        for name, levels, use, title, why in (
                ('nothing', {}, ('HO', 10, 'NOTHING_BETTER'), 'Use HO with population 10 and 10 iterations, the default', 'was reliably better. In the choice, no other population of HO looked better'),
                ('setting', {'HO4': .8, 'FirstFit': 2.}, ('HO', 4, 'BETTER_SETTING'), 'Use HO with population 4 and 25 iterations', '% less power than its default'),
                ('method', {'GA18': .8, 'FirstFit': 2.}, ('GA', 18, 'BETTER_METHOD'), 'Use GA with population 18 and 5 iterations', '% less power than HO with its default'),
                ('rule', {'BestFit': .7}, ('BestFit', None, 'RULE_BETTER'), 'Use BestFit', 'It needs no search'),
                ('placed', {'HO10': None, 'HO2': None, 'HO4': None, 'HO18': None}, ('GA', None, 'PLACED_MORE'), 'Use GA', 'HO with its default left 10'),
                ('no search placed', {'HO': None, 'GA': None, 'BestFit': 1.5, 'Greedy': 1.5, 'GreedyDecreasing': 1.5}, ('FirstFit', None, 'RULE_PLACED_MORE'), 'Use FirstFit', 'it left none without a placement'),
                ('nobody', dict.fromkeys(('HO', 'GA', *runner.RULES)), ('HO', 10, 'NOTHING_BETTER'), 'No placement found', 'All 10 workloads')):
            with self.subTest(name):
                code, folder, data, printed = make(self.base/name, score=level(**levels))
                self.assertEqual((code, data['status'], data['validation']), (0, 'complete', 'PASS'), data.get('error'))
                result, said = answer(folder)
                found = result['use']
                self.assertEqual((found['algorithm'], use[1] and found['population'], found['because']), use)
                self.assertTrue(said['title'].startswith(title), said['title'])
                self.assertIn(why, said['why'])
                self.assertIn(said['title'], printed)
                self.assertEqual(said['command'] is None, name == 'nobody')
                self.assertEqual({entry['validation'] for entry in data['parts']}, {'PASS'})
                self.assertEqual(sum(entry['evaluations'] for entry in data['parts']), data['planned_work']['expected_evaluations'])

    def test_runner_and_checker_agree_about_any_scores(self):
        """They are written apart, so chance finds where they differ."""
        names = [f'{name}{number}' for name in ('HO', 'GA') for number in (2, 4, 10, 18)] + list(runner.RULES)
        for number in range(15):
            chance = random.Random(number)
            sizes, missing = {name: chance.choice((.7, .97, 1., 1., 1.3)) for name in names}, {name: chance.choice((0, 0, .1, .6)) for name in names}

            def score(name, population, part, workload):
                key, luck = f'{name}{population}', random.Random(f'{number} {name} {population} {part} {workload}')
                return None if luck.random() < missing[key] else sizes[key] * chance.choice((1., 1., luck.uniform(.9, 1.1)))
            code, folder, data, _ = make(self.base/str(number), score=score)
            with self.subTest(number=number):
                self.assertEqual((code, data['validation']), (0, 'PASS'), data.get('error'))
                self.assertTrue(answer(folder)[1]['title'])

    def test_the_answer_says_power_only_if_power_was_the_objective(self):
        levels = level(HO4=.8, FirstFit=2., BestFit=3.)
        for kind in ('power', 'utilization'):
            _, folder, _, printed = make(self.base/kind, request(objective={'kind': kind}), levels)
            said = json.dumps(answer(folder)[1])
            self.assertEqual(('power' in said, 'lower objective score' in said, 'Lower is better.' in said), (kind == 'power', kind != 'power', kind != 'power'))
        self.assertNotIn('power', printed.partition('Use HO')[2].partition('To use it')[0])

    def test_the_answer_puts_what_to_do_first_and_the_interval_behind_it(self):
        _, folder, _, _ = make(self.base/'x', score=level(HO4=.8))
        _, said = answer(folder)
        text = tuning_text.lines(said, 100)
        self.assertEqual(text[0], 'Use HO with population 4 and 25 iterations.')
        for word in ('interval', 'significan', 'confidence', 'p-value', 'bootstrap'):
            self.assertNotIn(word, '\n'.join(text).lower())
        self.assertRegex(said['how_sure'], r'^Very sure for workloads like these: it was better on 10 of 10, and the real difference is most likely [0-9.]+ to [0-9.]+ %\.$')
        self.assertIn('--profile scenario', said['command'])
        self.assertIn("--set 'algorithms=[\"HO\"]' --set optimizer.population=4 --set optimizer.iterations=25", said['command'])
        self.assertIn('  ' + said['command'], text)         # In one line, to copy it.
        self.assertTrue(all(len(line) <= 100 for line in text if said['command'] not in line))
        self.assertRegex(said['cost'], r'^[0-9,]+ tries .*: 24,240 for the choice and [0-9,]+ for the test\.$')

    def test_a_second_test_on_the_same_workloads_is_no_new_test(self):
        make(self.base/'x')
        _, folder, data, printed = make(self.base/'x', score=level(HO4=.8, FirstFit=2.), options=('--populations', '4'))
        self.assertEqual(len(data['tested_before']), 1)
        before, found = printed.split('Use HO with population 4')          # Before the start and in the answer at the end.
        for text in (before, found, answer(folder)[1]['how_sure']):
            self.assertIn(f'{data["tested_before"][0]} has tested on the same workloads already'.replace(' ', ''), ''.join(text.split()))
        self.assertIn('This test is not new', found)
        self.assertNotIn('Very sure', found)
        _, _, data, _ = make(self.base/'x', request(master_seed=2))
        self.assertEqual((data['tested_before'], data['same_experiment_as']), ([], []))

    def test_the_same_experiment_again_is_no_new_evidence_and_keeps_every_warning(self):
        def stop(stage, command):
            if stage == 'evaluation-validation':
                raise shared.Interrupted(signal.SIGINT)
        def again(*options, **others):
            _, folder, data, printed = make(self.base/'x', score=level(HO4=.8, FirstFit=2.), options=options, **others)
            return folder, data, printed, answer(folder)[1] if data['status'] == 'complete' else None
        make(self.base/'x', before=stop)            # It has no answer, so it is no evidence.
        first, data, _, said = again()
        self.assertEqual((data['tested_before'], data['same_experiment_as']), ([], []))
        sure = said['how_sure']
        self.assertIn('Very sure', sure)
        second, data, printed, said = again()
        self.assertEqual((data['tested_before'], data['same_experiment_as']), ([], [first.name]))
        same = f'This is the same experiment as {first.name}; it adds no new evidence.'
        self.assertEqual(said['how_sure'], f'{same} {sure}')            # The numbers stay as good as they were.
        for text in printed.split('Use HO with population 4'):        # Before the start and in the answer at the end.
            self.assertIn(''.join(same.split()), ''.join(text.split()))
        self.assertEqual(again()[1]['same_experiment_as'], [first.name, second.name])
        # The next one has seen all of them, and the one after that is the same as it. If the first runs are gone, nobody can look at them any more, and that is said.
        other, data, _, _ = again('--populations', '4')
        self.assertEqual((len(data['tested_before']), data['same_experiment_as']), (4, []))
        warned = data['tested_before']
        for folder in {path for path in (self.base/'x').iterdir()} - {other}:
            shutil.rmtree(folder)
        _, data, _, said = again('--populations', '4')
        self.assertEqual((data['tested_before'], data['same_experiment_as'], data['not_checked']), ([], [other.name], warned))
        self.assertIn('It is not known if this test is new', said['how_sure'])
        self.assertNotIn('Very sure', said['how_sure'])
        self.assertIn(f'the same experiment as {other.name}', said['how_sure'])
        validator.validate(next(path for path in (self.base/'x').iterdir() if path != other), parts=False)

    def test_with_another_engine_the_same_plan_is_another_experiment(self):
        def again(engine, change=1.):
            _, folder, data, _ = make(self.base/'x', score=level(HO4=.8 * change, FirstFit=2.), engine=engine)
            return folder.name, data['tested_before'], data['same_experiment_as'], answer(folder)[1]['how_sure']
        old, *_ = again(ENGINE)
        new, before, same, sure = again(b'a changed algorithm', 1.05)
        self.assertEqual((before, same), ([old], []))
        self.assertIn('This test is not new', sure)
        self.assertNotIn('same experiment', sure)
        # The old engine again: it is the first run again, and the second one has tested on these workloads since then.
        self.assertEqual(again(ENGINE)[1:3], ([new], [old]))
        # Before the start the engine is only known if it is there already.
        options = runner.parse_args(['--config', str(self.base/'x'/old/'tuning-request.json')])
        options.output_dir = self.base/'x'
        for place, bundled, skipped in (('engine/app.jar', '1', False), ('target/lattora-1.0.jar', '0', True), ('target/lattora-1.0.jar', '0', False), ('nothing', '1', False)):
            root = self.base/f'{place}{skipped}'
            (root/place).parent.mkdir(parents=True)
            (root/place).write_bytes(ENGINE)
            options.skip_build = skipped
            with patch.object(runner, 'ROOT', root), patch.dict('os.environ', LATTORA_BUNDLED=bundled):
                self.assertEqual(tuning_earlier.engine_now(options), hashlib.sha256(ENGINE).hexdigest() if skipped or 'app' in place else None)
        for engine, words, others in ((None, f'{old} has the same plan. If the engine is still the same', 'has tested'), (hashlib.sha256(ENGINE).hexdigest(), f'the same experiment as {old}', 'has the same plan'),
                                      ('0' * 64, 'has tested on the same workloads already, and so have 2 more', 'the same')):
            with patch.object(tuning_earlier, 'engine_now', return_value=engine):
                said = ' '.join(tuning_earlier.warnings(options))
            self.assertIn(words, said)
            self.assertNotIn(others, said.replace('the same workloads', ''))

    def test_every_run_that_ends_well_is_accepted_afterwards(self):
        """Java rounds its memory up, and a number can be written in more than one way."""
        self.assertEqual([java_heap(mib) // shared.MIB for mib in (512, 1023, 1025, 4097, 16385, 20001, 65537, 100001)], [512, 1024, 1026, 4100, 16400, 20016, 65568, 100032])
        for number, options in enumerate((('--heap-mib', '1025'), ('--heap-mib=4097',), ('--heap-mib', '20001', '--workers', '1'), ('--heap-mib', '01027'), ('--workers=02',), ('--workers', 'auto'),
                                          ('--populations', '18,04'), ('--skip-build',))):
            with self.subTest(options=options):
                code, folder, data, _ = make(self.base/str(number), options=options)
                self.assertEqual((code, data['status'], data['validation']), (0, 'complete', 'PASS'), data.get('error'))
                tuning_record.check(folder)
        _, first, _, _ = make(self.base/'order', options=('--populations', '4,18'))
        self.assertEqual(make(self.base/'order', options=('--populations', '18,04'))[2]['same_experiment_as'], [first.name])
        with patch.object(shared, 'available_cpus', return_value=1):
            _, folder, data, _ = make(self.base/'one core')
        self.assertEqual(data['execution']['workers'], 1)
        tuning_record.check(folder)             # Also on a computer with more cores.

    def test_a_run_whose_record_would_be_refused_never_says_that_it_is_complete(self):
        with patch(f'{__name__}.java_heap', return_value=2048 * shared.MIB):
            code, folder, data, printed = make(self.base/'x')
        self.assertEqual((code, data['status'], data['validation']), (1, 'failed', 'NOT_RUN'))
        self.assertIn('another Java memory than the runs', data['error'])
        self.assertNotIn('VALIDATED', printed)
        self.assertNotIn('To use it', printed)
        self.assertFalse({'files', 'production'} & set(data))

    def test_a_record_that_changes_after_the_end_gets_a_new_hash(self):
        """Whoever changes the record of an ended run: a later command must not think that somebody else has changed it."""
        def broken(metadata): raise ValueError('nobody listens')
        code, folder, data, _ = make(self.base/'x', score=level(HO4=.8, FirstFit=2.), on_complete=broken)
        self.assertEqual((code, data['status'], data['exit_code'], data['error']), (1, 'failed', 1, 'Completion presentation failed: nobody listens'))
        tuning_record.unchanged(folder, data)
        _, other, _, _ = make(self.base/'x', request(master_seed=2))
        told = lattora_jobs.failed(folder=other, code=9, error='The program that did this contradicts its own record.')
        data = json.loads((other/'runner.json').read_text())
        self.assertEqual((data, data['status'], data['exit_code']), (told, 'failed', 9))
        tuning_record.unchanged(other, data)
        for document, earlier in ((request(), folder), (request(master_seed=2), other)):         # Their tests were made, and that is sure.
            data = make(self.base/'x', document, options=('--populations', '4'))[2]
            self.assertEqual((data['tested_before'], data['not_checked']), ([earlier.name], []))

    def test_a_full_disk_keeps_the_last_status(self):
        """The record of a run with many populations or hosts with names is large, and it grows with every part. The room for the last one grows with it."""
        document = request()
        named = {**document, 'hosts': [{**document['hosts'][0], 'count': 300, 'names': [f'rack-{number:03d}.example.com' for number in range(300)]}]}
        for name, config, populations in (('small', document, '4'), ('large', named, MANY)):
            with self.subTest(name), Disk(self.base/name) as disk:
                def full(stage, command):       # The test has begun, and from now on nothing fits any more.
                    if stage == 'evaluation-validation':
                        disk.size = disk.used()
                code, folder, data, _ = make(self.base/name, config, options=('--populations', populations), before=full)
                self.assertEqual((code, data['status'], data['exit_code'], data['error_code'], data['validation']), (1, 'failed', 1, 'DISK_LOW', 'NOT_RUN'))
                self.assertEqual((folder/'runner.json').stat().st_size > shared.RESERVE_BYTES, name == 'large')
                self.assertFalse((folder/shared.RESERVE).exists())
                self.assertEqual(runs.problem(runs.read(folder)).code, 'DISK_LOW')
                disk.size = ROOMY               # There is space again, and the next run knows that somebody can have seen this test.
                code, _, data, _ = make(self.base/name, config, options=('--populations', '6'))
                self.assertEqual((code, data['tested_before'], data['not_checked']), (0, [folder.name], []))

    def test_a_run_that_does_not_reach_its_end_has_no_result(self):
        def stop(where, how):
            def before(stage, command):
                if stage == where:
                    return how(command)
            return before

        def interrupted(command): raise shared.Interrupted(signal.SIGINT)
        def late(command): raise shared.DeadlineExceeded('Shared experiment deadline exceeded')
        def full(command): raise OSError(28, 'No space left on device')
        for name, before, expected in (('stopped', stop('evaluation', interrupted), (130, 'interrupted')), ('late', stop('tuning', late), (124, 'timeout')),
                                       ('disk', stop('evaluation', full), (1, 'failed')), ('check', stop('tuning-validation', lambda command: 1), (1, 'failed')),
                                       ('last check', stop('evaluation-validation', lambda command: 1), (1, 'failed')),
                                       ('heap', stop('tuning', lambda command: 3), (3, 'failed')), ('heap in the test', stop('evaluation', lambda command: 3), (3, 'failed'))):
            with self.subTest(name):
                code, folder, data, printed = make(self.base/name, before=before)
                self.assertEqual((code, data['status'], data['validation'], data['exit_code']), (*expected, 'NOT_RUN', code))
                self.assertNotIn('To use it', printed)
                self.assertNotIn('files', data)
                self.assertFalse((folder/runner.RESULT).exists() and name != 'last check')
                with self.assertRaises(ValueError):
                    run_validation._inspect(folder)

    def test_a_disk_that_fills_during_a_check_does_not_call_the_result_wrong(self):
        """Also for a scenario run, whose checker is that of the parts."""
        for stage in ('tuning-validation', 'evaluation-validation', 'production-validation'):
            for said, exit_code, expected in (('', 120, 'DISK_LOW'), ('INVALID: another score', 1, 'VALIDATION_FAILED')):
                def before(now, command):
                    if now != stage:
                        return None
                    return exit_code, said
                with self.subTest(stage=stage, expected=expected):
                    code, folder, data, printed = make(self.base/f'{stage} {expected}', before=before, module=scenario if stage.startswith('production') else runner)
                    self.assertEqual((1, 1, 'failed', expected, 'NOT_RUN'), (code, data['exit_code'], data['status'], data['error_code'], data['validation']), data['error'])
                    self.assertNotIn('To use it', printed)
                    self.assertEqual(expected, runs.problem(runs.read(folder)).code)

    def test_the_test_starts_after_the_choice_is_written(self):
        seen = []

        def before(stage, command):
            if stage == 'evaluation':
                seen.append(sorted(self.base.glob('x/*/selection.json')))
        _, folder, _, _ = make(self.base/'x', before=before)
        self.assertTrue(seen and all(found == [folder/runner.SELECTION] for found in seen))


class CheckerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix='tuning check ')
        cls.addClassCleanup(temporary.cleanup)
        _, cls.good, cls.data, _ = make(Path(temporary.name)/'good', score=level(HO4=.8, GA18=.9, FirstFit=2.))

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='tuning check ')
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve()/'run'
        shutil.copytree(self.good, self.folder)

    def refused(self, words):
        with self.assertRaisesRegex(ValueError, words):
            validator.validate(self.folder, parts=False)

    def change(self, name, how):
        path = self.folder/name
        document = json.loads(path.read_text())
        how(document)
        path.write_bytes(runner.file_bytes(document))

    def seal(self, *names):
        """Makes the hashes in the later files fit again, as somebody would who wants to hide a change."""
        if runner.PLAN in names:
            self.change(runner.SELECTION, lambda document: document.update(plan_sha256=shared.sha256(self.folder/runner.PLAN)))
        self.change(runner.RESULT, lambda document: document.update(plan_sha256=shared.sha256(self.folder/runner.PLAN), selection_sha256=shared.sha256(self.folder/runner.SELECTION)))

    def part(self, name):
        run, = (self.folder/name/'artifacts').iterdir()
        return run

    def rewrite(self, name, inner, how):
        """Changes one file of a part and its hash in run.json."""
        run = self.part(name)
        path = run/inner
        path.write_text(how(path.read_text()))
        manifest = json.loads((run/'run.json').read_text())
        manifest['files'][inner] = shared.sha256(path)
        (run/'run.json').write_text(json.dumps(manifest))

    def test_an_unchanged_run_is_valid(self):
        self.assertEqual(validator.validate(self.folder, parts=False), 'plan, choice and test follow from 7 runs')

    def test_the_checker_shares_no_code_with_the_runner(self):
        code = 'import sys, tuning_validator; print(*sorted({"tuning_runner", "tuning_text", "report_stats", "report_tuning"} & set(sys.modules)))'
        found = subprocess.run([sys.executable, '-B', '-c', code], cwd=Path(validator.__file__).parent, capture_output=True, text=True, check=True)
        self.assertEqual(found.stdout.strip(), '')

    def test_a_changed_plan_is_refused(self):
        def swap(document):
            sets = document['sets']
            sets['evaluation']['workloads'][0] = sets['tuning']['workloads'][0]
        for name, how, words in (
                ('seed', lambda document: document['config'].update(master_seed=7), 'another configuration'), ('workload twice', swap, 'occurs twice'),
                ('fewer workloads', lambda document: document['sets']['tuning']['workloads'].pop(), 'wrong number of workloads'),
                ('setting', lambda document: document['settings'].pop(0), 'plan.json'), ('tries', lambda document: document['settings'][0].update(tries=1), 'plan.json'),
                ('rules', lambda document: document['rules_of_use'].pop(), 'plan.json'), ('statistics', lambda document: document['statistics'].update(practical_percent=0), 'plan.json'),
                ('new key', lambda document: document.update(note='x'), 'plan.json'), ('populations', lambda document: document.update(populations=[4]), 'plan.json'),
                ('version', lambda document: document.update(tuning_version=2), 'plan.json')):
            with self.subTest(name):
                shutil.copy(self.good/runner.PLAN, self.folder/runner.PLAN)
                self.change(runner.PLAN, how)
                self.seal(runner.PLAN)
                self.refused(words)

    def test_a_run_must_say_which_others_have_tested_on_its_workloads(self):
        for name in tuning_text.EARLIER:
            self.assertEqual(json.loads((self.folder/'runner.json').read_text())[name], [])
            for value in (None, 'tuning-x', [1], [''], ['tuning-x'] * 2, {}):
                self.change('runner.json', lambda document: document.update({name: value}))
                with self.subTest(name=name, value=value):
                    self.refused(name)
            self.change('runner.json', lambda document: document.pop(name))
            self.refused(name)
            self.change('runner.json', lambda document: document.update({name: ['tuning-x']}))
            validator.validate(self.folder, parts=False)

    def test_another_configuration_is_refused(self):
        self.change('tuning-request.json', lambda document: document.update(master_seed=7))
        self.refused('another configuration')

    def test_a_changed_choice_is_refused(self):
        def other(document): document['settings'][0].update({key: document['settings'][0]['candidates'][0][key] for key in ('population', 'iterations', 'default', 'tries')})
        for name, how in (('choice', other), ('number', lambda document: document['settings'][0]['candidates'][0].update(mean_percent=-50.)),
                          ('method', lambda document: document['best_tuned'].update(algorithm='GA')), ('rule', lambda document: document['best_rule'].update(algorithm='FirstFit')),
                          ('runs', lambda document: document['runs'].pop()), ('missing', lambda document: document['settings'][1].update(candidates=[])),
                          ('plan', lambda document: document.update(plan_sha256='0' * 64))):
            with self.subTest(name):
                shutil.copy(self.good/runner.SELECTION, self.folder/runner.SELECTION)
                self.change(runner.SELECTION, how)
                self.change(runner.RESULT, lambda document: document.update(selection_sha256=shared.sha256(self.folder/runner.SELECTION)))
                self.refused('selection.json')

    def test_a_changed_result_is_refused(self):
        for name, how in (('use', lambda document: document['use'].update(population=18)), ('reason', lambda document: document['use'].update(because='BETTER_METHOD')),
                          ('decision', lambda document: document['comparisons'][1].update(decision='NO_CLAIM')), ('interval', lambda document: document['comparisons'][0].update(low_percent=-90.)),
                          ('mean', lambda document: document['comparisons'][0].update(mean_percent=-90.)), ('chance', lambda document: document['comparisons'][0].update(sign_test_p_holm=0.)),
                          ('left out', lambda document: document['comparisons'].pop(1)), ('score', lambda document: document['methods'][0].update(mean_score=.1)),
                          ('unplaced', lambda document: document['methods'][0].update(without_placement=1)), ('tries', lambda document: document['evaluations'].update(tuning=1)),
                          ('truth value', lambda document: document['methods'][0].update(without_placement=False)), ('selection', lambda document: document.update(selection_sha256='0' * 64))):
            with self.subTest(name):
                shutil.copy(self.good/runner.RESULT, self.folder/runner.RESULT)
                self.change(runner.RESULT, how)
                self.refused('result.json')

    def test_changed_cases_are_refused_even_with_a_new_hash(self):
        """Another score in a set gives another choice or another test. Without a new hash, already the file is refused."""
        for name, words in (('tuning/N10T10', 'selection.json'), ('evaluation/N10T10', 'result.json')):
            run = self.part(name)/'raw/cases.csv'
            text = run.read_text()
            row = next(line for line in text.splitlines() if line.startswith('HO,3,'))
            run.write_text(text.replace(row, 'HO,3,10,RUN_OK,0.123'))
            with self.subTest(name):
                self.refused('cases.csv has changed')
                self.rewrite(name, 'raw/cases.csv', lambda changed: changed)
                self.refused(words)
            run.write_text(text)
            self.rewrite(name, 'raw/cases.csv', lambda changed: changed)

    def test_other_workloads_engines_configurations_and_runs_are_refused(self):
        name = 'evaluation/N10T10'

        def workload(): self.rewrite(name, 'scenarios/replication-3.json', lambda text: json.dumps((lambda spec: (spec['inputs']['vms'][0].update(ramMiB=1), spec)[1])(json.loads(text))))
        def engine(): (self.folder/'tuning.jar').write_bytes(b'another engine')
        def settings():
            path = self.folder/name/'scenario-request.json'
            path.write_bytes(path.read_bytes().replace(b'"population": 10', b'"population": 12'))
        def more(): shutil.copytree(self.folder/name, self.folder/'evaluation/N2T51')
        def hidden(): shutil.copytree(self.part(name), self.folder/'other/scenario-x')
        def twice(): shutil.copytree(self.part(name), self.folder/name/'artifacts/scenario-second')
        def fewer(): shutil.rmtree(self.folder/'tuning/N2T51')
        def unfinished(): (lambda path: path.write_text(path.read_text().replace('"COMPLETE"', '"FAILED"')))(self.part(name)/'run.json')
        for how, words in ((workload, 'workload 3 is not the planned one'), (engine, 'another engine'), (settings, 'another configuration'), (more, 'not those that were planned'),
                           (hidden, 'belong to no part'), (twice, 'exactly one run'), (fewer, 'not those that were planned'), (unfinished, 'is not complete')):
            with self.subTest(how.__name__):
                shutil.rmtree(self.folder)
                shutil.copytree(self.good, self.folder)
                how()
                self.refused(words)

    def test_a_damaged_or_missing_file_is_refused_in_one_line(self):
        for name in (*runner.FILES, 'tuning-request.json', 'tuning.jar'):
            for data in (None, b'', b'[]', b'{"tuning_version": 1}', b'\xff'):
                if name == 'tuning.jar' and data is None:
                    continue
                with self.subTest(name=name, data=data):
                    shutil.rmtree(self.folder)
                    shutil.copytree(self.good, self.folder)
                    (self.folder/name).write_bytes(data) if data is not None else (self.folder/name).unlink()
                    with redirect_stderr(io.StringIO()) as errors, redirect_stdout(io.StringIO()), patch.object(sys, 'argv', ['tuning_validator.py', str(self.folder), '--without-parts']):
                        self.assertEqual(validator.main(), 1)
                    self.assertRegex(errors.getvalue(), r'\AINVALID: .+\n\Z')

    def test_lattora_validate_needs_the_files_and_every_part(self):
        self.change('runner.json', lambda document: [entry.update(run_directory=str(self.part(entry['directory']))) for entry in document['parts']])
        self.change('runner.json', lambda document: document.update(output_directory=str(self.folder), request_file=str(self.folder/'tuning-request.json')))
        self.change('runner.json', tuning_record.seal)
        with patch.object(cloudsim_results, 'build_result_summary'):
            targets = run_validation._inspect(self.folder)
        self.assertIn('tuning', str(targets))
        self.assertEqual(str(targets).count('scenario-made-up'), 7)
        self.change('runner.json', lambda document: document['parts'][0].update(cases=90001))
        with self.assertRaisesRegex(ValueError, 'runner.json has changed'):
            run_validation._inspect(self.folder)
        self.change('runner.json', tuning_record.seal)
        with self.assertRaisesRegex(ValueError, 'tuning/N2T51: cases is 90001, but must be 20'):
            run_validation._inspect(self.folder)
        self.change('runner.json', lambda document: document['parts'][0].update(cases=20))
        self.change('runner.json', tuning_record.seal)
        self.change(runner.RESULT, lambda document: document['use'].update(population=18))
        with self.assertRaisesRegex(ValueError, 'the choice or the result has changed'):
            run_validation._inspect(self.folder)


class PlanTest(unittest.TestCase):
    def refused(self, document, words, *populations):
        with self.assertRaisesRegex(scenario.ConfigError, words):
            runner.look(runner.make_plan(document, list(populations) or None))

    def test_the_populations_around_the_default_use_the_same_work(self):
        for optimizer, expected in (((20, 20), [4, 10, 20, 38, 122]), ((10, 4), None), ((2, 100), None), ((50, 100), None)):
            plan = runner.make_plan(request(optimizer=dict(zip(('population', 'iterations'), optimizer))))
            settings = plan['settings']
            if expected:
                self.assertEqual([setting['population'] for setting in settings], expected)
            most = next(setting['tries'] for setting in settings if setting['default'])
            self.assertEqual([setting['population'] for setting in settings if setting['default']], [optimizer[0]])
            for setting in settings:
                self.assertEqual(setting['tries'], setting['population'] * (1 + 3 * setting['iterations']))
                self.assertTrue(.9 * most <= setting['tries'] <= most, setting)

    def test_no_workload_of_the_choice_is_in_the_test(self):
        plan, _ = runner.look(runner.make_plan(request(replications=12)))
        both = [value for part in runner.SETS for value in plan['sets'][part]['workloads']]
        self.assertEqual(len(set(both)), 24)
        self.assertEqual([runs['name'] for runs in plan['sets'].values()], ['mine.tuning', 'mine.evaluation'])

    def test_what_cannot_be_tuned_is_refused_before_the_start(self):
        self.refused(request(replications=9), 'at least 10 for tuning. "--set replications=30"')
        self.refused(request(name='a' * 54), 'at most 53 characters')
        self.refused({key: value for key, value in request(algorithms=['FirstFit']).items() if key != 'optimizer'}, 'nothing to tune')
        self.refused(scenario.preset_config('known-answer-inventory') | {'replications': 10}, 'list of single VMs')
        self.refused(scenario.preset_config('known-answer-tight') | {'replications': 10}, 'draws the same VMs twice')
        self.refused(request(optimizer={'population': 2, 'iterations': 1}), 'no other population to try')
        self.refused(request(), 'even number', 5)
        self.refused(request(), 'would not be a fair comparison. The nearest that can: ', 60)
        self.refused(request(), 'only the default', 10)
        for text in ('', '4,', '4,x', '4,4', ' 4', '-4', ','.join(map(str, range(2, 44, 2)))):
            with self.subTest(text=text), self.assertRaises(runner.argparse.ArgumentTypeError):
                runner.population_list(text)

    def test_the_nearest_population_that_can_be_used_is_found_without_a_search(self):
        for tries in (*range(7, 200, 13), 411):
            for population in range(2, tries + 40, 2):
                around = [number for number in range(2, tries // 4 + 2, 2) if runner.usable(number, tries)]
                expected = max((number for number in around if number < population), default=None), min((number for number in around if number > population), default=None)
                self.assertEqual(runner.nearest(population, tries), expected, (population, tries))
        begun = time.monotonic()
        for population in (2, 10 ** 6, 3 * 10 ** 8, 10 ** 10 - 2):
            runner.nearest(population, 2 ** 31 - 1)
        self.assertLess(time.monotonic() - begun, 1)

    def test_a_very_large_plan_is_only_looked_at_before_the_start(self):
        """However many workloads there are, only a few VMs are drawn. The number is counted here, because a time depends on the computer."""
        host = scenario.preset_config('heterogeneous-hosts')['hosts'][0]
        vms = scenario.preset_config('heterogeneous-hosts')['vms']
        for replications, count, hosts in ((10000, 9999, 5000), (10000, 100000, 21000), (10000, 21000, 99000), (10000, 40, 20), (10000, 1000, 1000)):
            with self.subTest(vms=count, hosts=hosts), patch.object(scenario, '_vm_values', side_effect=scenario._vm_values) as draws, patch.object(scenario, 'witness', side_effect=scenario.witness) as tried:
                plan, seen = runner.look(runner.make_plan(request(replications=replications, hosts=[{**host, 'count': hosts}], vms={**vms, 'count': count})))
                self.assertFalse(runner.is_drawn(plan))
                self.assertLessEqual(draws.call_count * (count + hosts), 3 * max(runner.LOOK_ITEMS, count + hosts))
                self.assertLessEqual(tried.call_count * count * hosts, runner.LOOK_PAIRS)
                self.assertEqual(seen, {'proof': None, 'feasible': 'unknown'})
                self.assertIn('10,000 workloads for the choice', tuning_text.plan_line(runner.planned_work(plan)))
        _, seen = runner.look(runner.make_plan(request(replications=10000, hosts=[host], vms={**vms, 'count': 100000})))
        self.assertIn('exceeds total host pes capacity', seen['proof']['reason'])

    def test_a_plan_that_is_drawn_in_the_run_is_the_same(self):
        with tempfile.TemporaryDirectory() as folder:
            _, before, _, _ = make(Path(folder)/'x')
            states = []
            with patch.object(runner, 'LOOK_ITEMS', 1):
                options = runner.parse_args(['--config', str(before/'tuning-request.json')])
                self.assertFalse(runner.is_drawn(options.plan))
                self.assertEqual(tuning_earlier.warnings(options), [])
                options.output_dir = Path(folder)/'x'
                self.assertIn(f'{before.name} has the same plan', ' '.join(tuning_earlier.warnings(options)))        # It is known although the workloads are not.
                _, folder_of_other, _, _ = make(Path(folder)/'x', options=('--populations', '4'))
                self.assertIn(f'{folder_of_other.name} has tested', ' '.join(tuning_earlier.warnings(options)))
                _, after, data, _ = make(Path(folder)/'y')
                self.assertEqual((before/runner.PLAN).read_bytes(), (after/runner.PLAN).read_bytes())
                self.assertEqual((before/runner.RESULT).read_bytes(), (after/runner.RESULT).read_bytes())
                # It can be stopped there, and what is only found there has the same code as before the start.
                real = shared.ProcessControl.check
                def cancelled(control, deadline=None):
                    states.append(json.loads((control.root/'runner.json').read_text())['status'])
                    if len(states) > 3:
                        control.signum = signal.SIGINT
                    real(control, deadline)
                with patch.object(shared.ProcessControl, 'check', cancelled):
                    code, stopped, data, _ = make(Path(folder)/'z')
                self.assertEqual((code, data['status'], states, (stopped/runner.PLAN).exists()), (130, 'interrupted', ['workloads'] * 4, False))
                code, _, data, _ = make(Path(folder)/'v', scenario.preset_config('known-answer-tight') | {'replications': 10})
                self.assertEqual((code, data['error_code'], 'draws the same VMs twice' in data['error']), (1, 'CONFIG_INVALID', True))
                needed = [sum(vm['pes'] for vm in scenario.generated_inputs(scenario.resolve_config(request(name='mine.tuning', master_seed=1)), number)[0]['vms']) for number in range(10)]
                self.assertLess(needed[0], max(needed))
                small = request(master_seed=1, hosts=[{**request()['hosts'][0], 'count': 1, 'pes': needed[0], 'ram_mib': 10 ** 6, 'bw_mbps': 10 ** 6}])          # Only the first workload fits.
                _, seen = runner.look(runner.make_plan(small))
                self.assertIsNone(seen['proof'])
                code, _, data, _ = make(Path(folder)/'w', small)
                self.assertEqual((data['error_code'], data['feasibility'][0]['kind'], data['parts']), ('INFEASIBLE', 'INFEASIBLE_PROVED', []))

    def test_the_work_in_the_preview_is_never_exceeded(self):
        plan = runner.make_plan(request())
        work = runner.planned_work(plan)
        with tempfile.TemporaryDirectory() as folder:
            for number, levels in enumerate(({}, {'HO4': .8, 'GA18': .8})):
                _, _, data, _ = make(Path(folder)/str(number), score=level(**levels))
                for name in ('expected_runs', 'expected_cases', 'expected_evaluations'):
                    self.assertLessEqual(data['planned_work'][name], work[name])
        self.assertEqual(data['planned_work']['expected_runs'], work['expected_runs'])
        self.assertRegex(tuning_text.plan_line(work), r'^7 runs at most, [0-9,]+ tries at most, roughly [0-9]+ s and [0-9]+ MiB of disk: 10 workloads for the choice and 10 others for the test$')


if __name__ == '__main__':
    unittest.main()
