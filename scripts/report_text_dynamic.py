"""The report of a `dynamic` run."""
import recorded_cloud
import report_charts as charts
import report_stats as stats
from report_dynamic import MEASURES
from report_tables import Block, say
import report_text as text


def build(data):
    tables = data['tables']
    report, run, planners = text.start('dynamic', data), tables['run'], tables['replanners']
    at = lambda fact: run.at(fact, 'value')
    cloud = data['cloud']
    about = (say(f'This run gives the same VMs to {text.names(data["names"])}; None never moves a VM. '
                 'Independent traces: {traces}, each with {vms} VMs on {hosts} hosts over {hours} hours.', traces=at('independent_workloads'),
                 vms=at('vms_per_replication'), hosts=at('hosts'), hours=at('horizon_h')),)
    if cloud:
        report.section('Short answer', *cloud_answer(data), unequal(data), charts.servers_in_use(data))
    else:
        report.section('Short answer', *about, unequal(data), text.answer(data, MEASURES), 'These results hold for these traces, hosts and settings only.')
    if cloud:
        report.section('What saves power', say(f'Switching off is compared with all servers on. That number is {recorded_cloud.CALCULATED}: nobody simulated it. Moving is compared with the same servers without moves.')
                       if cloud['switching_off']['saving_percent'] is not None else recorded_cloud.missing(cloud), charts.ways(data), tables['ways'], recorded_cloud.credit(short=True))
        report.section('How full the servers were', f'{recorded_cloud.REAL} The servers of this run know none of the other rules of a cloud, so they are fuller. That is why a real data center needs more servers.', charts.fullness(data))
    report.section('The run', *(about if cloud else ()), say('The independent validator checked the run before this analysis: {check}.', check=at('independent_check')), run)
    report.section('Energy and work', 'Energy covers the whole time from the start to the horizon. Values are means over the replications. '
                   'Energy alone does not say which re-planner is better: one that finishes less work also uses less energy.', charts.energy_split(data),
                   Block('columns', (planners, ('replanner', 'replications', 'energy_idle_kj_mean', 'energy_cpu_kj_mean', 'energy_boot_kj_mean',
                                                'energy_kj_mean', 'work_done_percent_mean', 'finished', 'rejected', 'unfinished'))))
    if data['others']:
        report.section('Each replication against None', 'A difference in energy is given only if every VM ended the same way (finished, rejected or '
                       'unfinished) under both re-planners in that replication. Otherwise both energies and the work done stand side by side, because refusing or not finishing '
                       'work also saves energy. A negative difference is less energy. VMs that still run at the horizon may have got further under one of '
                       'the two; the difference in work done shows this. The means here are means of the percentages. `lattora run` divides the '
                       'summed energies instead, so its total can differ a little.', text.answer(data, MEASURES) if cloud else None, *charts.dynamic_differences(data),
                       tables['pairs'], text.decisions(data, MEASURES) if len(tables['comparisons'].rows) > text.SHORT_LIST else None,
                       tables['comparisons'], text.REASON_CODES)
    report.section('Waiting, slowdown and SLA', *delay_text(data, planners),
                   Block('columns', (planners, ('replanner', 'wait_mean_s_mean', 'wait_p95_s_mean', 'wait_missing', 'slowdown_mean_mean',
                                                'slowdown_p95_mean', 'slowdown_missing', 'violations', 'undecided', 'sla_range'))),
                   'The range of SLA violations goes from the certain violations to violations plus undecided VMs. The true value lies in it.',
                   charts.sla(data), charts.slowdowns(data))
    report.section('Moves and boots', 'DONE moves reached their target. REJECTED: the target was full or off when the move could start. ABORTED: the VM '
                   'finished during the copy. DROPPED: the move never started. CUT: it was still copying at the horizon. Only DONE moves '
                   'count as moved memory.', charts.moves(data), tables['moves'])
    if 'decision_times' in tables:
        report.section('Decision time', 'In the simulation a decision takes no time. This table shows the real time on the machine of the run.',
                       *slow(tables['decision_times']), tables['decision_times'])
    if cloud:
        report.section('Where the data comes from', Block('list', recorded_cloud.sources()))
    text.rules_section(report, data, stats.WORK_RULE)
    text.closing(report, 'dynamic', data, limits(data), text.replay(data))
    return report


