#!/usr/bin/env python3
"""Dynamic workloads: presets, one run of the engine, its independent check and a short result table.

The configuration and its trace are read once and checked before anything starts. The engine gets
copies of both in the folder of the run, so a later change of the user's files cannot reach it; the
run must then record exactly the bytes that were checked.
"""
import argparse
from collections import Counter
from copy import deepcopy
import csv
from datetime import datetime, timezone
import hashlib
from itertools import groupby
import json
from operator import itemgetter
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import dynamic_model as model
import dynamic_validator as validator
from lattora_context import CodedError, error_code
import recorded_cloud
from report_stats import MAX_WORK_DIFFERENCE_PERCENT
import research_runner as shared
import scenario_runner as scenario

ROOT = Path(__file__).resolve().parents[1]
PHASE = 'dynamic'
TIME_LIMIT_SCOPE = 'production + validation; excludes build/tests'
SHOWN_COMPARISONS = 20

SERVER = {'count': 12, 'pes': 32, 'mips_per_pe': 2500, 'ram_mib': 262144, 'bw_mbps': 25000, 'storage_mib': 8000000,
          'idle_w': 180, 'max_w': 420, 'migration_mib_per_s': 1000}
BOOT = {'boot_ms': 120000, 'boot_w': 250}
# One day on 12 servers. Traces depend on the name and seed, so both variants get the same VMs.
DAY = {'config_version': 1, 'name': 'small-datacenter-day', 'master_seed': 123456, 'replications': 3,
       'horizon_ms': 86400000, 'unused_hosts': 'off', 'arrival_rule': 'FirstFit', 'max_wait_ms': 600000,
       'replanners': ['None', 'Drain'], 'replan_every_ms': 900000, 'max_moves_per_round': 10,
       'move_price_j_per_gib': 1000, 'hosts': [{**SERVER, **BOOT}],
       'generate': {'vms': 160, 'gap_ms': {'min': 60000, 'max': 900000}, 'run_ms': {'min': 1800000, 'max': 28800000},
                    'pes': [2, 4, 8], 'mips_per_pe': [2500], 'ram_mib': [8192, 16384, 32768], 'bw_mbps': [1000],
                    'storage_mib': [100000]}}
# Short VMs with much memory, a slow migration link and a planner that ignores the cost of a move.
SLOW_MOVES = {**DAY, 'name': 'slow-moves', 'horizon_ms': 21600000, 'replan_every_ms': 300000, 'move_price_j_per_gib': 0,
              'hosts': [{**SERVER, **BOOT, 'migration_mib_per_s': 50}],
              'generate': {**DAY['generate'], 'vms': 180, 'gap_ms': {'min': 10000, 'max': 200000},
                           'run_ms': {'min': 300000, 'max': 1800000}, 'ram_mib': [32768, 65536]}}
# The same day and VMs again, with every re-planner.
PLANNERS = {**DAY, 'replanners': ['None', 'Drain', 'HO', 'GA', 'RandomSearch', 'RuleStartHO'], 'optimizer': {'population': 30, 'iterations': 40}}
# Real VMs of a cloud zone on servers that we assume, see docs/recorded-cloud.md. The list of VMs is a file next to this one.
RECORDED_PATH = Path(__file__).resolve().with_name('recorded-cloud.csv')
RECORDED = {'config_version': 1, 'name': 'recorded-cloud', 'master_seed': 123456, 'replications': 1, 'horizon_ms': 14 * 86400000,
            'unused_hosts': 'off', 'arrival_rule': 'BestFit', 'max_wait_ms': 600000, 'replanners': ['None', 'Drain'],
            'replan_every_ms': 900000, 'max_moves_per_round': 20, 'move_price_j_per_gib': 1000,
            # 1,000 parts of CPU. 52 W and 129 W: measured when idle and at 10 % load, see measured-server.json.
            'hosts': [{'count': 180, 'pes': 1000, 'mips_per_pe': 1, 'ram_mib': 262144, 'bw_mbps': 40000, 'storage_mib': 4000000,
                       'idle_w': 52, 'max_w': 129, 'migration_mib_per_s': 1000, 'boot_ms': 180000, 'boot_w': 129}],
            'trace': {'file': RECORDED_PATH.name}}
