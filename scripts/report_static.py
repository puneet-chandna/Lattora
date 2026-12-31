"""Tables of a `scenario` run for `lattora report`: results per algorithm, paired comparisons and convergence.

Raw files are read one row at a time. Memory grows with cases, not with evaluations or placements.
"""
import csv
from itertools import groupby
from pathlib import Path

from algorithm_table import GIVEN, RULES
import cpu_sharing
from lattora_context import CodedError
import placement_file
import report_stats as stats
from report_tables import AUTO, Column, Table
import scenario_runner as scenario
from stress_validator import load

MEASURES = {'objective_score': 'Objective score', 'observed_energy_j': 'Simulated energy'}
CASE_VALUES = {'objective_score': 'objective_score', 'predicted_power_w': 'predicted_power_w', 'energy_j': 'observed_energy_j',
               'peak_utilization': 'predicted_reserved_peak_utilization'}
CHECKPOINTS = 40


def default_baseline(algorithms):
    """The first simple rule of the run in a fixed order, or its first algorithm."""
    return next((name for name in RULES if name in algorithms), algorithms[0])


def rows(path):
    with Path(path).open(encoding='utf-8', newline='') as stream:
        yield from csv.DictReader(stream)


def provenance(manifest, validation):
    """Which run and engine the numbers come from, for the table of run facts."""
    return {'run_id': manifest['run_id'], 'config_name': manifest['config_name'], 'config_sha256': manifest['config_sha256'],
            'engine_version': manifest['source_version'], 'engine_sha256': manifest['artifact_sha256'],
            'engine_revision': manifest['git_revision'], 'engine_from_changed_source': manifest['git_dirty'],
            'independent_check': validation}


FACT_NAMES = {'vms': 'VMs', 'overcommit_cpu': 'CPU overcommit (promised cores for each core)', 'utilization_percent': 'CPU use of every VM (%)', 'vms_per_replication': 'VMs per replication', 'horizon_h': 'Horizon (hours)', 'max_wait_s': 'Longest wait (s)',
              'replan_every_s': 'Time between planning rounds (s)', 'move_price_j_per_gib': 'Price of a move (J per GiB)',
              'migration_slowdown_percent': 'Slowdown during a move (%)', 'run_id': 'Run ID', 'config_name': 'Configuration',
              'config_sha256': 'Configuration SHA-256', 'engine_sha256': 'Engine SHA-256', 'evaluation_budget': 'Evaluations per search'}


def fact_table(values):
    labels = {key: FACT_NAMES.get(key, key.replace('_', ' ').capitalize()) for key in values}
    return Table('run', 'The run', ('fact',), [Column('fact', 'Fact', names=labels),
                                               Column('value', 'Value')], [{'fact': key, 'value': value} for key, value in values.items()])


def checkpoints(budget):
    """At most about CHECKPOINTS evaluation counts, denser at the start, always with 1 and the full budget."""
    points = {1, budget}
    points.update(max(1, min(budget, round(budget ** (step / CHECKPOINTS)))) for step in range(CHECKPOINTS + 1))
    return sorted(points)


def convergence(path, budget):
    """{(replication, algorithm): (best score at each checkpoint, evaluations until the best score)}."""
    points, found = checkpoints(budget), {}
    with Path(path).open(encoding='utf-8', newline='') as stream:
        reader = csv.reader(stream)
        header = next(reader)
        replication, algorithm, evaluation, best = (header.index(name) for name in (
            'replication', 'algorithm', 'evaluation', 'best_objective_score'))
        for (number, name), group in groupby(reader, lambda row: (row[replication], row[algorithm])):
            values, wanted, last, reached = [], iter(points), None, None
            point = next(wanted)
            for row in group:
                if row[best] and row[best] != last:
                    last, reached = row[best], int(row[evaluation])
                if int(row[evaluation]) == point:
                    values.append(float(last) if last else None)
                    point = next(wanted, None)
            found[int(number), name] = values, reached
    return points, found


