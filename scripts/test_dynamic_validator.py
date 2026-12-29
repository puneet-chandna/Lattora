"""Dynamic validator: a run written by the model validates; changed and rehashed evidence does not."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import dynamic_model as model
import dynamic_validator as validator
import search_replay
from test_dynamic_model import HOST, HandCaseTest, config, trace

RUN_ID = 'dynamic-01234567-89ab-cdef-0123-456789abcdef'
GENERATE = {'vms': 60, 'gap_ms': {'min': 0, 'max': 1500}, 'run_ms': {'min': 2000, 'max': 30000}, 'pes': [1, 1, 2, 4],
            'mips_per_pe': [500, 1000], 'ram_mib': [512, 1024, 4096], 'bw_mbps': [10], 'storage_mib': [100]}


def busy_config():
    """Two replications on mixed hosts with waiting, rejections, boots, and moves that end in several ways."""
    document = config(moves={'replan_every_ms': 5000, 'move_price_j_per_gib': 10}, replications=2, horizon_ms=100000, unused_hosts='off',
                      max_wait_ms=4000, arrival_rule='BestFit')
    del document['trace']
    first = dict(HOST, count=3, boot_ms=2000, boot_w=120)
    return {**document, 'generate': GENERATE,
            'hosts': [first, dict(first, count=2, pes=6, max_w=260, migration_mib_per_s=300, boot_ms=0)]}


def search_config():
    """One replication on eight hosts with all searches. Copying takes up to 32 s, so many moves outlive several rounds."""
    document = busy_config()
    document['hosts'][0]['count'], document['hosts'][1]['count'] = 5, 3
    return {**document, 'replications': 1, 'replanners': ['None', 'HO', 'GA', 'RandomSearch', 'RuleStartHO'], 'move_price_j_per_gib': 0,
            'optimizer': {'population': 4, 'iterations': 2},
            'generate': {**GENERATE, 'run_ms': {'min': 5000, 'max': 60000}, 'ram_mib': [512, 2048, 4096]}}


def write_run(directory, document, supplied=None):
    """A complete run directory whose results come from the Python model."""
    (directory / 'config').mkdir(parents=True)
    (directory / 'timing').mkdir()
    requested = directory / 'config/requested.json'
    requested.write_text(json.dumps(document, indent=1))
    resolved = model.read_config(requested)
    (directory / 'config/resolved.json').write_text(json.dumps(resolved))
    model.write_results(resolved, directory, supplied)
    rounds = [line.split(',')[:3] for line in (directory / 'raw/rounds.csv').read_text().splitlines()[1:]]
    (directory / 'timing/decisions.csv').write_text(
        '\n'.join([validator.HEADERS['timing/decisions.csv'], *(','.join([*row, '1234']) for row in rounds)]) + '\n')
    cases = resolved['replications'] * len(resolved['replanners'])
    manifest = dict(experiment_kind='dynamic', dynamic_schema_version=1, protocol='dynamic_v1', run_id=RUN_ID,
                    config_name=resolved['name'], config_sha256=hashlib.sha256(requested.read_bytes()).hexdigest(),
                    master_seed=resolved['master_seed'], resolved_config=resolved, state='COMPLETE', error=None,
                    started_at='2026-12-29T10:00:00.5Z', finished_at='2026-12-29T10:00:01Z', expected_cases=cases,
                    completed_cases=cases, model_limits='limits', evidence_limit='limit', cloudsim_version='8.5.7',
                    source_version='development (unpackaged)', artifact_sha256=None, git_revision='unknown', git_dirty=True,
                    java_version='25', os='Linux', arch='amd64', max_heap_bytes=1, execution_workers=1)
    (directory / 'run.json').write_text(json.dumps(manifest))
    (directory / 'progress.json').write_text(json.dumps(
        {**{key: manifest[key] for key in validator.PROGRESS_KEYS}, 'current_case': None}))
    rehash(directory)


def rehash(directory):
    manifest = json.loads((directory / 'run.json').read_text())
    manifest['files'] = {path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                         for path in directory.rglob('*') if path.is_file() and path.name not in ('run.json', 'progress.json')}
    (directory / 'run.json').write_text(json.dumps(manifest))


class ValidRunTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name) / 'run'

    def test_a_generated_run(self):
        write_run(self.directory, busy_config())
        self.assertIn('REPEATED 4 of 4 cases', validator.validate(self.directory))
        moves = (self.directory / 'raw/moves.csv').read_text()
        cases = [line.split(',') for line in (self.directory / 'raw/cases.csv').read_text().splitlines()]
        for result in ('DONE', 'ABORTED', 'DROPPED'):
            self.assertIn(',' + result + '\n', moves)
        for column in ('boots', 'finished', 'rejected', 'violations'):
            self.assertGreater(int(cases[2][cases[0].index(column)]), 0, column)

    def test_the_hand_cases(self):
        contention = ((0, 60000, 4, 10), (20000, 30000, 4, 10), (30000, 60000, 4, 10), (35000, 30000, 4, 10))
        for name, document, rows in [
                ('off', config(boot=(10000, 150)), ((5000, 60000, 2, 1024),)), ('idle', config(), ((5000, 60000, 2, 1024),)),
                ('contention', config(horizon_ms=120000), contention),
                ('pays', config(2, (0, 0), {}, horizon_ms=220000), HandCaseTest.MOVE_THAT_PAYS),
                ('cut', config(2, (0, 0), {}, horizon_ms=70000), HandCaseTest.MOVE_THAT_PAYS),
                ('aborted', config(2, (0, 0), {}, horizon_ms=220000), ((0, 40000, 3, 1024), (0, 61000, 1, 2048), (0, 200000, 2, 10))),
                ('rejected', config(2, (0, 0), {}, horizon_ms=120000), HandCaseTest.REJECTED_MOVE),
                ('booting at the horizon', config(boot=(200000, 150)), ((5000, 60000, 2, 1024),))]:
            with self.subTest(name=name):
                write_run(self.directory, document, trace(*rows))
                self.assertIn('supplied trace', validator.validate(self.directory))
                shutil.rmtree(self.directory)

    def test_command_output_and_exit_codes(self):
        write_run(self.directory, config(), trace((0, 1000, 1, 10)))
        for expected, text in ((0, 'VALID dynamic '), (1, 'INVALID: ')):
            output, errors = io.StringIO(), io.StringIO()
            with (patch('sys.argv', ['dynamic_validator.py', str(self.directory)]), contextlib.redirect_stdout(output),
                  contextlib.redirect_stderr(errors)):
                self.assertEqual(expected, validator.main())
            self.assertTrue((errors if expected else output).getvalue().startswith(text))
            (self.directory / 'raw/vms.csv').unlink(missing_ok=True)


class TamperTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.original = Path(folder.name) / 'original'
        write_run(cls.original, busy_config())

    def setUp(self):
        self.directory = self.original.with_name('changed')
        shutil.copytree(self.original, self.directory)
        self.addCleanup(shutil.rmtree, self.directory)

    def refused(self, message, again=True):
        if again:
            rehash(self.directory)
        with self.assertRaisesRegex(ValueError, message):
            validator.validate(self.directory)

    def change(self, path, edit):
        """Apply edit to the list of lines, header included."""
        file = self.directory / path
        lines = file.read_bytes().decode().split('\n')[:-1]
        result = edit(lines)
        file.write_bytes(('\n'.join(lines if result is None else result) + '\n').encode())

    def restore(self):
        shutil.rmtree(self.directory)
        shutil.copytree(self.original, self.directory)

    def test_every_column_of_every_raw_file(self):
        for path in model.HEADERS:
            for column, name in enumerate(model.HEADERS[path].split(',')):
                def edit(lines):
                    cells = lines[-1].split(',')
                    cells[column] = '7' if cells[column] != '7' else '8'
                    lines[-1] = ','.join(cells)
                with self.subTest(path=path, column=name):
                    self.change(path, edit)
                    self.refused(f'{path}: row [0-9]+ differs .* in {name}')
                    self.restore()

    def test_missing_extra_and_reordered_rows(self):
        for path in validator.HEADERS:
            for edit in (lambda lines: lines[:-1], lambda lines: lines + lines[-1:],
                         lambda lines: [lines[0], lines[2], lines[1], *lines[3:]], lambda lines: lines[1:],
                         lambda lines: [lines[0] + ',note', *lines[1:]], lambda lines: [line + '\r' for line in lines],
                         lambda lines: lines[:-1] + ['"' + lines[-1].replace(',', '",', 1)]):
                with self.subTest(path=path):
                    self.change(path, edit)
                    self.refused(path)
                    self.restore()
            with self.subTest(path=path, change='no final line feed'):
                file = self.directory / path
                file.write_bytes(file.read_bytes()[:-1])
                self.refused(path)
                self.restore()

    def test_decision_times_are_checked_but_not_compared(self):
        def last(value):
            return lambda lines: lines[:-1] + [lines[-1].rsplit(',', 1)[0] + ',' + value]
        self.change(validator.DECISIONS, last('0'))
        rehash(self.directory)
        validator.validate(self.directory)
        for value in ('-1', '1.5', '', str(1 << 63)):
            self.change(validator.DECISIONS, last(value))
            self.refused(validator.DECISIONS)

    def test_a_changed_generated_trace(self):
        def edit(lines):
            cells = lines[5].split(',')
            cells[2] = str(int(cells[2]) + 1)
            lines[5] = ','.join(cells)
        self.change('traces/replication-1.csv', edit)
        self.refused('replication-1.csv differs from the trace drawn from the seed')

    def test_configuration_files(self):
        resolved = json.loads((self.directory / 'config/resolved.json').read_text())
        resolved['migration_slowdown_percent'] = 11
        (self.directory / 'config/resolved.json').write_text(json.dumps(resolved))
        self.refused('config/resolved.json')
        self.restore()
        requested = self.directory / 'config/requested.json'
        requested.write_text(requested.read_text() + ' ')
        self.refused('config_sha256')
        self.restore()
        document = json.loads(requested.read_text())
        document['master_seed'] = 8
        requested.write_text(json.dumps(document))
        manifest = json.loads((self.directory / 'run.json').read_text())
        manifest['config_sha256'] = hashlib.sha256(requested.read_bytes()).hexdigest()
        (self.directory / 'run.json').write_text(json.dumps(manifest))
        self.refused('master_seed')

    def test_every_manifest_field(self):
        original = json.loads((self.directory / 'run.json').read_text())
        for key in original:
            changes = [{name: value for name, value in original.items() if name != key}, {**original, key: []}]
            if key in ('dynamic_schema_version', 'expected_cases', 'completed_cases', 'execution_workers'):
                changes += [{**original, key: True}, {**original, key: 5 if key != 'execution_workers' else 0}]
            for changed in changes:
                with self.subTest(key=key):
                    (self.directory / 'run.json').write_text(json.dumps(changed))
                    self.refused('.', again=False)
        for change in ({'state': 'RUNNING'}, {'error': {'code': 'X'}}, {'surprise': 1}, {'finished_at': '2026-12-29T09:00:00Z'},
                       {'run_id': 'dynamic-1'}, {'artifact_sha256': 'a' * 64}):
            with self.subTest(change=change):
                (self.directory / 'run.json').write_text(json.dumps({**original, **change}))
                self.refused('.', again=False)

    def test_progress(self):
        progress = json.loads((self.directory / 'progress.json').read_text())
        for change in ({'state': 'RUNNING'}, {'completed_cases': 3}, {'current_case': {}}, {'surprise': 1}):
            (self.directory / 'progress.json').write_text(json.dumps({**progress, **change}))
            self.refused('progress.json')

    def test_hashes_and_unlisted_files(self):
        self.change(validator.DECISIONS, lambda lines: lines[:-1] + [lines[-1] + '9'])
        self.refused('Hash mismatch: timing/decisions.csv', again=False)
        self.restore()
        for path in ('notes.txt', 'raw/extra.csv'):
            (self.directory / path).write_text('x')
            self.refused(path)
            self.restore()
        (self.directory / 'empty').mkdir()
        self.refused('empty')
        self.restore()
        (self.directory / 'traces/replication-1.csv').unlink()
        self.refused('replication-1.csv')


def undecided(search):
    search.initial()
    raise search_replay.Inconclusive('a last bit decides')


class SearchRunTest(TamperTest):
    """Runs with searches, repeated or only checked. Every test of TamperTest runs here again with all rounds only checked."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.original = Path(folder.name) / 'original'
        write_run(cls.original, search_config())

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(validator, 'STEP_LIMIT', 0))

    # These do not depend on the re-planner.
    test_a_changed_generated_trace = test_configuration_files = test_every_manifest_field = test_progress = None
    test_hashes_and_unlisted_files = None

    def test_every_column_of_every_raw_file(self):
        for path in model.HEADERS:
            for column, name in enumerate(model.HEADERS[path].split(',')):
                def edit(lines):
                    cells = lines[-1].split(',')
                    cells[column] = '7' if cells[column] != '7' else '8'
                    lines[-1] = ','.join(cells)
                with self.subTest(path=path, column=name):
                    self.change(path, edit)
                    self.refused(path)
                    self.restore()

    def forge(self, change):
        """A complete, consistent run in which the first possible plan is replaced by change(search_round, plan)."""
        search, done = model.SearchRound.search, []

        def other(search_round, ranges=True):
            plan = search(search_round, ranges)
            changed = None if done or not plan else change(search_round, plan)
            if changed is None:
                return plan
            done.append(f'0,{search_round.algorithm},{search_round.number}')
            return changed
        shutil.rmtree(self.directory)
        with patch.object(model.SearchRound, 'search', other):
            write_run(self.directory, search_config())
        self.assertTrue(done)
        return done[0]

    def test_the_output_says_what_was_repeated(self):
        limited = validator.validate(self.directory)
        rounds = int(re.search('0 repeated, ([0-9]+) only checked', limited)[1])
        self.assertGreater(rounds, 30)
        rows = [line.split(',') for line in (self.directory / 'raw/moves.csv').read_text().splitlines()[1:]]
        # Plans are read past the moves of later rounds.
        self.assertTrue(any(int(row[2]) > int(later[2]) and row[1] == later[1] for row, later in zip(rows, rows[1:])))
        self.assertRegex(limited, f'^REPEATED 1 of 5 cases .* and 4 by .* checked .{rounds} above the step limit')
        everything = f'REPEATED 5 of 5 cases with equal rows; search rounds: {rounds} repeated, 0 only checked; traces drawn again'
        self.assertEqual(everything, validator.validate(self.directory, replay=True))
        with patch.object(validator, 'STEP_LIMIT', 20_000_000):
            self.assertEqual(everything, validator.validate(self.directory))

    def test_a_small_step_limit_is_spread_over_the_run(self):
        seen, search = [], model.SearchRound.search

        def noted(search_round, ranges=True):
            seen.append((search_round.algorithm, search_round.number))
            return search(search_round, ranges)
        with patch.object(validator, 'STEP_LIMIT', 10000), patch.object(model.SearchRound, 'search', noted):
            status = validator.validate(self.directory)
        repeated, checked = map(int, re.search('([0-9]+) repeated, ([0-9]+) only checked', status).groups())
        self.assertEqual(repeated, len(seen))
        self.assertGreater(checked, 0)
        self.assertEqual(set(model.SEARCHES), {name for name, _ in seen})

    def test_the_step_limit_counts_the_whole_population_of_ho(self):
        # Every member of HO averages over the population, so 10000 members need about a minute even for one iteration.
        resolved = {'replications': 1, 'horizon_ms': 70000, 'replan_every_ms': 60000, 'replanners': ['None', 'HO', 'GA', 'RuleStartHO'],
                    'optimizer': {'population': 10000, 'iterations': 1}}
        with patch.object(validator, 'STEP_LIMIT', 20_000_000):
            for name, repeated in (('GA', True), ('HO', False), ('RuleStartHO', False)):
                with self.subTest(name=name):
                    search_round = SimpleNamespace(algorithm=name, vms=[None] * 30)
                    self.assertEqual(validator.Searches(resolved, {}, False).affordable(search_round), repeated)
                    self.assertTrue(validator.Searches(resolved, {}, True).affordable(search_round))
            # With one VM there is little to average, but drawing the members to average takes just as long.
            for name in ('HO', 'RuleStartHO'):
                search_round = SimpleNamespace(algorithm=name, vms=[None])
                self.assertFalse(validator.Searches(resolved, {}, False).affordable(search_round), name)

    def test_an_open_round_is_checked_and_the_others_are_still_repeated(self):
        with patch.dict(search_replay.SEARCHES, HO=undecided):
            status = validator.validate(self.directory, replay=True)
            self.assertRegex(status, '^REPEATED 4 of 5 .* [1-9][0-9]* repeated, ([0-9]+) only checked .\\1 a last bit decides.;')
            # Neither the open rounds nor anything after them may be wrong.
            for path, name, column in (('raw/rounds.csv', 'HO', 'score_plan_mj'), ('raw/moves.csv', 'HO', 'end_ms'),
                                       ('raw/vms.csv', 'HO', 'remaining_percent_ms'), ('raw/moves.csv', 'GA', 'target')):
                def edit(lines):
                    at = max(index for index, line in enumerate(lines) if line.split(',')[1] == name)
                    cells, position = lines[at].split(','), lines[0].split(',').index(column)
                    cells[position] = str(int(cells[position]) + 1)
                    lines[at] = ','.join(cells)
                with self.subTest(path=path, name=name):
                    self.change(path, edit)
                    rehash(self.directory)
                    with self.assertRaisesRegex(ValueError, f'{path}: row [0-9]+ differs .* in {column}'):
                        validator.validate(self.directory, replay=True)
                    self.restore()

    def test_another_allowed_plan_needs_a_repeated_round(self):
        name = self.forge(lambda search_round, plan: plan[:-1] if search_round.exact_score(plan[:-1]) < search_round.stay else None)
        self.assertIn('0 repeated', validator.validate(self.directory))
        for limit in (dict(replay=True), {}):
            with patch.object(validator, 'STEP_LIMIT', 20_000_000), self.assertRaisesRegex(ValueError, f'raw/rounds.csv: row .*{name},'):
                validator.validate(self.directory, **limit)

    def test_plans_that_are_not_allowed(self):
        def worse(search_round, plan):
            for vm in search_round.vms:
                for target in search_round.targets:
                    if search_round.allowed(vm, target, {}) and search_round.exact_score([(vm, target)]) >= search_round.stay:
                        return [(vm, target)]

        def off(search_round, plan):
            hosts = [host for host in search_round.case.hosts if host.state != model.ON]
            return [(plan[0][0], hosts[0])] if hosts else None

        def full(search_round, plan):
            return next(([(vm, target)] for vm in search_round.vms for target in search_round.targets
                         if target is not vm.host and not search_round.allowed(vm, target, {})), None)

        def moving(search_round, plan):
            return next(([(move.vm, plan[0][1])] for move in search_round.case.active.values()), None)
        for message, change in [
                ('not better than no moves', worse), ('not in VM ID order', lambda _, plan: plan[::-1] if len(plan) > 1 else None),
                ('host that is on', off), ('without room', full), ('not of a running VM', moving),
                ('its own host', lambda _, plan: [(plan[0][0], plan[0][0].host)])]:
            with self.subTest(message=message):
                name = self.forge(change)
                self.refused(f'^raw/moves.csv: round {name}: .*{message}')

    def forge_rule_start(self, name, change):
        """As forge, for the first round of this search in which Drain plans moves; change also receives Drain's score and moves."""
        def other(search_round, plan):
            _, score, _, moves = search_round.case.drain()
            return change(search_round, plan, score, moves) if search_round.algorithm == name and moves else None
        return self.forge(other)

    @staticmethod
    def between(search_round, plan, score, moves):
        """One allowed move that is better than none, but worse than the plan of Drain."""
        return next(([(vm, target)] for vm in search_round.vms for target in search_round.targets if search_round.allowed(vm, target, {})
                     and score < search_round.exact_score([(vm, target)]) < search_round.stay), None)

    def test_a_plan_worse_than_that_of_drain(self):
        for change in (self.between, lambda search_round, plan, score, moves: []):
            name = self.forge_rule_start('RuleStartHO', change)
            self.refused(f"^raw/moves.csv: round {name}: the plan is worse than Drain's")
            with self.assertRaisesRegex(ValueError, f'raw/rounds.csv: row .*{name},'):
                validator.validate(self.directory, replay=True)
            with patch.dict(search_replay.SEARCHES, RuleStartHO=undecided), self.assertRaisesRegex(ValueError, "worse than Drain's"):
                validator.validate(self.directory, replay=True)
            # The same is allowed for HO.
            self.forge_rule_start('HO', change)
            self.assertIn('; search rounds: 0 repeated', validator.validate(self.directory))

    def test_a_plan_with_too_many_moves(self):
        with patch.object(model.SearchRound, 'search', lambda search_round, ranges=True: []):
            document = {**search_config(), 'max_moves_per_round': 1}
            shutil.rmtree(self.directory)
            write_run(self.directory, document)

        def edit(lines):
            at = next(index for index, line in enumerate(lines) if line.startswith('0,GA,2,'))
            lines[at] = lines[at][:-1] + '2'
        self.change('raw/rounds.csv', edit)
        self.refused('^raw/rounds.csv: round 0,GA,2 plans more than 1 moves')

    def test_evaluations_and_scores_of_every_round(self):
        rows = [line.split(',') for line in (self.directory / 'raw/rounds.csv').read_text().splitlines()]
        at = next(index for index, row in enumerate(rows) if row[1] == 'HO' and row[7] not in ('0', 'moves_planned'))
        for column, name in ((4, 'evaluations'), (5, 'score_stay_mj'), (6, 'score_plan_mj'), (7, 'moves_planned')):
            for replay in (False, True):
                def edit(lines):
                    cells = lines[at].split(',')
                    cells[column] = str(int(cells[column]) - 1)
                    lines[at] = ','.join(cells)
                with self.subTest(column=name, replay=replay):
                    self.change('raw/rounds.csv', edit)
                    rehash(self.directory)
                    with self.assertRaises(ValueError) as caught:
                        validator.validate(self.directory, replay)
                    if name != 'moves_planned':
                        self.assertIn(name, str(caught.exception))
                    self.restore()