PRESETS = {'day-hosts-off': DAY, 'day-planners': PLANNERS, 'day-hosts-idle': {**DAY, 'unused_hosts': 'idle', 'hosts': [SERVER]},
           'slow-moves': SLOW_MOVES, 'recorded-cloud': RECORDED}


def preset_config(name):
    """A private copy of one bundled configuration."""
    return deepcopy(PRESETS[name])


def copied_config(name):
    """The configuration of an example for a file of the user, which may lie in any folder."""
    document = preset_config(name)
    if 'trace' in document:
        document['trace'] = {'file': str(RECORDED_PATH)}
    return document


def bundled_trace(preset, document):
    """The folder of the list of VMs that belongs to this preset, or None if the document names another one or draws its VMs."""
    own, named = PRESETS[preset].get('trace') if preset else None, document.get('trace')
    return RECORDED_PATH.parent if own and named == own else None


def check_traces(resolved, folder):
    """Read or draw every trace and check it; return the VM count and the bytes of a supplied trace."""
    if 'trace' in resolved:
        path = Path(folder)/resolved['trace']['file']
        try:
            with path.open('rb') as file:
                data = file.read(model.MAX_TRACE_BYTES + 1)      # Like the engine: more cannot be a valid trace.
        except OSError as error:
            raise scenario.UnreadableConfig(f'trace file is missing or unreadable: {path}') from error
        return len(model.parse_trace(data, resolved)), data
    for replication in range(resolved['replications']):
        try:
            model.parse_trace(model.generate_trace(resolved, replication), resolved)
        except scenario.ConfigError as error:
            raise scenario.ConfigError(f'generate, replication {replication}: {error}') from error
    return resolved['generate']['vms'], None


def planned_work(resolved, vms):
    """What one run will do; VMs, hosts and rounds are those of a single case."""
    rounds = (resolved['horizon_ms'] - 1) // resolved['replan_every_ms'] if 'replan_every_ms' in resolved else 0
    searches = sum(name in model.SEARCHES for name in resolved['replanners'])
    evaluations = model.search_budget(resolved['optimizer']) if searches else 0
    return {'expected_cases': resolved['replications'] * len(resolved['replanners']),
            'replications': resolved['replications'], 'replanners': resolved['replanners'], 'vms': vms,
            'hosts': sum(host['count'] for host in resolved['hosts']), 'unused_hosts': resolved['unused_hosts'],
            'horizon_ms': resolved['horizon_ms'],
            'planning_rounds': {name: 0 if name == 'None' else rounds for name in resolved['replanners']},
            'replan_every_ms': resolved.get('replan_every_ms'), 'evaluations_per_search': evaluations,
            # A round without a VM or a second host to choose needs no search.
            'max_search_evaluations': evaluations * searches * rounds * resolved['replications']}


def effective(resolved, config_sha256):
    return {'profile': PHASE, 'experiment.kind': 'dynamic', 'config.name': resolved['name'],
            'config.sha256': config_sha256, 'master.seed': str(resolved['master_seed'])}


