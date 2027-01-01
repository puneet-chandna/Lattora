"""The answer of a run with the VMs of the example `recorded-cloud`: how many servers they need, what saves power, and what is assumed.

Every screen, the report and JSON take their numbers and sentences from here. docs/recorded-cloud.md says where the data comes from.
"""
import csv
import json
from pathlib import Path

from lattora_json import command

TRACE_SHA256 = '88cb2999b6abb096767b0f7724f7afba390789001389c61b707aeac29f348c1f'      # Of recorded-cloud.csv. Runs with other VMs have no such answer.
CALCULATED = 'calculated from this run'
DAY_MS = 86400000
MJ_PER_KWH = 3.6e9         # Millijoule, as in the files of a run.
PARTS = 'idle', 'cpu', 'boot'
REAL = 'Microsoft names 85 to 90 % "on a key utilization metric" for its real servers.'         # Protean, OSDI 2020.
VMS = ('The VMs are a changed part of the Azure Trace for Packing 2020 by Microsoft, licensed under CC-BY 4.0. It belongs to Ori Hadary et al., "Protean: VM Allocation Service at Scale", OSDI 2020.',
       'https://github.com/Azure/AzurePublicDataset/blob/master/AzureTracesForPacking2020.md')


def measured():
    return json.loads(Path(__file__).resolve().with_name('measured-server.json').read_text(encoding='utf-8'))


def rows(path):
    with Path(path).open(encoding='utf-8', newline='') as file:
        yield from csv.DictReader(file)


def stays(run, horizon):
    """{re-planner: [(host, since, until, cores)]}: where the VMs of replication 0 were. A move that was not done changes nothing."""
    run, found, done = Path(run), {}, {}
    cores = {row['vm_id']: int(row['pes']) for row in rows(run/'traces/replication-0.csv')}
    for row in rows(run/'raw/moves.csv'):
        if row['result'] == 'DONE':
            done.setdefault((row['replanner'], row['vm_id']), []).append(row)
    for row in rows(run/'raw/vms.csv'):
        if row['placed_ms']:
            host, since, need, here = row['first_host'], int(row['placed_ms']), cores[row['vm_id']], found.setdefault(row['replanner'], [])
            for move in done.get((row['replanner'], row['vm_id']), ()):
                here.append((host, since, int(move['end_ms']), need))
                host, since = move['target'], int(move['start_ms'])
            here.append((host, since, int(row['end_ms'] or horizon), need))
    return found


def in_use(found):
    """[[(since, until)] of each server]: when it had a VM. `found`: the stays of one case."""
    spans = {}
    for host, since, until, _ in sorted(found, key=lambda stay: stay[1]):
        here = spans.setdefault(host, [])
        if here and since <= here[-1][1]:
            here[-1] = here[-1][0], max(until, here[-1][1])
        else:
            here.append((since, until))
    return list(spans.values())