def collect(run, baseline=None, validation=None):
    """Every table of the report, in a dictionary by name, plus the facts about the run the text needs."""
    run = Path(run)
    resolved, manifest = load(run/'config/resolved.json'), load(run/'run.json')
    # An overloaded host would look cheaper than it is, so Given has no numbers then, and nothing is compared with it. It has none either if its hosts are only at their limit.
    crowd = placement_file.recorded_overload(run) if any(row['status'] == 'OVERLOADED' for row in rows(run/'raw/cases.csv')) else None
    names = [name for name in resolved['algorithms'] if not crowd or name != GIVEN]
    if not names:
        raise CodedError('NOT_SUPPORTED', f'This run has only Given, and it {crowd.short()}, so there are no numbers for a report. "lattora results show RUN" names these hosts. '
                         'Add an algorithm, such as FirstFit or HO, to get a report.')
    if crowd and baseline == GIVEN:
        raise CodedError('NOT_SUPPORTED', f'Given {crowd.short()}, so it has no watts and energy to compare with. Choose another baseline: ' + ', '.join(names))
    default = default_baseline(names)
    baseline = baseline or default
    if baseline not in names:
        raise ValueError(f'The baseline {baseline} is not in this run. Choose one of ' + ', '.join(names))
    searches = [name for name in names if name in scenario.SEARCH_ALGORITHMS]
    budget = scenario.planned_work(resolved)['evaluation_budget'] if searches else None
    points, traces = convergence(run/'raw/evaluations.csv', budget) if searches else ([], {})
    cases = []
    for row in rows(run/'raw/cases.csv'):
        key = int(row['replication']), row['algorithm']
        if row['status'] == 'OVERLOADED':
            continue
        cases.append({'replication': key[0], 'algorithm': key[1], 'workload': row['scenario_sha256'], 'status': row['status'],
                      'error_code': row['error_code'] or None, 'error_message': row['error_message'] or None,
                      **{name: float(row[column]) if row[column] else None for name, column in CASE_VALUES.items()},
                      'evaluations': int(row['evaluations']),
                      'evaluations_to_best': traces[key][1] if key in traces else None,
                      'placement_time_ms': None if key[1] == GIVEN else int(row['allocation_wall_ns']) / 1e6})
    by_key = {(case['replication'], case['algorithm']): case for case in cases}
    # Every algorithm has the same workload in a replication, so the cases of the baseline name them all.
    observed = stats.observations([by_key[number, baseline]['workload'] for number in range(resolved['replications'])])
    workloads = len(set(observed))
    tables = [run_table(resolved, manifest, workloads, baseline, budget, validation), case_table(cases), algorithm_table(names, cases),
              distribution_table(names, cases)]
    if len(names) > 1:
        tables.append(comparison_table([name for name in names if name != baseline], baseline, by_key, observed))
        tables.append(pair_table(names, baseline, by_key, resolved['replications']))
    if searches:
        tables.append(convergence_table(searches, points, traces, by_key, resolved['replications']))
    if crowd:
        found = [*crowd.hosts, *crowd.at_limit]
        tables.append(Table('overloaded_hosts', 'Hosts at their limit with Given only through the rounding' if not crowd.hosts else 'Hosts that Given overloads' + (', and hosts at their limit only through the rounding' if crowd.at_limit else ''), ('id',), [
            Column('id', 'Host ID'), *([Column('name', 'Host')] if 'name' in found[0] else []), Column('class', 'Kind'), Column('needed_mips', 'MIPS that the VMs need, rounded up'),
            Column('capacity_mips', 'MIPS of the host'), Column('cpu_percent', 'CPU needed (%), without the rounding'), Column('vms_get_percent', 'VMs get (%)')], found))
    failed = [case for case in cases if case['status'] != 'RUN_OK']
    if failed:
        tables.append(Table('failures', 'Cases without a placement', ('replication', 'algorithm'), [
            Column('replication', 'Replication'), Column('algorithm', 'Algorithm'), Column('status', 'Status'),
            Column('error_code', 'Code'), Column('error_message', 'Message')], failed))
    return {'tables': {table.name: table for table in tables}, 'resolved': resolved, 'manifest': manifest, 'names': names,
            'crowd': crowd, 'baseline': baseline, 'default_baseline': default, 'searches': searches, 'budget': budget, 'workloads': workloads,
            'listed': scenario.is_listed(resolved), 'unused_idle': scenario.unused_idle(resolved),
            'your_placement': placement_file.compared(run, rows(run/'raw/cases.csv'), resolved['objective']['kind'], resolved['unused_hosts'], scenario.cpu_of(resolved)) if GIVEN in resolved['algorithms'] else None}