def parse_args(argv=None, given=None):
    """`given` returns a lattora_config.Given, which replaces the bytes of --preset or --config."""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--config', type=Path, help='JSON configuration file; a trace path in it is relative to its folder')
    parser.add_argument('--preset', choices=tuple(PRESETS), help='bundled configuration')
    parser.add_argument('--output-dir', type=scenario.output_path, default=ROOT/'results', help='parent for unique retained output directories')
    parser.add_argument('--heap-mib', type=shared.heap_value, default=scenario.DEFAULT_HEAP_MIB, help='maximum Java heap in MiB (default: 1024, minimum: 512)')
    parser.add_argument('--plain', action='store_true', help='plain progress lines')
    parser.add_argument('--time-limit', type=scenario.parse_duration, default='none', help='shared deadline: positive integer seconds or s/m/h suffix, or none')
    parser.add_argument('--skip-build', action='store_true', help='diagnostic run with the existing packaged JAR')
    parser.add_argument('--force-build', action='store_true', help='force full build and verification')
    args = parser.parse_args(argv)
    if (args.config is None) == (args.preset is None):
        parser.error('exactly one of --config or --preset is required')
    args.changes = None
    try:
        if given is not None:
            args.source, args.config_path, args.request, args.changes = given()
            args.resolved = model.resolve_request(args.request)
        elif args.preset is not None:
            args.source, args.config_path = 'preset:' + args.preset, None
            args.request = scenario.request_bytes(preset_config(args.preset))
            args.resolved = model.resolve(preset_config(args.preset))
        else:
            # Not resolve(): the trace is looked for next to the path as given, also when that is a link.
            args.source, args.config_path = str(args.config), args.config.absolute()
            args.request = scenario.read_request(args.config_path)
            args.resolved = model.resolve_request(args.request)
        folder = bundled_trace(args.preset, args.resolved) or (Path() if args.config_path is None else args.config_path.parent)      # A trace of --set or stdin is relative to the current folder.
        args.vms, args.trace = check_traces(args.resolved, folder)
    except (OSError, scenario.UnreadableConfig) as error:
        scenario.unreadable(error)
    except scenario.ConfigError as error:
        parser.error(str(error))
    args.config_sha256 = hashlib.sha256(args.request).hexdigest()
    args.trace_sha256 = args.trace and hashlib.sha256(args.trace).hexdigest()
    args.planned_work = planned_work(args.resolved, args.vms)
    return args


def java_command(java, config_path, jar, output, *, heap_mib=scenario.DEFAULT_HEAP_MIB):
    return scenario.java_command(java, config_path, jar, output, heap_mib=heap_mib, profile=PHASE)


def progress(parent, plan, deadline):
    total = plan['expected_cases']
    remaining = None if deadline is None else max(0, deadline - time.monotonic())
    result = {'done': None, 'total': total, 'detail': 'Progress unavailable (logs retained)',
              'extra_lines': [f'V{plan["vms"]}/H{plan["hosts"]}/R{plan["replications"]}; deadline remaining '
                              + ('none' if remaining is None else f'{remaining:.0f}s')],
              'deadline_remaining': remaining, 'deadline_unlimited': deadline is None}
    try:
        if not parent.is_dir():
            return {**result, 'detail': 'The engine starts and checks the configuration and traces'}
        path, = parent.glob('dynamic-*/progress.json')
        data = json.loads(path.read_text())
        done, active = data['completed_cases'], data['current_case']
        if type(done) is not int or not 0 <= done <= total:
            raise ValueError('invalid progress')
        detail = f'{done} of {total} cases finished'
        if active is not None:
            unit, size = ('h', 3600000) if active['horizon_ms'] >= 3600000 else ('s', 1000)
            detail = (f'{active["replanner"]}, replication {active["replication"]}: simulated '
                      f'{active["time_ms"]/size:.1f} of {active["horizon_ms"]/size:.1f} {unit}')
            rounds = plan['planning_rounds'][active['replanner']]
            if rounds:
                detail += f', planning round {min(rounds, active["time_ms"] // plan["replan_every_ms"])} of {rounds}'
        return {**result, 'done': done, 'detail': detail, 'algorithm': (active or {}).get('replanner'),
                'replication': (active or {}).get('replication')}
    except (OSError, ValueError, KeyError, TypeError):
        return result


