"""Tables of a `dynamic` run for `lattora report`: energy, work, delay and moves, paired against `None`.

Large files are read one row at a time. Memory grows with the VMs of one case and with the number of cases,
not with rounds or moves. How each VM ended, the totals and the sentence of each pair come from dynamic_runner,
so the report and `lattora run` use the same rule. Its total divides summed energies; the comparisons here are means of percentages.
"""
from array import array
from bisect import bisect_left
import csv
from itertools import groupby
from pathlib import Path

import dynamic_runner as runner
from lattora_picture import busy
import recorded_cloud
import report_stats as stats
from report_static import COMPARISON_SHOWN, comparison_columns, fact_table, provenance, rows
from report_tables import Column, Table
from statistics_validator import quantile
from stress_validator import load

MEASURES = {'energy_kj': 'Energy', 'slowdown_mean': 'Mean slowdown'}
BASELINE = 'None'
MOVE_RESULTS = ('done', 'rejected', 'aborted', 'dropped', 'cut')
ENERGY = ('idle', 'cpu', 'boot')
# Upper ends of the slowdown groups. They are fixed, so that counting needs no memory and no choice after the fact.
SLOWDOWN_ENDS = (1.0, 1.01, 1.05, 1.10, 1.25, 1.5, 2.0)
SLOWDOWN_GROUPS = ('exactly 1', 'to 1.01', 'to 1.05', 'to 1.10', 'to 1.25', 'to 1.5', 'to 2', 'above 2')


def arrivals(path):
    """Arrival and run time of every VM of one trace, as two compact arrays."""
    times, lengths = array('q'), array('q')
    for row in rows(path):
        times.append(int(row['arrival_ms']))
        lengths.append(int(row['run_ms']))
    return times, lengths


def spread(values):
    """(mean, 95th percentile by linear interpolation) or two empty values."""
    return (stats.average(values), quantile(sorted(values), 0.95)) if values else (None, None)


def delays(run):
    """{(replication, re-planner): wait and slowdown of one case}, and the slowdown counts per re-planner."""
    found, counts, trace = {}, {}, (None, None, None)
    with (run/'raw/vms.csv').open(encoding='utf-8', newline='') as stream:
        reader = csv.DictReader(stream)
        for (replication, name), group in groupby(reader, lambda row: (row['replication'], row['replanner'])):
            if trace[0] != replication:
                trace = (replication, *arrivals(run/f'traces/replication-{replication}.csv'))
            _, times, lengths = trace
            wait, slowdown, vms = array('d'), array('d'), 0
            count = counts.setdefault(name, dict.fromkeys((*SLOWDOWN_GROUPS, 'unfinished', 'rejected'), 0))
            for row in group:
                vm, vms = int(row['vm_id']), vms + 1
                if row['start_ms']:
                    wait.append((int(row['start_ms']) - times[vm]) / 1000)
                if row['status'] == 'FINISHED':
                    slowdown.append((int(row['end_ms']) - times[vm]) / lengths[vm])
                    count[SLOWDOWN_GROUPS[bisect_left(SLOWDOWN_ENDS, slowdown[-1])]] += 1
                else:
                    count[row['status'].lower()] += 1
            (wait_mean, wait_p95), (slow_mean, slow_p95) = spread(wait), spread(slowdown)
            found[replication, name] = {
                'wait_vms': len(wait), 'wait_missing': vms - len(wait), 'wait_mean_s': wait_mean, 'wait_p95_s': wait_p95,
                'slowdown_vms': len(slowdown), 'slowdown_missing': vms - len(slowdown), 'slowdown_mean': slow_mean,
                'slowdown_p95': slow_p95}
    return found, counts


def decision_times(run, names, interval_ms):
    """Real time per planning round. It is a measurement of this machine, not a result of the model."""
    seen = {name: [0, 0, 0, 0] for name in names}
    for row in rows(run/'timing/decisions.csv'):
        entry, spent = seen[row['replanner']], int(row['wall_ns'])
        entry[:] = entry[0] + 1, entry[1] + spent, max(entry[2], spent), entry[3] + (spent > interval_ms * 1_000_000)
    return Table('decision_times', 'Real time per planning round', ('replanner',), [
        Column('replanner', 'Re-planner'), Column('rounds', 'Rounds'), Column('mean_ms', 'Mean (ms)', 2),
        Column('longest_ms', 'Longest (ms)', 2), Column('slower_than_interval', 'Rounds longer than the re-planning interval')],
        [{'replanner': name, 'rounds': count, 'mean_ms': total / count / 1e6, 'longest_ms': longest / 1e6, 'slower_than_interval': slow}
         for name, (count, total, longest, slow) in seen.items() if count])


