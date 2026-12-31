"""The report of a `scenario` run."""
import report_charts as charts
from algorithm_table import GIVEN
import cpu_sharing
from report_static import MEASURES
from report_tables import Block, say
import report_text as text
import scenario_runner as scenario


def build(data):
    tables, baseline = data['tables'], data['baseline']
    report, run, algorithms = text.start('scenario', data), tables['run'], tables['algorithms']
    comparisons = tables.get('comparisons')
    at = lambda fact: run.at(fact, 'value')
    report.section('Short answer', say(f'This run places the same VMs with {text.names(data["names"])}. Independent workloads: {{workloads}}, '
                                       'each with {vms} VMs and {hosts} hosts.', workloads=at('independent_workloads'), vms=at('vms'),
                                       hosts=at('hosts')),
                   shared_cpu(data), repeated(data, at), given(data), text.answer(data, MEASURES),
                   'These results hold for the configured workloads, hosts and search effort only.')
    report.section('The run', *crowded_cases(data, at), say('The independent validator checked the run before this analysis: {check}.', check=at('independent_check')), run)
    report.section('Results per algorithm',
                   'The objective score is what the searches minimize; it has no unit. Simulated energy is measured afterwards in the '
                   'simulation. Means cover placed cases only, so two algorithms with different counts of placed cases are not '
                   'directly comparable here.', algorithms, charts.energy_spread(tables, data['names']), tables['distributions'],
                   'Placement time is real time on the machine of the run and includes writing the search trace. It is shown for '
                   'orientation; no claim uses it.')
    if comparisons is not None:
        report.section('Comparison with the baseline',
                       f'The baseline is {baseline}. Each algorithm is compared with it on the same workload, as the difference in percent '
                       'of the baseline. A negative number is less, which is better.',
                       missing_baseline(data), *charts.static_differences(data),
                       text.decisions(data, MEASURES), *ties(data, comparisons), comparisons, text.REASON_CODES)
    if data['searches']:
        report.section('Search progress',
                       'The lines show the best objective score after the same number of evaluations, as the mean over all workloads that '
                       'every search placed. One evaluation takes a different time in different algorithms.', charts.search_progress(data),
                       Block('list', [progress(algorithms, name) for name in data['searches']]), Block('data', tables['convergence']))
    if 'failures' in tables:
        report.section('Cases without a placement', say('{count} cases ended without a placement for every VM. They are results, not '
                       'errors of the run, and they have no energy.', count=at('cases_without_placement')),
                       charts.placed_cases(data), tables['failures'])
    else:
        report.section('Cases without a placement', 'None. Every algorithm placed all VMs in every replication.')
    text.rules_section(report, data)
    text.closing(report, 'scenario', data, limits(data, run), f' --baseline {baseline}{text.replay(data)}')
    return report


def crowded_cases(data, at):
    if 'overloaded_hosts' not in data['tables']:
        return [say('{placed} of {cases} cases have a placement for every VM.', placed=at('placed_cases'), cases=at('cases'))]
    return [say('{simulated} of {cases} cases were simulated. Cases of Given: {count}. They have a placement for every VM too, but it ' + data['crowd'].short()
                + ', so they are calculated and not simulated.', simulated=at('simulated_cases'), cases=at('cases'), count=at('overloaded_cases')), data['tables']['overloaded_hosts']]


def shared_cpu(data):
    cpu = scenario.cpu_of(data['resolved'])
    return f'**{" ".join((cpu_sharing.sentence(cpu), *cpu_sharing.warnings(cpu)))}**' if cpu else None


def repeated(data, at):
    if data['workloads'] == data['resolved']['replications']:
        return None
    return say('**All {replications} replications have the same workload.** Repeating it with another search seed shows how much a search '
               'varies. It is not more evidence about other workloads, so the replications are averaged and count as one.',
               replications=at('replications'))


def given(data):
    if not data['your_placement']:
        return None
    if 'overloaded_hosts' in data['your_placement']:
        return (f'**{data["your_placement"]["text"]}** Given was made outside Lattora. It is not in the tables and charts of this report, only {"its overloaded hosts" if data["crowd"].hosts else "these hosts"} are.'
                + (' Services that run all the time do not finish later on such a host: their users wait.' if data['crowd'].hosts else ''))
    return (f'**{data["your_placement"]["text"]}** `lattora compare` looks for a proof. Given was made outside Lattora and is scored and simulated '
            'like the others. Nobody knows its effort and time.'
            + ('' if data['baseline'] == GIVEN else ' To see every algorithm against it, make this report with `--baseline Given`.'))


def missing_baseline(data):
    row = data['tables']['algorithms'].index[(data['baseline'],)]
    if not row['no_placement']:
        return None
    return say(f'**{data["baseline"]} found no placement in {{failed}} of {{cases}} cases, so no comparison with it can lead to a claim.** '
               'Another baseline can be chosen with `--baseline`; choose it for a reason that does not depend on these results.',
               failed=data['tables']['algorithms'].at(data['baseline'], 'no_placement'), cases=data['tables']['algorithms'].at(data['baseline'], 'cases'))


def ties(data, table):
    """How often both gave exactly the same value."""
    facts = []
    for key, row in table.index.items():
        if row['ties']:
            facts.append(say(f'{key[1]} and {data["baseline"]}, {MEASURES[key[0]].lower()}: equal on {{ties}} of {{pairs}} workloads.',
                             ties=table.at(key, 'ties'), pairs=table.at(key, 'pairs')))
    return ['Ties:', Block('list', facts)] if facts else ['There are no ties with the baseline.']


def progress(table, name):
    if table.index[(name,)]['evaluations_to_best_median'] is None:
        return say(f'{name}: no placement found within {{budget}} evaluations.', budget=table.at(name, 'evaluations'))
    return say(f'{name} last improved after a median of {{reached}} of {{budget}} evaluations.',
               reached=table.at(name, 'evaluations_to_best_median'), budget=table.at(name, 'evaluations'))


def limits(data, run):
    result = ['The workloads are synthetic or supplied by the user, and the model is static: all VMs start together, none moves and none waits.',
              'Energy is simulated with a linear power curve. It is not a measured saving in a real datacenter.',
              *(['Every VM uses the same part of its CPU all the time. Real VMs use more at some times, and then they wait for each other on a host that has '
                 'promised more cores than it has. A plan needs room for those times, and this result does not say how much.']
                if scenario.cpu_of(data['resolved']) else []),
              'The model has no contention, so SLA violations are zero by construction and are not reported as a result.',
              'A result for one search budget says nothing about another budget.']
    if data['unused_idle']:
        result.append('Hosts without a VM stay on and idle in this run, so emptying a host saves no idle power.')
    else:
        result.append('Hosts without a VM count as switched off, without time or energy for switching.')
    if data['resolved']['objective']['kind'] != 'power':
        result.append('The searches did not minimize power alone, so their energy is a side effect and not what they aimed at.')
    if run.index[('replications_unproved',)]['value']:
        result.append(say('In {n} replications no simple rule proved that a placement exists. An algorithm without a placement may have failed '
                          'or the workload may be impossible; `lattora compare` can prove small cases.', n=run.at('replications_unproved', 'value')))
    return result