@error_code('VALIDATION_FAILED')
def completed_run(parent, digest, resolved, config_sha256, trace_sha256):
    """The path of the one finished run, which must come from this JAR and record exactly this request and trace."""
    paths = list(parent.iterdir())
    if len(paths) != 1 or not paths[0].is_dir() or paths[0].is_symlink():
        raise ValueError('Expected exactly one new dynamic run')
    run = paths[0]
    data = json.loads((run/'run.json').read_text())
    if (data.get('experiment_kind') != PHASE or data.get('dynamic_schema_version') != validator.SCHEMA_VERSION
            or data.get('protocol') != validator.PROTOCOL or data.get('state') != 'COMPLETE'
            or data.get('error') is not None or data.get('artifact_sha256') != digest):
        raise ValueError('Dynamic run is incomplete, unsuccessful or from another engine')
    cases = resolved['replications'] * len(resolved['replanners'])
    if any(type(data.get(key)) is not int or data[key] != cases for key in ('expected_cases', 'completed_cases')):
        raise ValueError('Incorrect dynamic completion counters')
    if (data.get('config_sha256') != config_sha256 or shared.sha256(run/'config/requested.json') != config_sha256
            or trace_sha256 is not None and shared.sha256(run/'traces/replication-0.csv') != trace_sha256):
        raise ValueError('The run used another configuration or trace than the one that was checked. '
                         'Do not change these files while a run starts.')
    if not validator.same(data.get('resolved_config'), resolved):
        raise ValueError('Recorded resolved configuration differs from the checked configuration')
    return run


# Results

def totals(cases):
    """One row per re-planner in recorded order: integer sums over all replications."""
    columns = ('energy_mj', 'finished', 'rejected', 'unfinished', 'violations', 'undecided', 'moves_done', 'boots')
    rows = {}
    for case in cases:
        row = rows.setdefault(case['replanner'], {'replanner': case['replanner'], 'cases': 0, **dict.fromkeys(columns, 0)})
        row['cases'] += 1
        for column in columns:
            row[column] += int(case[column])
    return list(rows.values())


def sla_range(row):
    """Violations, up to violations plus undecided VMs, in percent of all VMs."""
    vms = row['finished'] + row['rejected'] + row['unfinished']
    low, high = (f'{100 * count / vms:.1f}' for count in (row['violations'], row['violations'] + row['undecided']))
    return f'{low} %' if low == high else f'{low} to {high} %'


def vm_outcomes(path):
    """A fingerprint of how every VM of every case ended; the file is read one row at a time."""
    found = {}
    with Path(path).open(newline='', encoding='utf-8') as file:
        for row in csv.DictReader(file):
            case = found.setdefault((row['replication'], row['replanner']), hashlib.sha256())
            case.update(f'{row["vm_id"]} {row["status"]},'.encode())
    return {key: value.hexdigest() for key, value in found.items()}


def most_hosts(run, horizon):
    """{re-planner: the most hosts that were in use at the same time in any replication}. A host is in use while a VM is on it or moves to it.
    Both files are read one case at a time."""
    found, case_of = {}, itemgetter('replication', 'replanner')
    with (run/'raw/vms.csv').open(newline='', encoding='utf-8') as vms, (run/'raw/moves.csv').open(newline='', encoding='utf-8') as moves:
        moving = groupby(csv.DictReader(moves), case_of)
        ahead = next(moving, None)
        for case, rows in groupby(csv.DictReader(vms), case_of):
            started, changes = {}, []
            if ahead and ahead[0] == case:
                for move in ahead[1]:
                    if move['start_ms']:
                        started.setdefault(move['vm_id'], []).append(move)
                ahead = next(moving, None)

            def use(host, since, until):
                changes.extend(((int(since), host, 1), (int(until), host, -1)))
            for row in rows:
                if not row['placed_ms']:
                    continue
                host, since = row['first_host'], row['placed_ms']
                for move in started.get(row['vm_id'], ()):      # In the order of time: a VM makes one move after another.
                    if move['result'] == 'DONE':
                        use(host, since, move['end_ms'])
                        host, since = move['target'], move['start_ms']
                    else:       # The move ended with the VM or with the run.
                        use(move['target'], move['start_ms'], move['end_ms'])
                use(host, since, row['end_ms'] or horizon)
            held, used, most = Counter(), 0, 0
            for _, now in groupby(sorted(changes), itemgetter(0)):      # What changes in the same millisecond counts only together.
                for _, host, change in now:
                    before = held[host]
                    held[host] += change
                    used += (held[host] > 0) - (before > 0)
                most = max(most, used)
            found[case[1]] = max(most, found.get(case[1], 0))
    return found


