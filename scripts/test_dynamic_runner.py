"""Dynamic runs through the command: checks before the start, presets, results, failure and cancelling."""
from contextlib import redirect_stderr, redirect_stdout
import csv
import io
import json
import os
from pathlib import Path
import re
import signal
import sys
import tempfile
import unittest
from unittest.mock import patch

import cloudsim
import dynamic_model as model
import dynamic_runner as runner
from test_dynamic_model import config, trace

shared = runner.shared
# Stands in for `java -jar`: the Python model writes the run, so these tests need no JAR.
ENGINE = '''
import hashlib, json, os, sys, time
from pathlib import Path
sys.path.insert(0, {scripts!r})
from test_dynamic_validator import RUN_ID, rehash, write_run
arguments = sys.argv[1:]
request, parent = (Path(arguments[arguments.index(flag) + 1]) for flag in ('--config', '--output-dir'))
mode = {mode!r}
if mode == 'refuse':
    print('CONFIG_ERROR: horizon_ms is wrong'); sys.exit(2)
document, run = json.loads(request.read_bytes()), parent/RUN_ID
trace = (request.parent/document['trace']['file']).read_bytes() if 'trace' in document else None
if mode == 'other trace':
    trace = trace.replace(b'40000', b'30000')
write_run(run, document, trace)
(run/'config/requested.json').write_bytes(request.read_bytes())
manifest = json.loads((run/'run.json').read_text())
manifest.update(config_sha256=hashlib.sha256(request.read_bytes()).hexdigest(), source_version='2.1.0', git_revision='a'*40,
                git_dirty=False, artifact_sha256=hashlib.sha256(Path(arguments[arguments.index('-jar') + 1]).read_bytes()).hexdigest())
def save(**changes):
    manifest.update(changes)
    (run/'run.json').write_text(json.dumps(manifest))
    progress = {{key: manifest[key] for key in ('experiment_kind', 'dynamic_schema_version', 'run_id', 'state', 'error', 'expected_cases', 'completed_cases')}}
    current = None if manifest['state'] == 'COMPLETE' else dict(replication=0, replanner='Drain', time_ms=3600000, horizon_ms=7200000)
    (run/'progress.json').write_text(json.dumps({{**progress, 'current_case': current}}))
if mode == 'altered':
    path = run/'raw/cases.csv'; path.write_text(path.read_text().replace(',None,', ',none,'))
save()
rehash(run)
manifest = json.loads((run/'run.json').read_text())
if mode in ('hang', 'stopped'):
    save(state='RUNNING', completed_cases=1)
if mode == 'hang':
    time.sleep(60)
if mode == 'broken':
    save(state='FAILED', error=dict(code='OUTPUT_ERROR', message='disk is full'), completed_cases=1); sys.exit(1)
'''


class Recorder:
    """Keeps every stage; `cancel_at` presses Ctrl+C when a stage shows up."""
    console = warning = None

    def __init__(self, cancel_at=None):
        self.stages, self.cancel_at = [], cancel_at

    def render(self, stage, progress=None, pid=None, force=False):
        self.stages.append((stage, progress or {}))
        if stage == self.cancel_at and pid:
            os.kill(os.getpid(), signal.SIGINT)

    def set_log(self, path): pass
    def poll(self, control): pass
    def close(self): pass


class DynamicRunnerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='dynamic runs ')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.output = self.base/'output'

    def write(self, document=None, rows=((0, 40000, 2, 1024), (500, 60000, 1, 2048))):
        """A configuration in its own folder whose trace path is relative to that folder."""
        folder = self.base/'my workload'
        (folder/'traces').mkdir(parents=True, exist_ok=True)
        document = document or config(moves={}, trace={'file': 'traces/vms.csv'})
        (folder/'traces/vms.csv').write_bytes(trace(*rows))
        path = folder/'dynamic.json'
        path.write_text(json.dumps(document, indent=3))
        return path

    def refused(self, path, code):
        with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as caught:
            runner.parse_args(['--config', str(path), '--output-dir', str(self.output)])
        self.assertEqual(caught.exception.code, code, errors.getvalue())
        self.assertFalse(self.output.exists())
        return errors.getvalue()

    def run_with(self, mode, *arguments, dashboard=None, late=lambda: None):
        """main() with the stand-in engine; returns exit code, printed text and the saved metadata. `late` is called just before the engine starts."""
        java = self.base/'java'
        java.write_text(f'#!/bin/sh\nexec "{sys.executable}" -B "{self.base}/engine.py" "$@"\n')
        java.chmod(0o755)
        (self.base/'engine.py').write_text(ENGINE.format(scripts=str(runner.ROOT/'scripts'), mode=mode))

        def provenance(control, metadata, outer, root): metadata.update(source_dirty=False, source_revision='a'*40)

        def artifact(args, metadata, control, outer, profile, root):
            jar = outer/f'{profile}.jar'
            jar.write_bytes(b'engine')
            late()
            return jar, jar
        with patch.object(shared, 'check_environment', return_value=(java, 4*1024**3)), patch.object(shared, 'require_memory'), \
             patch.object(shared, 'capture_provenance', side_effect=provenance), \
             patch.object(shared, 'prepare_artifact', side_effect=artifact), redirect_stdout(io.StringIO()) as printed:
            code = runner.main([*arguments, '--plain', '--output-dir', str(self.output)], dashboard=dashboard)
        campaign, = self.output.iterdir()
        return code, printed.getvalue(), campaign, json.loads((campaign/'runner.json').read_text())

    # Before the start

    def test_trace_path_is_relative_to_the_configuration_and_not_to_the_working_directory(self):
        path = self.write()
        args = runner.parse_args(['--config', str(path)])
        self.assertEqual((args.vms, args.config_path), (2, path))
        self.assertEqual(args.trace_sha256, shared.sha256(path.parent/'traces/vms.csv'))
        self.assertEqual(args.planned_work['hosts'], len(model.host_types(args.resolved)))
        previous = Path.cwd()
        self.addCleanup(os.chdir, previous)
        os.chdir(path.parent.parent)
        self.assertEqual(runner.parse_args(['--config', 'my workload/dynamic.json']).trace_sha256, args.trace_sha256)

    def test_linked_configuration_uses_the_folder_of_the_link_as_the_engine_does(self):
        path = self.write()
        (self.base/'link').mkdir()
        (self.base/'link/dynamic.json').symlink_to(path)
        self.assertIn(str(self.base/'link/traces/vms.csv'), self.refused(self.base/'link/dynamic.json', 1))

    def test_a_trace_that_is_too_long_is_not_read_to_its_end(self):
        path = self.write()
        with (path.parent/'traces/vms.csv').open('r+b') as file:
            file.truncate(1 << 40)          # a sparse file of 1 TiB
        self.assertRegex(self.refused(path, 2), 'trace row [0-9]+: ')
        longest = ','.join(['99999'] + [str(model.MAX_TIME_MS)] * 7) + '\n'
        self.assertEqual(model.MAX_TRACE_BYTES, len(','.join(model.TRACE_FIELDS)) + 1 + model.MAX_VMS * len(longest))

    def test_a_configuration_file_may_have_the_name_of_a_stress_preset(self):
        path = self.write()
        path.rename(path.with_name('tiny'))
        previous = Path.cwd()
        self.addCleanup(os.chdir, previous)
        os.chdir(path.parent)
        self.assertEqual(cloudsim.parse_args(['--profile', 'dynamic', '--config', 'tiny']).config, Path('tiny'))
        with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit):
            cloudsim.parse_args(['--profile', 'dynamic', '--config', 'small'])
        self.assertIn('small is a stress preset', errors.getvalue())

    def test_bad_configuration_or_trace_stops_before_any_output(self):
        path = self.write(rows=((0, 40000, 2, 1024), (0, 0, 1, 2048)))
        self.assertIn('trace row 3: run_ms', self.refused(path, 2))
        path = self.write(rows=((0, 40000, 2, 1 << 30),))
        self.assertIn('trace row 2: ram_mib does not fit any empty host', self.refused(path, 2))
        path = self.write(config(trace={'file': 'absent.csv'}))
        self.assertIn('trace file is missing or unreadable', self.refused(path, 1))
        self.assertIn('unknown field: bogus', self.refused(self.write(config(bogus=1)), 2))
        self.assertIn('config file is missing', self.refused(self.base/'absent.json', 1))
        # Every replication is drawn and checked, not only the first.
        generated = runner.preset_config('slow-moves')
        generated['horizon_ms'] = 15000000
        self.assertRegex(self.refused(self.write(generated), 2), r'generate, replication \d: trace row \d+: arrival_ms')

    def test_presets_resolve_and_plan(self):
        for name in runner.PRESETS:
            with self.subTest(preset=name):
                args = runner.parse_args(['--preset', name])
                self.assertEqual(args.resolved, model.resolve(json.loads(args.request)))
                self.assertEqual(args.planned_work['expected_cases'], {'day-planners': 18, 'recorded-cloud': 2}.get(name, 6))
                self.assertGreater(args.planned_work['planning_rounds']['Drain'], 50)
                self.assertEqual(args.planned_work['planning_rounds']['None'], 0)
                # 4 searches of 30 + 3 * 30 * 40 evaluations in 95 rounds of 3 replications.
                self.assertEqual((args.planned_work['evaluations_per_search'], args.planned_work['max_search_evaluations']),
                                 (3630, 4138200) if name == 'day-planners' else (0, 0))
        off, idle = (model.resolve(runner.preset_config(name)) for name in ('day-hosts-off', 'day-hosts-idle'))
        self.assertEqual(model.generate_trace(off, 1), model.generate_trace(idle, 1), 'both days must have the same VMs')
        runner.preset_config('slow-moves')['generate'].clear()
        self.assertTrue(runner.PRESETS['slow-moves']['generate'])

    def simulate(self, document):
        """Case rows as text and how every VM ended, computed by the Python model."""
        resolved, cases, outcomes = model.resolve(document), [], {}
        for replication in range(resolved['replications']):
            requests = model.parse_trace(model.generate_trace(resolved, replication), resolved)
            for replanner in resolved['replanners']:
                case = model.Simulation(resolved, requests, replanner, lambda row: None, lambda row: None).run()
                line = model.csv_line(replication, replanner, case.case_row('')).strip().split(',')
                cases.append(dict(zip(model.HEADERS['raw/cases.csv'].split(','), line)))
                outcomes[str(replication), replanner] = [(vm.id, vm.state) for vm in case.vms]
        return cases, outcomes

    def test_presets_show_what_the_guide_says(self):
        guide = (runner.ROOT/'EXPERIMENTS.md').read_text(encoding='utf-8')
        for name, word in (('day-hosts-off', 'less'), ('slow-moves', 'more')):
            lines = runner.comparisons(*self.simulate(runner.preset_config(name)))
            shares = [float(re.search(rf'\(([0-9.]+) %\) {word} energy \(same', line)[1]) for line in lines]
            row = next(line for line in guide.splitlines() if line.startswith(f'| `{name}`'))
            self.assertIn(f'{min(shares):.1f} to {max(shares):.1f} % {word}', row)
        totals = runner.totals(self.simulate(runner.preset_config('day-hosts-off'))[0])
        self.assertIn(f'{totals[1]["moves_done"]} moves and {totals[1]["boots"]} boots instead of {totals[0]["boots"]}', guide)
        cases, finished = self.simulate(runner.preset_config('day-hosts-idle'))
        self.assertTrue(all('the same energy (same outcome for every VM)' in line for line in runner.comparisons(cases, finished)))
        self.assertEqual({case['moves_planned'] for case in cases}, {'0'})
        cases, finished = self.simulate({**runner.preset_config('slow-moves'), 'move_price_j_per_gib': 2000})
        self.assertEqual({case['moves_planned'] for case in cases}, {'0'})

    def test_the_guide_example_can_be_copied(self):
        guide = (runner.ROOT/'EXPERIMENTS.md').read_text(encoding='utf-8').partition('## Dynamic workloads')[2]
        rows, document, generate = (re.search(pattern, guide, re.S)[1] for pattern in (
            r'```csv\n(.*?)```', r'```json\n(\{.*?)```', r'```json\n("generate".*?)```'))
        path = self.write(json.loads(document))
        (path.parent/'vms.csv').write_text(rows)
        code, printed, _, metadata = self.run_with('complete', '--config', str(path))
        self.assertEqual(code, 0, metadata.get('error'))
        self.assertIn(re.search(r'```text\n(.*?)```', guide, re.S)[1], printed)
        path.write_text(document.replace('"trace": {"file": "vms.csv"}', generate).replace('"replications": 1', '"replications": 3'))
        self.assertEqual(runner.parse_args(['--config', str(path)]).planned_work['expected_cases'], 6)
        lines = runner.comparisons(*self.simulate(json.loads(path.read_text())))
        for line, expected in zip(lines, ('the same energy', '(4.68 %) less energy', '(3.27 %) more energy'), strict=True):
            self.assertIn(expected, line)

    # Results

    def case(self, replanner, replication='0', **values):
        row = dict.fromkeys(model.HEADERS['raw/cases.csv'].split(','), '0')
        row.update(replication=replication, replanner=replanner, finished='8', rejected='1', unfinished='1', violations='2',
                   undecided='1', energy_mj='100000000', work_done_mips_ms='1000')
        return {**row, **values}

    def test_saving_is_given_only_when_every_vm_ended_the_same_way(self):
        cases = [self.case('None'), self.case('Drain', energy_mj='90000000'),
                 self.case('None', '1'), self.case('Drain', '1', energy_mj='50000000'),
                 self.case('None', '2'), self.case('Drain', '2', energy_mj='101000000', work_done_mips_ms='900')]
        finished = {(case['replication'], case['replanner']): 'x' for case in cases}
        finished['1', 'Drain'] = 'y'        # as many VMs as None, but not the same ones
        lines = runner.comparisons(cases, finished)
        self.assertEqual(lines[0], 'Replication 0, Drain against None: 10.00 kJ (10.00 %) less energy (same outcome for every VM).')
        self.assertIn('the work differs', lines[1])
        self.assertNotIn('kJ', lines[1])
        self.assertIn('1.00 kJ (1.00 %) more energy (same outcome for every VM, 10.00 % less work done)', lines[2])
        # Replication 1 must not count in the total: 200 kJ without moves, 191 kJ with them.
        self.assertEqual(runner.summary(cases, finished), ['Drain against None, the 2 of 3 replications with the same outcome '
                                                           'for every VM: 9.00 kJ (4.50 %) less energy, 5.00 % less work done.'])
        self.assertEqual([runner.work_note(*work) for work in ((5267, 3651), (3651, 5267), (7, 7), (1, 0), (10 ** 6 - 1, 10 ** 6))],
                         [', 44.26 % more work done', ', 30.68 % less work done', '', ', more work done', ', under 0.01 % less work done'])
        self.assertEqual(runner.summary(cases[:2], finished), [])
        self.assertEqual(runner.summary(cases[:4], {**finished, ('0', 'Drain'): 'z'}),
                         ['Drain against None, no saving: the work differs in every replication.'])
        # The same facts as numbers: no saving where the text gives none, and a warning where the work done differs much.
        total, each = runner.comparison_facts(cases, finished)
        self.assertEqual([(pair['saving_kj'], pair['saving_percent'], pair['cautions']) for pair in each],
                         [(10, 10, []), (None, None, ['UNEQUAL_WORK']), (-1, -1, ['UNEQUAL_PROGRESS'])])
        self.assertEqual([(pair['replications'], pair['replications_with_same_outcome'], pair['saving_kj'], pair['saving_percent'],
                           pair['work_done_difference_percent'], pair['work_done_mean_absolute_difference_percent']) for pair in total], [(3, 2, 9, 4.5, -5, 5)])
        self.assertEqual([['PARTLY_EQUAL_WORK', 'UNEQUAL_PROGRESS']], [pair['cautions'] for pair in total])
        opposite = [{'same_outcome': True, 'work_done_difference_percent': value} for value in (10, -10)]
        self.assertEqual((10, ['UNEQUAL_PROGRESS']), (runner.mean_difference(opposite), runner.cautions(opposite)))
        text = runner.table({'totals': runner.totals(cases), 'comparisons': lines})
        self.assertIn('summed over 3 replications', text)
        self.assertRegex(text, r'None +300\.00 +24 +3 +3 +20\.0 to 30\.0 % +0 +0\n')
        self.assertNotRegex(text.lower(), 'better|best|winner')

    def test_vm_outcomes_are_compared_by_id_and_status(self):
        path = self.base/'vms.csv'
        header = model.HEADERS['raw/vms.csv']
        def row(replanner, vm_id, status): return f'0,{replanner},{vm_id},{status}' + ',' * (header.count(',') - 3)
        path.write_text('\n'.join([header, row('None', 1, 'FINISHED'), row('None', 11, 'REJECTED'),
                                   row('Drain', 1, 'REJECTED'), row('Drain', 11, 'FINISHED'),
                                   # The same VM finished, but one is refused that `None` still ran at the end.
                                   row('HO', 1, 'FINISHED'), row('HO', 11, 'UNFINISHED'),
                                   row('GA', 1, 'FINISHED'), row('GA', 11, 'REJECTED')]) + '\n')
        found = runner.vm_outcomes(path)
        self.assertNotEqual(found['0', 'None'], found['0', 'Drain'])
        self.assertNotEqual(found['0', 'None'], found['0', 'HO'])
        self.assertEqual(found['0', 'None'], found['0', 'GA'])

    # Whole runs

    def test_a_run_is_validated_summarised_and_accepted_again(self):
        import run_validation
        path = self.write()
        code, printed, campaign, metadata = self.run_with('complete', '--config', str(path))
        self.assertEqual((code, metadata['status'], metadata['validation']), (0, 'complete', 'PASS'), metadata.get('error'))
        self.assertEqual(metadata['trace_sha256'], shared.sha256(path.parent/'traces/vms.csv'))
        self.assertIn('REPEATED 2 of 2 cases', metadata['production']['replay'])
        self.assertIn((campaign/'summary.txt').read_text(), printed)
        self.assertRegex(printed, r'(?m)^Drain +[0-9.,]+ +2 +0 +0 ')
        run = Path(metadata['run_directory'])
        self.assertEqual(run_validation.validation_targets(campaign), [(run, 'dynamic')])
        self.assertEqual(run_validation.validation_targets(run), [(run, 'dynamic')])
        # Repeating every search is allowed for dynamic runs, and the flag reaches the checker.
        control = shared.ProcessControl(shared.Dashboard(plain=True), runner.ROOT)
        commands = []
        def child(command, log, *_, **__):
            commands.append(command)
            log.write_text(runner.validator.VALID_PREFIX + 'REPEATED\n')
            return 0
        with patch.object(control, 'run', side_effect=child):
            run_validation.validate_existing(campaign, control, self.base/'logs', replay=True)
        self.assertEqual([command[-2:] for command in commands], [[str(run), '--replay']])
        for change in ({'trace_sha256': 'b'*64}, {'config_sha256': 'b'*64},
                       {'resolved_config': {**metadata['resolved_config'], 'max_wait_ms': 1}}):
            (campaign/'runner.json').write_text(json.dumps({**metadata, **change}))
            with self.subTest(change=change), self.assertRaises(ValueError):
                run_validation.validation_targets(campaign)

    def test_preset_run_keeps_its_request(self):
        small = {**runner.preset_config('slow-moves'), 'replications': 1, 'horizon_ms': 8000000}
        small['generate']['vms'] = 20
        with patch.dict(runner.PRESETS, {'slow-moves': small}):
            code, _, campaign, metadata = self.run_with('complete', '--preset', 'slow-moves')
        self.assertEqual(code, 0, metadata.get('error'))
        self.assertEqual(json.loads((campaign/'dynamic-request.json').read_text()), small)
        self.assertIsNone(metadata['trace_sha256'])

    def test_a_change_after_the_check_does_not_reach_the_run(self):
        import run_validation
        original = self.write()
        rows = (original.parent/'traces/vms.csv').read_bytes()
        folder = self.base/'mine/deep'
        for number, name in enumerate(('vms.csv', 'lists/./vms.csv', '../lists/vms.csv', 'lists/../../vms.csv', '../../vms.csv', 'dynamic-request.json', 'run.json')):
            for change in (lambda path: path.write_bytes(b'other'), Path.unlink):
                with self.subTest(trace=name):
                    self.output = self.base/f'output {number} {change is Path.unlink}'
                    (folder/'lists').mkdir(parents=True, exist_ok=True)
                    (self.base/'mine/lists').mkdir(exist_ok=True)
                    path, list_of_vms = folder/'my.json', folder/name
                    path.write_text(json.dumps(config(moves={}, trace={'file': name})))
                    list_of_vms.write_bytes(rows)
                    text = path.read_bytes()
                    code, _, campaign, metadata = self.run_with('complete', '--config', str(path), late=lambda: (change(path), change(list_of_vms)))
                    self.assertEqual((0, str(path)), (code, metadata['config_file']), metadata.get('error'))
                    run, = run_validation.validation_targets(campaign)
                    self.assertEqual((text, rows), ((run[0]/'config/requested.json').read_bytes(), (run[0]/'traces/replication-0.csv').read_bytes()))
                    self.assertTrue(all(file.is_relative_to(campaign) for file in self.output.rglob('*') if file != campaign))
                    again = runner.parse_args(['--config', metadata['request_file']])
                    self.assertEqual((metadata['config_sha256'], metadata['trace_sha256']), (again.config_sha256, again.trace_sha256))

    def test_a_changed_trace_with_an_absolute_path_is_refused(self):
        """The engine can only read that file itself."""
        path = self.write()
        trace_path = path.parent/'traces/vms.csv'
        path.write_text(json.dumps(config(moves={}, trace={'file': str(trace_path)})))
        code, _, _, metadata = self.run_with('complete', '--config', str(path))
        self.assertEqual(0, code, metadata.get('error'))
        self.output = self.base/'changed'
        text = trace_path.read_bytes()
        code, _, _, metadata = self.run_with('complete', '--config', str(path), late=lambda: trace_path.write_bytes(text.replace(b'40000', b'30000')))
        self.assertEqual((1, 'VALIDATION_FAILED'), (code, metadata['error_code']))

    def test_failures_never_look_like_success(self):
        path = self.write()
        for mode, expected, message in [('refuse', 2, 'horizon_ms is wrong'), ('broken', 1, 'disk is full'),
                                        ('stopped', 1, 'incomplete'), ('other trace', 1, 'another configuration or trace'),
                                        ('altered', 1, 'validation failed')]:
            with self.subTest(mode=mode):
                self.output = self.base/mode
                code, printed, campaign, metadata = self.run_with(mode, '--config', str(path))
                self.assertEqual((code, metadata['exit_code'], metadata['status'], metadata['validation']),
                                 (expected, expected, 'failed', 'NOT_RUN'))
                self.assertIn(message, metadata['error'])
                self.assertFalse((campaign/'summary.txt').exists())
                self.assertNotIn('Re-planner', printed)

    def test_a_disk_that_fills_during_the_check_does_not_call_the_result_wrong(self):
        path, real = self.write(), shared.ProcessControl.run
        for said, exit_code, expected in (('', 120, 'DISK_LOW'), ('INVALID: another energy', 1, 'VALIDATION_FAILED')):
            def run(control, command, log, stage, **others):
                if stage != 'production-validation':
                    return real(control, command, log, stage, **others)
                Path(log).write_text(said)
                return exit_code
            with self.subTest(expected), patch.object(shared.ProcessControl, 'run', run):
                self.output = self.base/expected
                code, printed, campaign, metadata = self.run_with('complete', '--config', str(path))
                self.assertEqual((1, 1, 'failed', expected, 'NOT_RUN'), (code, metadata['exit_code'], metadata['status'], metadata['error_code'], metadata['validation']), metadata['error'])
                self.assertFalse((campaign/'summary.txt').exists())
                self.assertNotIn('Re-planner', printed)

    def test_cancelling_and_the_deadline_never_look_like_success(self):
        path = self.write()
        for stage, mode in [('production', 'hang'), ('production-validation', 'complete')]:
            with self.subTest(stage=stage):
                self.output = self.base/stage
                dashboard = Recorder(cancel_at=stage)
                code, _, campaign, metadata = self.run_with(mode, '--config', str(path), dashboard=dashboard)
                self.assertEqual((code, metadata['status'], metadata['validation']), (130, 'interrupted', 'NOT_RUN'))
                self.assertNotIn('complete', [name for name, _ in dashboard.stages])
                self.assertFalse((campaign/'summary.txt').exists())
        self.output = self.base/'deadline'
        code, _, _, metadata = self.run_with('hang', '--config', str(path), '--time-limit', '2s')
        self.assertEqual((code, metadata['status'], metadata['validation']), (124, 'timeout', 'NOT_RUN'))

    def test_progress_shows_the_running_case_and_survives_a_missing_file(self):
        plan = runner.parse_args(['--preset', 'slow-moves']).planned_work
        self.assertIsNone(runner.progress(self.base, plan, None)['done'])
        run = self.base/'dynamic-x'
        run.mkdir()
        (run/'progress.json').write_text(json.dumps({'completed_cases': 1, 'current_case': {
            'replication': 0, 'replanner': 'Drain', 'time_ms': 5400000, 'horizon_ms': 21600000}}))
        shown = runner.progress(self.base, plan, None)
        self.assertEqual((shown['done'], shown['total'], shown['algorithm']), (1, 6, 'Drain'))
        self.assertIn('simulated 1.5 of 6.0 h, planning round 18 of 71', shown['detail'])
        (run/'progress.json').write_text(json.dumps({'completed_cases': 0, 'current_case': {
            'replication': 0, 'replanner': 'None', 'time_ms': 5400, 'horizon_ms': 70000}}))
        self.assertTrue(runner.progress(self.base, plan, None)['detail'].endswith('simulated 5.4 of 70.0 s'))
        (run/'progress.json').write_text('{"completed_cases": 7, "current_case": null}')
        self.assertIsNone(runner.progress(self.base, plan, None)['done'])