def collect(run, baseline=None, validation=None):
    """Every table of the report, in a dictionary by name, plus the facts about the run the text needs."""
    run = Path(run)
    if baseline not in (None, BASELINE):
        raise ValueError(f'Dynamic runs are always compared with {BASELINE}, which every run contains')
    resolved, manifest = load(run/'config/resolved.json'), load(run/'run.json')
    names = resolved['replanners']
    raw = list(rows(run/'raw/cases.csv'))
    outcomes = runner.vm_outcomes(run/'raw/vms.csv')
    delay, counts = delays(run)
    cases = [case_row(row, delay[row['replication'], row['replanner']]) for row in raw]
    by_key = {(case['replication'], case['replanner']): case for case in cases}
    others = [name for name in names if name != BASELINE]
    hashes = {case['replication']: case['trace_sha256'] for case in cases}
    observed = dict(zip(hashes, stats.observations(list(hashes.values()))))
    workloads = len(set(observed.values()))
    pairs = pair_rows(raw, outcomes, by_key)
    tables = [run_table(resolved, manifest, cases, workloads, validation), planner_table(runner.totals(raw), cases), case_table(cases),
              move_table(names, cases), slowdown_table(names, counts)]
    cloud = recorded_cloud.facts(run, resolved, runner.comparison_facts(raw, outcomes)[0], runner.most_hosts(run, resolved['horizon_ms'])) if 'trace' in resolved else None
    if cloud:
        tables += cloud_tables(cloud, recorded_cloud.stays(run, resolved['horizon_ms']), resolved['horizon_ms'])
    if others:
        tables += [pair_table(pairs), comparison_table(others, pairs, by_key, observed), decision_times(run, others, resolved['replan_every_ms'])]
    return {'tables': {table.name: table for table in tables}, 'resolved': resolved, 'manifest': manifest, 'names': names,
            'cloud': cloud, 'others': others, 'baseline': BASELINE, 'default_baseline': BASELINE, 'workloads': workloads,
            'unequal': [pair for pair in pairs if not pair['same_outcome']], 'equal': [pair for pair in pairs if pair['same_outcome']]}