def run_table(resolved, manifest, workloads, baseline, budget, validation):
    feasibility = [entry['kind'] for entry in manifest['feasibility']]
    values = {'cases': manifest['expected_cases'], 'simulated_cases' if manifest.get('overloaded_cases') else 'placed_cases': manifest['successful_cases'],
              'cases_without_placement': manifest['no_placement_cases'], **({'calculated_cases': manifest['overloaded_cases']} if manifest.get('overloaded_cases') else {}), 'replications': resolved['replications'],
              'independent_workloads': workloads, 'vms': scenario.vm_count(resolved),
              'hosts': sum(host['count'] for host in resolved['hosts']), 'evaluation_budget': budget,
              'replications_with_a_known_placement': feasibility.count('CONSTRUCTIBLE'), 'replications_unproved': feasibility.count('UNPROVED'),
              'objective': resolved['objective']['kind'], 'unused_hosts': 'idle' if scenario.unused_idle(resolved) else 'off',
              **cpu_sharing.facts(scenario.cpu_of(resolved)),
              'baseline': baseline, 'master_seed': str(resolved['master_seed']),
              **provenance(manifest, validation)}
    return fact_table(values)


def case_table(cases):
    return Table('cases', 'Every case', ('replication', 'algorithm'), [
        Column('replication', 'Replication'), Column('algorithm', 'Algorithm'), Column('workload', 'Workload hash'),
        Column('status', 'Status'), Column('objective_score', 'Objective score', 4), Column('predicted_power_w', 'Predicted power (W)', 1),
        Column('energy_j', 'Simulated energy (J)', 0), Column('peak_utilization', 'Highest host load (share)', 3),
        Column('evaluations', 'Evaluations'), Column('evaluations_to_best', 'Evaluations until best'),
        Column('placement_time_ms', 'Placement time (ms)', 2)], cases)


def algorithm_table(names, cases):
    result = []
    for name in names:
        group = [case for case in cases if case['algorithm'] == name]
        placed = [case for case in group if case['status'] == 'RUN_OK']
        mean = lambda key: stats.average([case[key] for case in placed])
        reached = [case['evaluations_to_best'] for case in placed if case['evaluations_to_best'] is not None]
        result.append({'algorithm': name, 'cases': len(group), 'placed': len(placed), 'no_placement': len(group) - len(placed),
                       **{key + '_mean': mean(key) for key in CASE_VALUES}, 'evaluations': group[0]['evaluations'],
                       'evaluations_to_best_median': stats.describe(reached)['median'],
                       'placement_time_ms_median': stats.describe([case['placement_time_ms'] for case in group if case['placement_time_ms'] is not None])['median']})
    return Table('algorithms', 'Results per algorithm', ('algorithm',), [
        Column('algorithm', 'Algorithm'), Column('cases', 'Cases'), Column('placed', 'Placed'), Column('no_placement', 'No placement'),
        Column('objective_score_mean', 'Mean objective score', 4), Column('predicted_power_w_mean', 'Mean predicted power (W)', 1),
        Column('energy_j_mean', 'Mean simulated energy (J)', 0), Column('peak_utilization_mean', 'Mean highest host load (share)', 3),
        Column('evaluations', 'Evaluations per case'), Column('evaluations_to_best_median', 'Median evaluations until best', 1),
        Column('placement_time_ms_median', 'Median placement time (ms)', 2)], result,
        ('algorithm', 'placed', 'no_placement', 'objective_score_mean', 'energy_j_mean', 'evaluations', 'evaluations_to_best_median',
         'placement_time_ms_median'))


def distribution_table(names, cases):
    result = []
    for measure, column in (('objective_score', 'objective_score'), ('observed_energy_j', 'energy_j')):
        for name in names:
            values = [case[column] for case in cases if case['algorithm'] == name and case[column] is not None]
            result.append({'measure': measure, 'algorithm': name, **stats.describe(values)})
    return Table('distributions', 'Spread over the placed cases', ('measure', 'algorithm'), [
        Column('measure', 'Measure', names={'objective_score': 'Objective score', 'observed_energy_j': 'Simulated energy (J)'}),
        Column('algorithm', 'Algorithm'), Column('n', 'Cases'), *(
            Column(key, label, AUTO) for key, label in (('mean', 'Mean'), ('sd', 'Standard deviation'), ('min', 'Smallest'),
                                                     ('q1', 'First quartile'), ('median', 'Median'), ('q3', 'Third quartile'),
                                                     ('max', 'Largest')))], result)