class MostHostsTest(unittest.TestCase):
    """The count from the files of a run against the state of the simulation itself."""
    def check(self, resolved, supplied=None):
        expected, step, state = {}, model.Simulation.next_instant, []

        def watched(case):      # Every step of the last instant is done, and nothing changes before the next one.
            used = sum(host.reserved > 0 for host in case.hosts)
            expected[case.replanner] = max(expected.get(case.replanner, 0), used)
            return step(case)
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(model.Simulation, 'next_instant', watched):
                model.write_results(resolved, folder, supplied)
            self.assertEqual(expected, runner.most_hosts(Path(folder), resolved['horizon_ms']))
            with (Path(folder)/'raw/moves.csv').open() as file:
                return expected, {row['result'] for row in csv.DictReader(file)}

    def test_it_is_that_of_the_simulation(self):
        results, seen = set(), set()
        for number in range(12):
            document = runner.preset_config('day-hosts-off')
            document.update(master_seed=number, replications=2, horizon_ms=20000000, unused_hosts=('off', 'idle')[number % 2], arrival_rule=('FirstFit', 'BestFit', 'Greedy')[number % 3],
                            replanners=['None', 'Drain', 'RandomSearch'], optimizer={'population': 4, 'iterations': 2}, replan_every_ms=700000, move_price_j_per_gib=0, max_wait_ms=1000000)
            document['hosts'][0].update(count=5, migration_mib_per_s=(5, 20, 1000)[number % 3])
            if number % 2:
                del document['hosts'][0]['boot_ms'], document['hosts'][0]['boot_w']
            document['generate'].update(vms=40, gap_ms={'min': 0, 'max': 600000}, run_ms={'min': 300000, 'max': 9000000})
            expected, found = self.check(model.resolve(document))
            results |= found
            seen |= set(expected.values())
        self.assertEqual({'DONE', 'ABORTED', 'CUT', 'DROPPED'}, results & {'DONE', 'ABORTED', 'CUT', 'DROPPED'}, 'every way in which a move can end')
        self.assertGreater(len(seen), 1)

    def test_vms_of_the_same_moment(self):
        """One VM ends when the next one starts, and one gets no host at all."""
        document = {**runner.preset_config('day-hosts-off'), 'replications': 1, 'horizon_ms': 100000, 'replanners': ['None'], 'max_wait_ms': 0, 'trace': {'file': 'x'}}
        for key in ('generate', *model.REPLAN_BOUNDS):
            document.pop(key, None)
        document['hosts'] = [{**document['hosts'][0], 'count': 2, 'pes': 1, 'boot_ms': 0}]
        rows = ((0, 10000), (0, 10000), (0, 5000), (10000, 200000))
        trace = '\n'.join([','.join(model.TRACE_FIELDS), *(f'{number},{arrival},{run},1,2500,8192,1000,100000' for number, (arrival, run) in enumerate(rows))]) + '\n'
        self.assertEqual({'None': 2}, self.check(model.resolve(document), trace.encode())[0])


if __name__ == '__main__':
    unittest.main()