def cloud_answer(data):
    """The answer of a run with the VMs of `recorded-cloud`, before everything else."""
    found, tables = data['cloud'], data['tables']
    if not found:
        return
    at = lambda fact: tables['servers'].at(fact, 'value')
    yield (say('**{given} servers are not enough: {lost} VMs found none.**', given=at('servers_in_the_run'), lost=at('vms_without_a_server')) if found['servers']['vms_without_a_server'] else
           say('**These VMs used up to {servers} servers at the same time.** ' + recorded_cloud.EXPECT, servers=at('most_in_use')))
    yield from recorded_cloud.answer(found)[1:]
    yield f'**{recorded_cloud.use(found)}**'


def unequal(data):
    """Which re-planners did different work, before any energy is named."""
    names = list(dict.fromkeys(pair['replanner'] for pair in data['unequal']))
    if not names:
        return None
    return (f'**{", ".join(names)} against None: not every VM ended the same way in every replication.** So there is no overall saving. '
            + ('The replications in which every VM ended the same way are listed one by one below.' if data['equal'] else
               'There is no replication in which every VM ended the same way.'))


def delay_text(data, planners):
    yield ('Wait is the time from the arrival of a VM to its start, including a boot of its host. Slowdown is the time from arrival to finish, '
           'divided by the run time at full speed; 1 means no delay at all. ' + text.PERCENTILE + ' The table shows the mean over the '
           'replications of each replication\'s value.')
    yield ('Not every VM has these values. A VM that never started has no wait. A rejected VM has no slowdown and is an SLA violation. For a '
           'VM that is unfinished at the horizon only a lower limit is known: it is a violation if it is already later than 1.10 times its '
           'run time, and otherwise undecided. VMs without a value are counted, but they are not part of the mean or the percentile.')
    facts = [say(f'{name}: {{wait}} VMs without a wait and {{slow}} without a slowdown. The means and percentiles below leave them out.',
                 wait=planners.at(name, 'wait_missing'), slow=planners.at(name, 'slowdown_missing'))
             for name in data['names'] if planners.index[(name,)]['slowdown_missing']]
    yield Block('list', facts) if facts else 'In this run every VM finished, so every VM has both values.'


def slow(table):
    late = [name for (name,), row in table.index.items() if row['slower_than_interval']]
    if not late:
        return ['No decision took longer than the re-planning interval.']
    return ['**Some decisions took longer than the re-planning interval.** In a real datacenter their plans would come too late.',
            Block('list', [say(f'{name}: {{slow}} of {{rounds}} rounds, the longest {{longest}} ms.', slow=table.at(name, 'slower_than_interval'),
                               rounds=table.at(name, 'rounds'), longest=table.at(name, 'longest_ms')) for name in late])]


def limits(data):
    resolved = data['resolved']
    result = ['Energy is simulated with a linear power curve. It is not a measured saving in a real datacenter.',
              ('How much CPU the VMs use is assumed, and it never changes. There is' if data['cloud'] else 'VMs use all of their reserved CPU while they run. There is') + ' no overcommit, no changing demand, no network topology and no failure.',
              'The extra CPU of a move is an assumption of the model.',
              'A planner sees only the VMs that run now, never later arrivals.']
    if resolved['unused_hosts'] == 'off':
        result.append('Empty hosts switch off at once and for free; only booting costs time and energy. This favours moving VMs together.')
    else:
        result.append('Every host stays on for the whole run, so emptying a host saves no idle power.')
    if 'trace' in resolved:
        result.append('The run has one supplied trace. One trace is one observation, however many VMs it has.')
    if any(name not in ('None', 'Drain') for name in data['names']):
        result.append('A search has one random seed per replication and round. How much its result varies with the seed was not measured.')
    return result