def share(energy, base):
    """A difference in energy in words; both are in mJ."""
    difference = base - energy
    if difference == 0:
        return 'the same energy'
    percent = f' ({100 * abs(difference) / base:.2f} %)' if base else ''
    return f'{abs(difference) / 1e6:,.2f} kJ{percent} {"less" if difference > 0 else "more"} energy'


def work_note(work, base):
    """How far apart the work done is: VMs that still run at the end may have got further in one of the two."""
    if work == base:
        return ''
    part = 100 * abs(work - base) / base if base else None
    amount = '' if part is None else 'under 0.01 % ' if part < 0.01 else f'{part:.2f} % '
    return f', {amount}{"more" if work > base else "less"} work done'


def pairs(cases, outcomes):
    """(case, the case of `None` in the same replication, did every VM end the same way?) for every other case.

    Only here and in `overall` is it decided whether two energies may be compared.
    """
    base = {case['replication']: case for case in cases if case['replanner'] == 'None'}
    for case in cases:
        replication, name = case['replication'], case['replanner']
        if name != 'None':
            yield case, base[replication], outcomes[replication, name] == outcomes[replication, 'None']


def overall(cases, outcomes):
    """Per re-planner: replications, those in which every VM ended as under `None`, and (energy, work) of both, summed over the latter."""
    found = {}
    for case, other, same in pairs(cases, outcomes):
        row = found.setdefault(case['replanner'], {'replications': 0, 'same': 0, 'own': [0, 0], 'none': [0, 0]})
        row['replications'] += 1
        if same:
            row['same'] += 1
            for key, source in (('own', case), ('none', other)):
                row[key][0] += int(source['energy_mj'])
                row[key][1] += int(source['work_done_mips_ms'])
    return found


def comparisons(cases, outcomes):
    """One sentence per replication and re-planner against `None`; a saving only if every VM ended the same way."""
    lines = []
    for case, other, same in pairs(cases, outcomes):
        start = f'Replication {case["replication"]}, {case["replanner"]} against None: '
        if not same:
            counts = ' and '.join('/'.join(row[key] for key in ('finished', 'rejected', 'unfinished')) for row in (case, other))
            lines.append(start + f'the work differs (finished/rejected/unfinished VMs: {counts}, or not the same ones), '
                                 'so no saving is given.')
            continue
        extra = work_note(int(case['work_done_mips_ms']), int(other['work_done_mips_ms']))
        lines.append(start + share(int(case['energy_mj']), int(other['energy_mj'])) + f' (same outcome for every VM{extra}).')
    return lines


def summary(cases, outcomes):
    """One sentence per re-planner over all replications in which every VM ended as under `None`."""
    lines = []
    for name, row in overall(cases, outcomes).items():
        same, count = row['same'], row['replications']
        if count == 1:
            continue
        where = f'all {same} replications' if same == count else f'the {same} of {count} replications with the same outcome for every VM'
        (energy, work), (base, base_work) = row['own'], row['none']
        lines.append(f'{name} against None, {where}: {share(energy, base)}{work_note(work, base_work)}.' if same else
                     f'{name} against None, no saving: the work differs in every replication.')
    return lines