def fullness(found, horizon, pes):
    """The part of the CPU in percent that is reserved on the servers in use, for each day. `found`: the stays of a case without moves."""
    days = -(-horizon // DAY_MS)
    reserved, used = [0] * days, [0] * days
    spread = lambda since, until: ((day, min(until, (day + 1) * DAY_MS) - max(since, day * DAY_MS)) for day in range(since // DAY_MS, min(days, -(-until // DAY_MS))))
    for _, since, until, cores in found:
        for day, length in spread(since, until):
            reserved[day] += cores * length
    for since, until in (span for spans in in_use(found) for span in spans):
        for day, length in spread(since, until):
            used[day] += length
    return [100 * part / (time * pes) if time else None for part, time in zip(reserved, used)]


def always_on(resolved, hosts, still):
    """((idle, CPU, boot) energy in mJ of the case without moves if no server had been switched off, None), or (None, why there is no such number).
    Alike servers need the same power for the same work wherever a VM is, so only idle power comes in and boots go out.
    `hosts`: the rows of raw/hosts.csv of this case. `still`: VMs without a server, and VMs that only the waiting for a boot kept from finishing."""
    if resolved['unused_hosts'] != 'off':
        return None, 'every server stayed on in this run'
    if len(resolved['hosts']) != 1:
        return None, 'the servers are not all alike'
    if len(hosts) != resolved['hosts'][0]['count']:
        return None, 'the record of the servers is not complete'
    if still:
        return None, 'not the same VMs would have finished if every server had stayed on'
    idle, horizon = resolved['hosts'][0]['idle_w'], resolved['horizon_ms']
    return (sum(int(row['energy_idle_mj']) + idle * (horizon - int(row['on_ms'])) for row in hosts), sum(int(row['energy_cpu_mj']) for row in hosts), 0), None


def cpu_use(resolved):
    """The CPU use in percent that the power of the servers stands for, or None if it is not a measured number of this server."""
    server = measured()
    watts = {(round(server['idle_w']), watt): int(load) for load, watt in server['watts_at_load_percent'].items()}
    found = {watts.get((host['idle_w'], host['max_w'])) for host in resolved['hosts']}
    return found.pop() if len(found) == 1 else None


def facts(run, resolved, overall, most):
    """The numbers of the answer, or None if the run has other VMs. `overall`: the savings of dynamic_runner.comparison_facts; `most`: its most_hosts."""
    run = Path(run)
    cases = {row['replanner']: row for row in rows(run/'raw/cases.csv')}
    if {row['trace_sha256'] for row in cases.values()} != {TRACE_SHA256}:
        return None
    first, horizon, count = 'None' if 'None' in cases else next(iter(cases)), resolved['horizon_ms'], sum(host['count'] for host in resolved['hosts'])
    without, full, off, why = int(cases[first]['rejected']), None, None, 'the run has no case without moves'
    if first == 'None':
        trace = {row['vm_id']: row for row in rows(run/'traces/replication-0.csv')}
        waited = sum(row['replanner'] == 'None' and row['placed_ms'] != '' and row['status'] == 'UNFINISHED' and int(trace[row['vm_id']]['arrival_ms']) + int(trace[row['vm_id']]['run_ms']) <= horizon
                     for row in rows(run/'raw/vms.csv'))
        sizes = {host['pes'] for host in resolved['hosts']}
        full = fullness(stays(run, horizon).get('None', ()), horizon, sizes.pop()) if len(sizes) == 1 else None
        off, why = always_on(resolved, [row for row in rows(run/'raw/hosts.csv') if row['replanner'] == 'None'], without + waited)
    energy, all_on, kwh = int(cases[first]['energy_mj']), off and sum(off), lambda row: {name: int(row[f'energy_{name}_mj']) / MJ_PER_KWH for name in PARTS}
    return {'servers': {'needed_at_least': most[first], 'given': count, 'vms_without_a_server': without, 'is_a_lower_limit': True},
            'days': horizon / DAY_MS, 'cpu_use_percent': cpu_use(resolved), 'cpu_use_is_assumed': True,
            'energy_kwh': {name: int(row['energy_mj']) / MJ_PER_KWH for name, row in cases.items()}, 'energy_parts_kwh': {name: kwh(row) for name, row in cases.items()},
            'switching_off': {'saving_percent': off and 100 * (all_on - energy) / all_on, 'all_servers_on_kwh': off and all_on / MJ_PER_KWH, 'all_servers_on_parts_kwh': off and {name: amount / MJ_PER_KWH for name, amount in zip(PARTS, off)},
                              'calculated_from_this_run': True, 'simulated': False, 'no_number_because': why},
            'moving': [{'algorithm': pair['algorithm'], 'saving_percent': pair['saving_percent'],
                        'together_percent': 100 * (all_on - int(cases[pair['algorithm']]['energy_mj'])) / all_on if off and pair['saving_percent'] is not None else None, 'together_is_calculated_from_this_run': True,
                        'moves': int(cases[pair['algorithm']]['moves_done'])} for pair in overall],
            'fullness_percent_by_day': full}


EXPECT = 'Real servers are kept less full, so expect to need more.'
SAMPLE = 'This is one sample, so other VMs can give other numbers.'


def title(found):
    servers = found['servers']
    if servers['vms_without_a_server']:
        return f'{servers["given"]:,} servers are not enough: {servers["vms_without_a_server"]:,} VMs found none'
    return f'These VMs need at least {servers["needed_at_least"]:,} servers'


def against(percent, other):
    return f'saved nothing against {other}' if abs(percent) < .05 else f'used {abs(percent):.1f} % {"less" if percent > 0 else "more"} energy than {other}'


def saved(found):
    """What switching off and moving changed: in one sentence if both saved something. The energy table has the parts of it."""
    off, moving = found['switching_off']['saving_percent'], found['moving']
    moves = lambda row: f'{row["algorithm"]}, {row["moves"]:,} {"move" if row["moves"] == 1 else "moves"}'
    if off is not None and off >= .05 and len(moving) == 1 and (moving[0]['saving_percent'] or 0) >= .05:
        return f'Switching off empty servers and moving VMs ({moves(moving[0])}) {against(moving[0]["together_percent"], "leaving all servers on")}.'
    return ' '.join(([] if off is None else [f'Switching off empty servers {against(off, "leaving all servers on")}.']) + [
        f'No number for moving VMs ({moves(row)}): not the same VMs finished.' if row['saving_percent'] is None else f'Moving VMs ({moves(row)}) {against(row["saving_percent"], "no moves")}.' for row in moving])


def fullness_text(found):
    """How full the servers were at first and later, next to what real ones have."""
    full = [value for value in found['fullness_percent_by_day'] or () if value is not None]
    if not full:
        return ''
    later = full[7:]
    return ((f'The servers in use were {full[0]:.0f} % full on day 1 and {sum(later) / len(later):.0f} % in the second week.' if len(full) == 14 else
             f'The servers in use were {min(full):.0f} to {max(full):.0f} % full.') + ' Microsoft names 85 to 90 % for its own.')


def use(found):
    percent = found['cpu_use_percent']
    return (f'Assumed: the servers are all alike, and the VMs use {percent} % of the CPU that they reserve. The data does not say how much it really was.' if percent else
            'The data does not say how much CPU these VMs used. The power of the servers in this run is not one of the measured numbers.')


def answer(found):
    """The sentences below the title, in the same order and the same words everywhere."""
    return list(filter(None, (EXPECT, saved(found), missing(found), fullness_text(found), SAMPLE)))


def another(found):
    """(the reason, the command) of the same run with another CPU use."""
    percent = 30 if found['cpu_use_percent'] != 30 else 10
    watts = measured()['watts_at_load_percent'][str(percent)]
    return (f'To try {percent} % CPU use, set the power that the server draws at that use, {watts} W:',
            command('run', '--profile', 'dynamic', '--preset', 'recorded-cloud', '--set', f'hosts.0.max_w={watts}'))


def sources():
    server = measured()
    return [VMS[0] + ' ' + VMS[1],
            f'The power of a server is from the SPECpower_ssj®2008 result of a {server["server"]} ({server["overall_ssj_ops_per_watt"]:,} overall ssj_ops/watt, published {server["published"]}, read {server["retrieved"]}): {server["source"]}',
            'SPEC® and the benchmark name SPECpower_ssj® are registered trademarks of the Standard Performance Evaluation Corporation, see www.spec.org/power_ssj2008/. The results of Lattora are no SPEC results.']


CREDIT = 'VMs: Microsoft, Azure Trace for Packing 2020, CC-BY 4.0, changed. Power: a SPECpower_ssj®2008 result of Dell Inc. Calculated numbers are no SPEC results.'
ALL_ON = 'All stay on'


def label(found, name):
    """A planner as a step: what it does to the servers."""
    return 'Empty ones off' if name == 'None' and found['switching_off']['saving_percent'] is not None else 'No moves' if name == 'None' else f'VMs moved ({name})' if len(found['moving']) == 1 else name


def steps(found):
    """[(label, kWh, what it saves in percent, against what)]: the ways to run the servers, each compared with the one that it changes."""
    off, lines = found['switching_off'], []
    if off['all_servers_on_kwh'] is not None:
        lines.append((ALL_ON, off['all_servers_on_kwh'], None, CALCULATED))
    for name, kwh in found['energy_kwh'].items():
        row = next((row for row in found['moving'] if row['algorithm'] == name), None)
        if row is None:
            lines.append((label(found, name), kwh, off['saving_percent'], 'against all on' if lines else ''))
        else:
            lines.append((label(found, name), kwh, row['saving_percent'], 'against no moves' if row['saving_percent'] is not None else 'not the same VMs finished'))
    return lines


def energy_title(found):
    return f'Energy in {found["days"]:g} days'


def blocks(found):
    """(heading or None, lines) in the order in which a person needs them."""
    lines, wide = steps(found), max(len(name) for name, *_ in steps(found))
    return [(None, [title(found), *answer(found), use(found)]),
            (energy_title(found), [f'{name:<{wide}}  {kwh:>9,.0f} kWh  {"" if percent is None else change(percent):>7}  {note}'.rstrip() for name, kwh, percent, note in lines]),
            (another(found)[0], [another(found)[1]]), ('Where the data comes from', sources())]


def change(saving):
    return f'{-saving:+.1f} %' if abs(saving) >= .05 else 'equal'


def told(found):
    """The same for JSON: the numbers, and the sentences that belong to them."""
    return {**found, 'text': {'title': title(found), 'answer': answer(found), 'assumed': use(found), 'sources': sources()}}


def brief(found):
    return f'Assumed: {found["cpu_use_percent"]} % CPU use, and servers that are all alike.' if found['cpu_use_percent'] else 'The CPU use is not known.'


def missing(found):
    """Why there is no number for switching off, or nothing."""
    why = found['switching_off']['no_number_because']
    return f'No number for switching off empty servers: {why}.' if why else ''
