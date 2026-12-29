"""Dynamic validator: a run written by the model validates; changed and rehashed evidence does not."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import dynamic_model as model
import dynamic_validator as validator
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