def cautions(pairs):
    """Why a saving must not be used alone, by the rules and names of `lattora report`; empty if nothing speaks against it."""
    same = [pair for pair in pairs if pair['same_outcome']]
    if not same:
        return ['UNEQUAL_WORK']
    difference = mean_difference(same)
    return (['PARTLY_EQUAL_WORK'] if len(same) < len(pairs) else []) + (
        ['UNEQUAL_PROGRESS'] if difference is not None and difference > MAX_WORK_DIFFERENCE_PERCENT else [])


def mean_difference(pairs):
    """The mean difference of the work done, without the sign: +10 % and -10 % are 10 %, not 0 %."""
    known = [abs(pair['work_done_difference_percent']) for pair in pairs if pair['work_done_difference_percent'] is not None]
    return sum(known) / len(known) if known else None


def comparison_facts(cases, outcomes):
    """The numbers behind the sentences: (over all replications, per replication). Where a sentence gives no saving, it is None."""
    def facts(same, own, none):
        (energy, work), (base, base_work) = own, none
        return {'saving_kj': (base - energy) / 1e6 if same else None,
                'saving_percent': 100 * (base - energy) / base if same and base else None,
                'work_done_difference_percent': 100 * (work - base_work) / base_work if base_work else None}
    each, total = [], []
    for case, other, same in pairs(cases, outcomes):
        pair = {'replication': int(case['replication']), 'algorithm': case['replanner'], 'against': 'None', 'same_outcome': same,
                **facts(same, *((int(row['energy_mj']), int(row['work_done_mips_ms'])) for row in (case, other)))}
        each.append({**pair, 'cautions': cautions([pair])})
    for name, row in overall(cases, outcomes).items():
        own = [pair for pair in each if pair['algorithm'] == name]
        total.append({'algorithm': name, 'against': 'None', 'replications': row['replications'], 'replications_with_same_outcome': row['same'],
                      **facts(row['same'], row['own'], row['none']),
                      'work_done_mean_absolute_difference_percent': mean_difference([pair for pair in own if pair['same_outcome']]),
                      'cautions': cautions(own)})
    return total, each


def results(run):
    """The short result of one validated run: totals per re-planner and the comparisons with `None`."""
    with (run/'raw/cases.csv').open(newline='', encoding='utf-8') as file:
        cases = list(csv.DictReader(file))
    outcomes = vm_outcomes(run/'raw/vms.csv')
    lines = comparisons(cases, outcomes)
    if len(lines) > SHOWN_COMPARISONS:
        lines[SHOWN_COMPARISONS:] = [f'{len(lines) - SHOWN_COMPARISONS} more comparisons are not shown; '
                                     'raw/cases.csv and raw/vms.csv have every replication.']
    return {'totals': totals(cases), 'comparisons': [*summary(cases, outcomes), *lines]}


def table(result):
    """The result as plain text."""
    rows = [('Re-planner', 'Energy kJ', 'Finished', 'Rejected', 'Unfinished', 'SLA violations', 'Moves done', 'Boots')]
    for row in result['totals']:
        rows.append((row['replanner'], f'{row["energy_mj"] / 1e6:,.2f}', *(str(row[key]) for key in ('finished', 'rejected', 'unfinished')),
                     sla_range(row), str(row['moves_done']), str(row['boots'])))
    widths = [max(map(len, column)) for column in zip(*rows)]
    replications = result['totals'][0]['cases']
    lines = ['Results' if replications == 1 else f'Results, summed over {replications} replications']
    lines += ['  '.join([row[0].ljust(widths[0]), *(cell.rjust(width) for cell, width in zip(row[1:], widths[1:]))]) for row in rows]
    return '\n'.join([*lines, '', *result['comparisons'],
                      'These numbers hold for these traces, hosts and settings only.']) + '\n'