def comparison_columns(who, measures):
    """The columns every paired comparison has, for static and dynamic runs."""
    return [Column('measure', 'Measure', names=measures), Column(who, who.capitalize().replace('Replanner', 'Re-planner')), Column('baseline', 'Baseline'),
            Column('replications', 'Replications'), Column('workloads', 'Independent workloads'), Column('pairs', 'Complete pairs'),
            Column('lower', 'Lower'), Column('ties', 'Equal'), Column('higher', 'Higher'),
            Column('mean_difference', 'Mean difference', AUTO), Column('mean_percent', 'Mean difference (%)', 2),
            Column('median_percent', 'Median difference (%)', 2), Column('effect_dz', 'Effect size (mean / SD)', 2),
            Column('ci95_low_percent', '95 % interval, low (%)', 2), Column('ci95_high_percent', '95 % interval, high (%)', 2),
            Column('low_percent', 'Interval, low (%)', 2), Column('high_percent', 'Interval, high (%)', 2),
            Column('sign_test_p', 'Sign test p', 4), Column('sign_test_p_holm', 'Corrected p', 4),
            Column('decision', 'Decision'), Column('reason', 'Reason')]


COMPARISON_SHOWN = ('decision', 'mean_percent', 'low_percent', 'high_percent', 'sign_test_p_holm', 'effect_dz', 'pairs', 'lower', 'ties',
                    'higher', 'reason')


def comparison_table(names, baseline, by_key, observed):
    """Every other algorithm against the baseline, on the same workloads, for both measures."""
    result = []
    for measure, column in (('objective_score', 'objective_score'), ('observed_energy_j', 'energy_j')):
        for name in names:
            pairs = [(workload, by_key[number, name][column], by_key[number, baseline][column])
                     for number, workload in enumerate(observed)]
            result.append({'measure': measure, 'algorithm': name, 'baseline': baseline,
                           **stats.compare(pairs, (measure, name), len(names) * len(MEASURES))})
    return Table('comparisons', 'Paired comparisons with the baseline', ('measure', 'algorithm'), comparison_columns('algorithm', MEASURES),
                 stats.finish(result), ('measure', 'algorithm', *COMPARISON_SHOWN))


def pair_table(names, baseline, by_key, replications):
    """The differences behind the comparisons, one row per replication and algorithm."""
    result = []
    for number in range(replications):
        for name in names:
            if name != baseline:
                case, other = by_key[number, name], by_key[number, baseline]
                percent = {key: stats.difference(case[column], other[column])[1]
                           for key, column in (('objective_percent', 'objective_score'), ('energy_percent', 'energy_j'))}
                result.append({'replication': number, 'algorithm': name, 'baseline': baseline, 'workload': case['workload'], **percent})
    return Table('pairs', 'Paired differences per replication', ('replication', 'algorithm'), [
        Column('replication', 'Replication'), Column('algorithm', 'Algorithm'), Column('baseline', 'Baseline'),
        Column('workload', 'Workload hash'), Column('objective_percent', 'Objective score difference (%)', 3),
        Column('energy_percent', 'Energy difference (%)', 3)], result)


def convergence_table(searches, points, traces, by_key, replications):
    """Mean best score after the same number of evaluations, over the workloads that every search placed."""
    shared = [number for number in range(replications)
              if all(by_key[number, name]['status'] == 'RUN_OK' for name in searches)]
    result = []
    for name in searches:
        for position, evaluations in enumerate(points):
            values = [traces[number, name][0][position] for number in shared]
            found = [value for value in values if value is not None]
            result.append({'algorithm': name, 'evaluations': evaluations, 'workloads': len(shared), 'with_placement': len(found),
                           'mean_best_score': stats.average(found) if len(found) == len(shared) else None})
    return Table('convergence', 'Best score after the same number of evaluations', ('algorithm', 'evaluations'), [
        Column('algorithm', 'Algorithm'), Column('evaluations', 'Evaluations'), Column('workloads', 'Workloads'),
        Column('with_placement', 'Workloads with a placement so far'), Column('mean_best_score', 'Mean best objective score', 4)], result)
