"""Tables of a `tuning` run for `lattora report`: the choice, the test and every workload of the test."""
import csv
from pathlib import Path

import cpu_sharing
from report_static import COMPARISON_SHOWN, comparison_columns, fact_table
from report_tables import Column, Table
import scenario_runner as scenario
from stress_validator import load
import tuning_text

COMPARED = 'algorithm', 'population', 'baseline', 'baseline_population'


def scores(directory, planned):
    """(algorithm, population) and the row of each case of one part."""
    run = next((directory/planned['directory']/'artifacts').iterdir())
    with (run/'raw/cases.csv').open(encoding='utf-8', newline='') as file:
        for row in csv.DictReader(file):
            yield (row['algorithm'], int(row['population']) if row['population'] else None), row


def collect(directory, baseline=None, validation=None):
    """Every table of the report, in a dictionary by name, plus the facts that the text needs. The checker has just made the choice and the test again."""
    directory = Path(directory)
    if baseline:
        raise ValueError('--baseline is only for scenario runs. What a tuning run compares was fixed before its start')
    plan, selection, result = (load(directory/f'{name}.json') for name in ('plan', 'selection', 'result'))
    resolved = scenario.resolve_config(plan['config'])
    first = next((directory/selection['runs'][0]['directory']/'artifacts').iterdir())
    manifest, default = load(first/'run.json'), next(row for row in plan['settings'] if row['default'])
    facts = {'runs': len(plan['settings']) + len(selection['runs']), 'workloads_for_the_choice': len(plan['sets']['tuning']['workloads']), 'workloads_for_the_test': result['workloads'],
             'evaluations_for_the_choice': result['evaluations']['tuning'], 'evaluations_for_the_test': result['evaluations']['evaluation'],
             'vms': scenario.vm_count(resolved), 'hosts': sum(host['count'] for host in resolved['hosts']), 'evaluation_budget': default['tries'], 'objective': plan['objective'],
             'unused_hosts': resolved['unused_hosts'], **cpu_sharing.facts(scenario.cpu_of(resolved)), 'master_seed': str(resolved['master_seed']), 'run_id': directory.resolve().name,
             'config_name': resolved['name'], 'plan_sha256': result['plan_sha256'], 'selection_sha256': result['selection_sha256'], 'engine_version': manifest['source_version'],
             'engine_sha256': manifest['artifact_sha256'], 'engine_revision': manifest['git_revision'], 'engine_from_changed_source': manifest['git_dirty'], 'independent_check': validation}
    candidates = [{'algorithm': row['algorithm'], **entry, 'chosen': entry['population'] == row['population']} for row in selection['settings'] for entry in row['candidates']]
    cases = [{'replication': int(row['replication']), 'algorithm': name, 'population': number, 'score': float(row['objective_score']) if row['objective_score'] else None}
             for planned in selection['runs'] for (name, number), row in scores(directory, planned)]
    tables = [
        fact_table(facts),
        Table('algorithms', 'Every method on the workloads of the test', ('algorithm', 'population'), [
            Column('algorithm', 'Algorithm'), Column('population', 'Population'), Column('iterations', 'Iterations'), Column('default', 'Default'), Column('tries', 'Tries for each workload'),
            Column('without_placement', 'Workloads without a placement'), Column('mean_score', 'Mean objective score', 4)], result['methods']),
        Table('comparisons', 'The comparisons of the test', COMPARED, [Column('population', 'Population'), Column('baseline_population', 'Population of the baseline'), *comparison_columns('algorithm', {})[1:]],
              result['comparisons'], (*COMPARED, *COMPARISON_SHOWN)),
        Table('choice', 'Every setting on the workloads of the choice', ('algorithm', 'population'), [
            Column('algorithm', 'Algorithm'), Column('population', 'Population'), Column('iterations', 'Iterations'), Column('default', 'Default'), Column('chosen', 'Chosen'),
            Column('tries', 'Tries for each workload'), Column('without_placement', 'Workloads without a placement'), Column('mean_percent', 'Mean difference to its default (%)', 2)], candidates),
        Table('test_cases', 'Every case of the test', ('replication', 'algorithm', 'population'), [
            Column('replication', 'Workload'), Column('algorithm', 'Algorithm'), Column('population', 'Population'), Column('score', 'Objective score', 4)], cases)]
    earlier = load(directory/'runner.json')
    return {'tables': {table.name: table for table in tables}, 'plan': plan, 'selection': selection, 'result': result, 'answer': tuning_text.answer(plan, selection, result, earlier=earlier),
            'words': tuning_text.Words(plan, selection, result), 'warning': ' '.join(tuning_text.used_before(earlier['tested_before'], resolved['master_seed'])),
            'same': ' '.join(tuning_text.repeated(earlier['same_experiment_as'])), 'unknown': ' '.join(tuning_text.not_known(earlier['not_checked'])), 'resolved': resolved,
            'manifest': {'run_id': directory.resolve().name}, 'baseline': 'fixed for each comparison'}