def real_vms(run, resolved):
    """The answer of a run with the VMs of `recorded-cloud` as plain text. Every other run has none."""
    if resolved['replications'] != 1 or 'trace' not in resolved:
        return ''
    with (run/'raw/cases.csv').open(newline='', encoding='utf-8') as file:
        cases = list(csv.DictReader(file))
    if not recorded_cloud.known(cases):
        return ''
    found = recorded_cloud.facts(run, resolved, comparison_facts(cases, vm_outcomes(run/'raw/vms.csv'))[0], most_hosts(run, resolved['horizon_ms']))
    return '\n'.join(recorded_cloud.lines(found)) + '\n'


def main(argv=None, *, options=None, dashboard=None, on_complete=None, invocation=None) -> int:
    """`options`: what parse_args made of the arguments, if the caller has checked them already."""
    arguments = list(argv if argv is not None else sys.argv[1:])
    args = options or parse_args(arguments)
    plan = args.planned_work
    metadata = {'started_at': shared.stamp(), 'status': 'preflight', 'exit_code': None, 'profile': PHASE,
                'arguments': arguments, 'config': args.source, 'config_sha256': args.config_sha256,
                'trace_sha256': args.trace_sha256, 'resolved_config': args.resolved, 'planned_work': plan,
                'validation': 'NOT_RUN', 'tests': 'NOT_RUN', 'memory_evidence': scenario.memory_preview(),
                'time_limit_scope': TIME_LIMIT_SCOPE, 'skip_build': args.skip_build,
                # The engine runs dynamic cases one after another.
                'execution': shared.execution_settings(1, args.heap_mib)}
    if args.changes:
        metadata['changes'] = args.changes
    if invocation is not None:
        metadata['invocation'] = deepcopy(invocation)
    supplied_dashboard = dashboard is not None
    if not supplied_dashboard:
        dashboard = shared.Dashboard(plain=args.plain, heap_mib=args.heap_mib, title='DYNAMIC', total=plan['expected_cases'])
    control = shared.ProcessControl(dashboard, ROOT)
    control.install()
    outer = console = summary = None
    code = 1
    try:
        args.output_dir = args.output_dir.resolve()
        args.output_dir.mkdir(parents=True, exist_ok=True)
        outer = Path(tempfile.mkdtemp(prefix='dynamic-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-',
                                      dir=args.output_dir))
        control.own(outer, metadata)
        console = (outer/'console.log').open('a')
        dashboard.console = console
        request = scenario.write_request(outer, 'dynamic-request.json', args.request, args.trace and args.resolved['trace']['file'], args.trace)
        metadata.update(output_directory=str(outer), request_file=str(request))
        if args.config_path is not None:
            metadata['config_file'] = str(args.config_path)
        shared.save_metadata(outer, metadata)
        java, metadata['usable_memory_bytes'] = shared.check_environment(control, args.heap_mib)
        metadata.update(java=str(java))
        shared.save_metadata(outer, metadata)
        shared.capture_provenance(control, metadata, outer, root=ROOT)
        retained, artifact_source = shared.prepare_artifact(args, metadata, control, outer, PHASE, root=ROOT)
        digest = shared.sha256(retained)
        limit = 'none' if args.time_limit is None else f'{args.time_limit:.0f} seconds'
        control.render('configuration', {'detail': f'{plan["expected_cases"]} cases: {", ".join(plan["replanners"])} on '
                                                     f'{plan["replications"]} trace(s) with {plan["vms"]} VMs and {plan["hosts"]} hosts',
                                         'extra_lines': [f'Time limit: {limit}; heap {args.heap_mib} MiB']}, force=True)
        metadata.update(artifact_sha256=digest, artifact_source=str(artifact_source), deadline_started_at=shared.stamp())
        deadline = time.monotonic() + args.time_limit if args.time_limit is not None else None
        shared.require_memory(args.heap_mib)
        control.check(deadline)
        block = outer/'production'
        block.mkdir()
        parent = block/'artifacts'
        command = java_command(java, request, retained, parent, heap_mib=args.heap_mib)
        record = {'phase': PHASE, 'config': str(request), 'workers': 1, 'java_command': command, 'validation': 'NOT_RUN',
                  'directory': str(block)}
        metadata.update(production=record, java_command=command, status='production')
        shared.save_metadata(outer, metadata)
        reader = lambda: progress(parent, plan, deadline)
        code = control.run(command, block/'java.log', 'production', cwd=block, timeout=None, deadline=deadline,
                           progress_reader=reader)
        record.update(control.last_measurement)
        shared.save_metadata(outer, metadata)
        if code:
            raise shared.child_failure(parent, code, block)
        recorded = (args.resolved, args.config_sha256, args.trace_sha256)
        run = completed_run(parent, digest, *recorded)
        record['run_directory'] = metadata['run_directory'] = str(run)
        if shared.sha256(retained) != digest:
            raise CodedError('VALIDATION_FAILED', 'Retained JAR changed after launch')
        metadata['status'] = 'production-validation'
        shared.save_metadata(outer, metadata)
        shared.require_memory(512)
        control.check(deadline)
        code = control.run([sys.executable, '-B', str(ROOT/'scripts/dynamic_validator.py'), str(run)],
                           block/'validation.log', 'production-validation', cwd=ROOT, timeout=None, deadline=deadline,
                           progress_reader=lambda: {**reader(), 'detail': 'Repeating every case with the independent checker'})
        if code:
            raise shared.check_failure(f'Independent production validation failed with exit {code}', code, block/'validation.log')
        completed_run(parent, digest, *recorded)
        if shared.sha256(retained) != digest:
            raise CodedError('VALIDATION_FAILED', 'Retained JAR changed during validation')
        record.update(validation='PASS', validation_wall_seconds=control.last_measurement['wall_seconds'],
                      replay=scenario.replay_status(block/'validation.log', (validator.VALID_PREFIX,)))
        artifact = json.loads((run/'run.json').read_text())
        record.update(artifact_revision=artifact.get('git_revision'), artifact_dirty=artifact.get('git_dirty'),
                      max_heap_bytes=artifact.get('max_heap_bytes'))
        outcome = results(run)
        control.check(deadline)
        metadata['results'], summary = outcome, table(outcome) + real_vms(run, args.resolved)
        (outer/'summary.txt').write_text(summary, encoding='utf-8')
        diagnostic = metadata['source_dirty'] or args.skip_build or record['artifact_dirty'] is not False \
            or record['artifact_revision'] != metadata['source_revision']
        metadata.update(status='complete', validation='PASS', diagnostic=diagnostic,
                        artifact_revision=record['artifact_revision'], artifact_dirty=record['artifact_dirty'])
        control.render('complete', {'done': plan['expected_cases'],
                                    'detail': f'VALIDATED: {plan["expected_cases"]} dynamic cases; retained: {outer}',
                                    'extra_lines': [record['replay']]}, force=True)
        code = 0
    except shared.Interrupted as error:
        code = 128 + error.signum
        metadata.update(status='interrupted', error=f'Interrupted by signal {error.signum}')
    except shared.DeadlineExceeded as error:
        code = 124
        metadata.update(status='timeout', error=str(error))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        code = getattr(error, 'exit_code', 0) or (code if code not in (0, 1) else 1)
        shared.failed(metadata, error)
    finally:
        if metadata['status'] in ('failed', 'timeout', 'interrupted'):
            metadata['validation'] = 'NOT_RUN'
            try:
                control.render(metadata['status'], {'detail': metadata['error'] + f'; retained: {outer}'}, force=True)
            except shared.PresentationError:
                pass
        code = shared.finish(control, metadata, code, outer, console, on_complete)
        if outer and not supplied_dashboard:
            try:
                if code == 0:
                    print('\n' + summary)
                print(f'Retained results: {shared.sanitize(outer)}')
            except (OSError, ValueError):
                pass
    return code


if __name__ == '__main__':
    sys.exit(main())