class SecondCalculationTest(unittest.TestCase):
    """The interval calculation finds wrong times on its own, without the repeated simulation."""

    def setUp(self):
        self.resolved = model.resolve(config(2, (1000, 50), {'replan_every_ms': 20000}, horizon_ms=60000))
        self.requests = model.parse_trace(trace((0, 5000, 3, 10), (0, 40000, 1, 2048), (0, 90000, 2, 4096), (2000, 9000, 4, 8000),
                                                (30000, 20000, 1, 10)), self.resolved)
        self.moves = []
        self.case = model.Simulation(self.resolved, self.requests, 'Drain', on_move=self.moves.append).run()
        self.vms = [validator.VmRow(*row) for row in self.case.vm_rows()]
        self.moves = [validator.MoveRow(*row) for row in self.moves]

    def recount(self, vms=None, moves=None, hosts=None, case=None):
        validator.recount(self.resolved, self.requests, vms or self.vms, moves or self.moves,
                          hosts or list(self.case.host_rows()), case or self.case.case_row('sha'))

    def test_the_real_times_agree(self):
        self.assertEqual(['DONE', 'DONE'], [move.result for move in self.moves])
        self.recount()

    def test_wrong_vm_times_are_found(self):
        for vm_id, row in enumerate(self.vms):
            for field in validator.VmRow._fields:
                value = getattr(row, field)
                for wrong in ({'status': ('FINISHED', 'REJECTED', 'UNFINISHED'), 'sla': ('OK', 'VIOLATION', 'UNDECIDED')}.get(field)
                              or ((value + 1, value - 1) if value else (1,))):
                    # VMs 0 and 1 are placed together, so the host's times do not show which came first: that takes
                    # the repeated simulation.
                    if wrong == value or field == 'placed_ms' and vm_id in (0, 1):
                        continue
                    with self.subTest(vm=vm_id, field=field, wrong=wrong):
                        changed = [*self.vms]
                        changed[vm_id] = row._replace(**{field: wrong})
                        with self.assertRaises((ValueError, TypeError, IndexError)):
                            self.recount(vms=changed)

    def test_wrong_moves_are_found(self):
        move = self.moves[0]
        for change in ({'vm_id': 2}, {'source': 1}, {'target': 0}, {'target': 2}, {'planned_ms': 19999}, {'start_ms': 20001}, {'end_ms': 36001},
                       {'start_ms': 20001, 'end_ms': 36001}, {'result': 'CUT'}, {'result': 'ABORTED'}, {'result': 'REJECTED'},
                       {'result': 'REJECTED', 'start_ms': None}, {'result': 'LOST'}, {'round': 2}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.recount(moves=[move._replace(**change), *self.moves[1:]])

    def test_wrong_totals_are_found(self):
        hosts = list(self.case.host_rows())
        for column in range(1, len(hosts[0])):
            changed = [tuple(value + (at == column) for at, value in enumerate(hosts[0])), *hosts[1:]]
            with self.subTest(host_column=column), self.assertRaisesRegex(ValueError, 'Host 0'):
                self.recount(hosts=changed)
        row = self.case.case_row('sha')
        names = validator.HEADERS['raw/cases.csv'].split(',')[2:]
        for column in range(3, len(row)):
            changed = tuple(value + 1 if at == column else value for at, value in enumerate(row))
            with self.subTest(case=names[column]), self.assertRaisesRegex(ValueError, names[column]):
                self.recount(case=changed)

    def test_a_target_over_capacity_during_a_move_is_found(self):
        # The target's RAM is full only because the move reserves it there as well.
        request = self.requests[2]._replace(ram_mib=8192)
        with self.assertRaisesRegex(ValueError, 'Host 1: over capacity at 20000 ms with VM 1'):
            self.requests = [*self.requests[:2], request, *self.requests[3:]]
            self.recount()


if __name__ == '__main__':
    unittest.main()