def cloud_tables(found, stays, horizon):
    """The answer of a run with the VMs of `recorded-cloud`: the ways to run the servers, and how full they were."""
    servers, parts = found['servers'], {recorded_cloud.ALL_ON: found['switching_off']['all_servers_on_parts_kwh'], **{recorded_cloud.label(found, name): kwh for name, kwh in found['energy_parts_kwh'].items()}}
    yield Table('servers', 'Servers for these VMs', ('fact',), [Column('fact', 'Fact'), Column('value', 'Value')], [
        {'fact': 'needed_at_least', 'value': servers['needed_at_least']}, {'fact': 'servers_in_the_run', 'value': servers['given']},
        {'fact': 'vms_without_a_server', 'value': servers['vms_without_a_server']}, {'fact': 'assumed_cpu_use_percent', 'value': found['cpu_use_percent']}])
    yield Table('ways', 'Energy of the ways to run the servers', ('way',), [
        Column('way', 'Way'), Column('energy_kwh', 'Energy (kWh)', 0), Column('saving_percent', 'Saving (%)', 1), Column('against', 'Against'), *(Column(f'{part}_kwh', f'{name} (kWh)', 0) for part, name in zip(ENERGY, ('Idle', 'CPU', 'Boot'))), Column('origin', 'Where the number comes from')],
        [{'way': way, 'energy_kwh': kwh, 'saving_percent': percent, 'against': '' if percent is None else note.removeprefix('against '), **{f'{part}_kwh': parts[way][part] for part in ENERGY}, 'origin': recorded_cloud.CALCULATED if way == recorded_cloud.ALL_ON else 'simulated'}
         for way, kwh, percent, note in recorded_cloud.steps(found)])
    hours = -(-horizon // 3600000)
    yield Table('servers_in_use', 'Servers in use, as a mean of each hour', ('hour', 'replanner'), [Column('hour', 'Hour'), Column('replanner', 'Re-planner'), Column('servers', 'Servers', 1)],
                [{'hour': hour, 'replanner': name, 'servers': count} for name in found['energy_kwh'] for hour, count in enumerate(busy(recorded_cloud.in_use(stays.get(name, ())), hours * 3600000, hours))])
    if found['fullness_percent_by_day']:
        yield Table('fullness', 'CPU that is reserved on the servers in use, without moves', ('day',), [Column('day', 'Day'), Column('reserved_percent', 'Reserved (%)', 1)],
                    [{'day': day, 'reserved_percent': percent} for day, percent in enumerate(found['fullness_percent_by_day'], 1)])


def case_row(row, delay):
    """One case in readable units. Percent and share are of all VMs of the case."""
    vms = sum(int(row[status]) for status in ('finished', 'rejected', 'unfinished'))
    late, undecided = int(row['violations']), int(row['undecided'])
    return {'replication': int(row['replication']), 'replanner': row['replanner'], 'trace_sha256': row['trace_sha256'], 'vms': vms,
            **{status: int(row[status]) for status in ('finished', 'rejected', 'unfinished')},
            **{f'energy_{part}_kj': int(row[f'energy_{part}_mj']) / 1e6 for part in ENERGY}, 'energy_kj': int(row['energy_mj']) / 1e6,
            # 1000 MIPS-ms are 1 MI, so 1e9 of them are one million MI.
            'work_done_million_mi': int(row['work_done_mips_ms']) / 1e9,
            'work_done_percent': 100 * int(row['work_done_mips_ms']) / int(row['work_total_mips_ms']),
            'sla_low_percent': 100 * late / vms, 'sla_high_percent': 100 * (late + undecided) / vms,
            **{f'moves_{result}': int(row[f'moves_{result}']) for result in MOVE_RESULTS},
            'gib_moved': int(row['ram_moved_mib']) / 1024, 'boots': int(row['boots']), 'planning_rounds': int(row['rounds']), **delay}


def run_table(resolved, manifest, cases, workloads, validation):
    values = {'cases': manifest['expected_cases'], 'replications': resolved['replications'], 'independent_workloads': workloads,
              'vms_per_replication': cases[0]['vms'], 'hosts': sum(host['count'] for host in resolved['hosts']),
              'horizon_h': resolved['horizon_ms'] / 3_600_000, 'unused_hosts': resolved['unused_hosts'],
              'arrival_rule': resolved['arrival_rule'], 'max_wait_s': resolved['max_wait_ms'] / 1000}
    if 'replan_every_ms' in resolved:
        values.update({'replan_every_s': resolved['replan_every_ms'] / 1000, 'max_moves_per_round': resolved['max_moves_per_round'],
                       'move_price_j_per_gib': resolved['move_price_j_per_gib'],
                       'migration_slowdown_percent': resolved['migration_slowdown_percent']})
    values.update({'trace': 'supplied' if 'trace' in resolved else 'generated', 'master_seed': str(resolved['master_seed']),
                   **provenance(manifest, validation)})
    return fact_table(values)


def planner_table(totals, cases):
    """One row per re-planner: sums from dynamic_runner, and means over the replications."""
    result = []
    for total in totals:
        group = [case for case in cases if case['replanner'] == total['replanner']]
        mean = lambda key: stats.average([case[key] for case in group if case[key] is not None])
        vms = sum(case['vms'] for case in group)
        result.append({'replanner': total['replanner'], 'replications': total['cases'], 'vms': vms,
                       **{key: total[key] for key in ('finished', 'rejected', 'unfinished', 'violations', 'undecided', 'boots')},
                       **{key + '_mean': mean(key) for key in ('energy_idle_kj', 'energy_cpu_kj', 'energy_boot_kj', 'energy_kj',
                          'work_done_million_mi', 'work_done_percent', 'wait_mean_s', 'wait_p95_s', 'slowdown_mean', 'slowdown_p95')},
                       'sla_low_percent': 100 * total['violations'] / vms,
                       'sla_high_percent': 100 * (total['violations'] + total['undecided']) / vms, 'sla_range': runner.sla_range(total),
                       'gib_moved_total': sum(case['gib_moved'] for case in group),
                       'wait_missing': sum(case['wait_missing'] for case in group),
                       'slowdown_missing': sum(case['slowdown_missing'] for case in group)})
    return Table('replanners', 'Results per re-planner', ('replanner',), [
        Column('replanner', 'Re-planner'), Column('replications', 'Replications'), Column('vms', 'VMs'), Column('finished', 'Finished'),
        Column('rejected', 'Rejected'), Column('unfinished', 'Unfinished'), Column('violations', 'SLA violations'),
        Column('undecided', 'SLA undecided'), Column('sla_low_percent', 'SLA violations, at least (%)', 1),
        Column('sla_high_percent', 'SLA violations, at most (%)', 1), Column('sla_range', 'SLA violations, range'),
        Column('energy_idle_kj_mean', 'Idle energy (kJ)', 1), Column('energy_cpu_kj_mean', 'CPU energy (kJ)', 1),
        Column('energy_boot_kj_mean', 'Boot energy (kJ)', 1), Column('energy_kj_mean', 'Total energy (kJ)', 1),
        Column('work_done_million_mi_mean', 'Work done (million MI)', 2), Column('work_done_percent_mean', 'Work done (%)', 2),
        Column('wait_mean_s_mean', 'Mean wait (s)', 2), Column('wait_p95_s_mean', '95th percentile wait (s)', 2),
        Column('wait_missing', 'VMs without a wait'), Column('slowdown_mean_mean', 'Mean slowdown', 4),
        Column('slowdown_p95_mean', '95th percentile slowdown', 4), Column('slowdown_missing', 'VMs without a slowdown'),
        Column('boots', 'Boots'), Column('gib_moved_total', 'Memory moved (GiB)', 1)], result)


def case_table(cases):
    return Table('cases', 'Every case', ('replication', 'replanner'), [
        Column('replication', 'Replication'), Column('replanner', 'Re-planner'), Column('trace_sha256', 'Trace hash'),
        Column('vms', 'VMs'), Column('finished', 'Finished'), Column('rejected', 'Rejected'), Column('unfinished', 'Unfinished'),
        *(Column(f'energy_{part}_kj', f'{part.capitalize() if part != "cpu" else "CPU"} energy (kJ)', 1) for part in ENERGY),
        Column('energy_kj', 'Total energy (kJ)', 1), Column('work_done_million_mi', 'Work done (million MI)', 2),
        Column('work_done_percent', 'Work done (%)', 2), Column('wait_vms', 'VMs with a wait'), Column('wait_missing', 'VMs without a wait'),
        Column('wait_mean_s', 'Mean wait (s)', 2), Column('wait_p95_s', '95th percentile wait (s)', 2),
        Column('slowdown_vms', 'VMs with a slowdown'), Column('slowdown_missing', 'VMs without a slowdown'),
        Column('slowdown_mean', 'Mean slowdown', 4), Column('slowdown_p95', '95th percentile slowdown', 4),
        Column('sla_low_percent', 'SLA violations, at least (%)', 1), Column('sla_high_percent', 'SLA violations, at most (%)', 1),
        *(Column(f'moves_{result}', f'Moves {result}') for result in MOVE_RESULTS), Column('gib_moved', 'Memory moved (GiB)', 1),
        Column('boots', 'Boots'), Column('planning_rounds', 'Planning rounds')], cases)


def move_table(names, cases):
    result = []
    for name in names:
        group = [case for case in cases if case['replanner'] == name]
        counts = {move: sum(case[f'moves_{move}'] for case in group) for move in MOVE_RESULTS}
        result.append({'replanner': name, 'planned': sum(counts.values()), **counts,
                       'gib_moved': sum(case['gib_moved'] for case in group), 'boots': sum(case['boots'] for case in group)})
    return Table('moves', 'Moves by result, summed over all replications', ('replanner',), [
        Column('replanner', 'Re-planner'), Column('planned', 'Planned'), *(Column(move, move.capitalize()) for move in MOVE_RESULTS),
        Column('gib_moved', 'Memory moved (GiB)', 1), Column('boots', 'Boots')], result)


def slowdown_table(names, counts):
    result = []
    for name in names:
        total = sum(counts[name].values())
        result += [{'replanner': name, 'slowdown': group, 'vms': count, 'percent': 100 * count / total}
                   for group, count in counts[name].items()]
    return Table('slowdowns', 'How many VMs had which slowdown', ('replanner', 'slowdown'), [
        Column('replanner', 'Re-planner'), Column('slowdown', 'Slowdown'), Column('vms', 'VMs'), Column('percent', 'Share of all VMs (%)', 1)],
        result)


def pair_rows(raw, outcomes, by_key):
    """One row per replication and re-planner. Unless every VM ended the same way there is no saving, only both values."""
    sentences = iter(runner.comparisons(raw, outcomes))
    result = []
    for row, _, same in runner.pairs(raw, outcomes):
        case, base = by_key[int(row['replication']), row['replanner']], by_key[int(row['replication']), BASELINE]
        energy, percent = stats.difference(case['energy_kj'], base['energy_kj']) if same else (None, None)
        slowdown = stats.difference(case['slowdown_mean'], base['slowdown_mean'])[1] if same else None
        work = stats.difference(case['work_done_million_mi'], base['work_done_million_mi'])[1]
        result.append({'replication': case['replication'], 'replanner': case['replanner'], 'trace_sha256': case['trace_sha256'],
                       'same_outcome': same, 'finished': case['finished'], 'finished_none': base['finished'],
                       'energy_kj': case['energy_kj'], 'energy_none_kj': base['energy_kj'],
                       'work_done_percent': case['work_done_percent'], 'work_done_none_percent': base['work_done_percent'],
                       'work_difference_percent': work,
                       'energy_difference_kj': energy, 'energy_difference_percent': percent, 'slowdown_difference_percent': slowdown,
                       'statement': next(sentences)})
    return result


def pair_table(pairs):
    return Table('pairs', 'Each replication against None', ('replication', 'replanner'), [
        Column('replication', 'Replication'), Column('replanner', 'Re-planner'), Column('trace_sha256', 'Trace hash'),
        Column('same_outcome', 'Same outcome for every VM'), Column('finished', 'Finished'), Column('finished_none', 'Finished, None'),
        Column('energy_kj', 'Energy (kJ)', 1), Column('energy_none_kj', 'Energy, None (kJ)', 1),
        Column('work_done_percent', 'Work done (%)', 2), Column('work_done_none_percent', 'Work done, None (%)', 2),
        Column('work_difference_percent', 'Difference in work done (%)', 2),
        Column('energy_difference_kj', 'Energy difference (kJ)', 1), Column('energy_difference_percent', 'Energy difference (%)', 2),
        Column('slowdown_difference_percent', 'Mean slowdown difference (%)', 3), Column('statement', 'In words')], pairs,
        ('replication', 'replanner', 'same_outcome', 'finished', 'finished_none', 'energy_kj', 'energy_none_kj', 'work_done_percent',
         'work_done_none_percent', 'energy_difference_percent', 'work_difference_percent'))


def comparison_table(others, pairs, by_key, observed):
    """Energy and mean slowdown against None. One replication with unequal outcomes forbids a claim for that re-planner.

    Unequal progress of VMs that still run at the horizon forbids a claim about energy. The mean slowdown has only finished VMs.
    """
    result = []
    for measure in MEASURES:
        for name in others:
            own = [pair for pair in pairs if pair['replanner'] == name]
            values = [(observed[pair['replication']], *((by_key[pair['replication'], who][measure] if pair['same_outcome'] else None)
                                              for who in (name, BASELINE))) for pair in own]
            blocked = None if all(pair['same_outcome'] for pair in own) else 'UNEQUAL_WORK'
            work = [pair['work_difference_percent'] for pair in own if pair['work_difference_percent'] is not None]
            uneven = measure == 'energy_kj' and work and stats.average([abs(value) for value in work]) > stats.MAX_WORK_DIFFERENCE_PERCENT
            result.append({'measure': measure, 'replanner': name, 'baseline': BASELINE,
                           'work_difference_percent': stats.average(work) if measure == 'energy_kj' else None,
                           **stats.compare(values, (measure, name), 2 * len(others), blocked=blocked,
                                           caution='UNEQUAL_PROGRESS' if uneven else None)})
    return Table('comparisons', 'Paired comparisons with None', ('measure', 'replanner'), [
        *comparison_columns('replanner', MEASURES), Column('work_difference_percent', 'Mean difference in work done (%)', 2)],
                 stats.finish(result), ('measure', 'replanner', *COMPARISON_SHOWN, 'work_difference_percent'))
