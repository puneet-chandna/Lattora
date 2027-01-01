"""Which VM goes on which host in one case of a finished scenario run.

The placement comes from the files that the run recorded; nothing is searched again. A run has one placement for each algorithm and
replication, so this command first chooses one of them.
"""
import argparse
from collections import Counter
import csv
from functools import partial
import io
import json
from math import isclose
from pathlib import Path
import textwrap

from algorithm_table import GIVEN
import cpu_sharing
from lattora_config import numbers, save
from lattora_json import Answer, Failure, command, failure, table
import lattora_runs as runs
from placement_file import cpu_percent, host_names, recorded_overload, vm_names
import run_report
import scenario_runner as scenario

HOSTS, VMS = 30, 200      # So many hosts, with together so many VMs, fit into one answer.
FIELDS = dict(zip(scenario.DEMANDS, ('pes', 'mipsPerPe', 'ramMiB', 'bwMbps', 'storageMiB')))      # The names in the files of a run.
RESOURCES = {key: field for key, field in FIELDS.items() if key != 'mips_per_pe'}


def output_file(text):
    if not text.strip() or text == '-':
        raise argparse.ArgumentTypeError('the CSV goes to a file, so give its name, such as placement.csv')
    return Path(text)


def add_options(parser):
    parser.add_argument('--algorithm', metavar='NAME', help='default: the one with the best value of the objective')
    parser.add_argument('--replication', type=int, metavar='N', help='default: the one with the best value, or 0 if each replication has other VMs')
    parser.add_argument('--output', type=output_file, metavar='FILE.csv', help='also write the host of every VM to a new CSV file')
    parser.add_argument('--replace', action='store_true', help='replace the CSV file if it exists')
    return parser


def answer(options):
    if options.replace and not options.output:
        raise Failure('USAGE', '--replace needs --output FILE.csv.')
    data = runs.find(options.run, options.output_dir)
    folder = Path(data['output_directory'])
    supported(data)
    if problem := runs.problem(data):
        problem.next = (command('explain', folder, '--json'),)
        raise problem
    checked = runs.result(data)
    run, resolved = Path(data['run_directory']), runs.recorded_config(data)
    case, warnings = choose(data, resolved, options)
    warnings += runs.diagnostic_warnings(data)
    replication, algorithm = int(case['replication']), case['algorithm']
    place = next(hosts for key, hosts in runs.placements(run) if key == (replication, algorithm))
    name = f'scenarios/replication-{replication}.json'
    runs.unchanged(data, name)
    inputs = json.loads((run/name).read_text(encoding='utf-8'))['inputs']
    if sum(kind['count'] for kind in resolved['hosts']) != len(inputs['hosts']):
        raise ValueError('the configuration has another number of hosts')
    names, classes = vm_names(resolved, len(place)), [f'hosts.{index}' for index, kind in enumerate(resolved['hosts']) for _ in range(kind['count'])]
    named, cpu = host_names(resolved), scenario.cpu_of(resolved)
    hosts, crowded = used_hosts(inputs, place, names, classes, named), case['status'] == 'OVERLOADED'
    if crowded:
        # Without the rounding of a run, so that a host that is just full does not look overloaded. The worst come first: they are what people look for.
        use, on = cpu['utilizationPercent'] if cpu else 100, Counter()
        for vm, host in zip(inputs['vms'], place):
            on[host] += vm['pes'] * vm['mipsPerPe'] * use
        crowd = recorded_overload(run)
        first = {host['id']: position for position, host in enumerate([*crowd.hosts, *crowd.at_limit])}
        has = {host['id']: host['pes'] * host['mipsPerPe'] for host in inputs['hosts']}
        hosts = sorted(({**host, 'power_w': None, 'cpu_percent': cpu_percent(on[host['id']], has[host['id']])} for host in hosts),
                       key=lambda host: first.get(host['id'], len(first)))
        case['facts']['highest_cpu_percent'] = max(host['cpu_percent'] for host in hosts)
    empty = sorted(set(range(len(classes))) - set(place))
    if options.output:
        write(options, [(vm['id'], names[vm['id']], host, *([named[host]] if named else []), classes[host], *(vm[field] for field in FIELDS.values()))
                        for vm, host in zip(inputs['vms'], place)], named)
    shown = cut(hosts)
    exact = ['--algorithm', algorithm, '--replication', replication]
    following = [command('compare', folder, '--json')]
    if len(shown) < len(hosts) or any(len(host['vms']) < host['vms_total'] for host in shown):
        warnings.append(f'Only {len(shown):,} of {len(hosts):,} hosts in use and {sum(len(host["vms"]) for host in shown):,} of {len(place):,} VMs are shown. '
                        + (f'All VMs are in {options.output}.' if options.output else 'Use --output FILE.csv for all VMs.'))
        if not options.output:
            following.insert(0, command('placement', folder, *exact, '--output', 'placement.csv', '--json'))
    of, held = Counter(classes), Counter(host['class'] for host in hosts)
    claims = checked['claims']
    found = {'run': folder.name, 'algorithm': algorithm, 'replication': replication, 'replications': resolved['replications'], **case['facts'],
             'unused_hosts': resolved['unused_hosts'], **cpu_sharing.answer(cpu), 'hosts_total': len(classes), 'hosts_in_use': len(hosts), 'hosts_empty': len(empty), 'empty_hosts': few([named[host] for host in empty], ', ') if named else ranges(empty),
             'host_classes': [{'class': name, 'hosts': count, 'in_use': held[name]} for name, count in of.items()], 'vms_total': len(place),
             'hosts': shown, 'hosts_shown': len(shown), 'file': options.output and str(options.output.absolute()),
             **({'your_placement': checked['your_placement']} if crowded else {}),
             'claims': {**claims, 'do_not_say': [*claims['do_not_say'], 'This is the best possible placement, unless "lattora compare" proves it',
                                                 'This is the smallest number of hosts that can hold the VMs: nobody checked that']}}
    return Answer('placement', found, text(found, resolved, command('compare', folder)), warnings, following)


def ranges(indexes):
    """0, 1, 2, 5 as 0-2,5. If there are too many ranges, the text ends with three dots."""
    return few(numbers(indexes).split(','), ',')


def few(texts, comma):
    return comma.join(texts[:runs.SHOWN]) + (comma + '...' if len(texts) > runs.SHOWN else '')


def supported(data):
    """Only a scenario has one place for each VM, and names of the user."""
    if data['profile'] == 'dynamic':
        raise Failure('NOT_SUPPORTED', 'In a dynamic run VMs come, move and go, so there is no single placement.', run=Path(data['output_directory']).name,
                      fix='For the number of hosts, see most_hosts_in_use in "lattora results show RUN --json". Where each VM was is in raw/vms.csv and raw/moves.csv of the run.',
                      next=[command('results', 'show', data['output_directory'], '--json')])
    if data['profile'] != 'scenario':
        raise Failure('NOT_SUPPORTED', f'This command needs a scenario run. The VMs of a {data["profile"]} run are drawn, so they have no names.',
                      fix=f'Use a scenario for your own VMs. In {"each part of this run" if data["profile"] == "tuning" else "this run"}, raw/placements.csv has the host of each drawn VM.', run=Path(data['output_directory']).name)


# Which case

def choose(data, resolved, options):
    """(the row of one case with its `facts`, warnings). Only cases with the same VMs are compared."""
    warnings = []
    if options.algorithm not in (None, *resolved['algorithms']):
        raise Failure('USAGE', f'This run has no algorithm "{options.algorithm}".', value=options.algorithm, allowed=resolved['algorithms'],
                      fix='Use one of: ' + ', '.join(resolved['algorithms']) + '.')
    count, replication, same_vms = resolved['replications'], options.replication, scenario.is_listed(resolved)
    if replication is not None and not 0 <= replication < count:
        raise Failure('USAGE', f'This run has no replication {replication}.', value=replication, allowed=f'0 to {count - 1}', fix=f'Use a number from 0 to {count - 1}.')
    if replication is None and not same_vms:
        replication = 0
        if count > 1:
            warnings.append(f'Each of the {count:,} replications has other VMs, so there is no best one. This is replication 0. Choose another with --replication.')
    everything = runs.scenario_cases(data)
    # An overloaded placement has no numbers that could be compared, so it is shown if somebody asks for it or if there is no other one.
    crowded = [row for row in runs.scenario_cases(data, 'OVERLOADED') if replication in (None, int(row['replication']))] if options.algorithm == GIVEN or not everything else []
    if crowded and options.algorithm in (None, GIVEN):
        return {**crowded[0], 'facts': {'objective': resolved['objective']['kind'], 'objective_value': None, 'best_value': False, 'compared_cases': 'run' if same_vms else 'replication',
                                        'better_case': None, 'same_value': [], 'predicted_power_w': None, 'highest_cpu_percent': None}}, warnings
    placed = [row for row in everything if same_vms or int(row['replication']) == replication]
    wanted = [row for row in placed if options.algorithm in (None, row['algorithm']) and replication in (None, int(row['replication']))]
    if not wanted:
        raise nothing_placed(data, everything, options.algorithm, replication)
    value = lambda row: float(row['objective_score'])
    # The same hosts in another order can differ in the last digits.
    equal = lambda row, other: isclose(value(row), value(other), rel_tol=2e-12)
    chosen, best = (next(filter(partial(equal, min(rows, key=value)), rows)) for rows in (wanted, placed))
    others = {}
    for row in placed:
        if row is not chosen and equal(row, chosen):
            others.setdefault(row['algorithm'], []).append(int(row['replication']))
    better = not equal(chosen, best)
    facts = {'objective': resolved['objective']['kind'], 'objective_value': runs.number(value(chosen)), 'best_value': not better,
             'compared_cases': 'run' if same_vms else 'replication',
             'better_case': {'algorithm': best['algorithm'], 'replication': int(best['replication']), 'objective_value': runs.number(value(best))} if better else None,
             'same_value': [{'algorithm': name, 'cases': len(found), 'first_replication': found[0]} for name, found in others.items()],
             'predicted_power_w': runs.number(float(chosen['predicted_power_w'])),
             'highest_cpu_percent': runs.number(100 * float(chosen['predicted_reserved_peak_utilization']))}
    return {**chosen, 'facts': facts}, warnings


def nothing_placed(data, placed, algorithm, replication):
    """The Failure for a case without a placement. `placed` are all cases that have one; only those are named, and `next` shows one."""
    here = list(dict.fromkeys(row['algorithm'] for row in placed if replication in (None, int(row['replication']))))
    others = sorted({int(row['replication']) for row in placed if algorithm in (None, row['algorithm'])})
    where = '' if replication is None else f' in replication {replication}'
    fix, following = [], []
    if others:
        fix.append(f'{algorithm or "An algorithm"} found one in replication {ranges(others)}: use --replication {others[0]}.')
        following.append((*(('--algorithm', algorithm) if algorithm else ()), '--replication', others[0]))
    if here:
        fix.append(f'Algorithms that found one{where}: ' + ', '.join(here) + '.')
        following.append(('--algorithm', here[0], *(() if replication is None else ('--replication', replication))))
    return Failure('NO_PLACEMENT', (f'{algorithm} found no' if algorithm else 'No algorithm found a') + f' placement of all VMs{where}.', allowed=here or None,
                   run=Path(data['output_directory']).name, fix=' '.join(fix) or None, next=[command('placement', data['output_directory'], *more, '--json') for more in following])


# Hosts and VMs

def used_hosts(inputs, place, names, classes, named):
    """The hosts with a VM in the order of their ids, with what their VMs reserve."""
    on, cpu = {}, inputs.get('cpu')
    for vm, host in zip(inputs['vms'], place):
        on.setdefault(host, []).append(vm)
    found = []
    for index in sorted(on):
        host, vms = inputs['hosts'][index], on[index]
        load = sum(cpu_sharing.demand(vm, cpu)[1] for vm in vms) / (host['pes'] * host['mipsPerPe'])
        found.append({'id': index, **({'name': named[index]} if named else {}), 'class': classes[index], 'power_w': runs.number(host['idleW'] + (host['maxW'] - host['idleW']) * load), 'cpu_percent': runs.number(100 * load),
                      **{key: {'used': sum(vm[field] for vm in vms), 'total': host[field]} for key, field in RESOURCES.items()},
                      **({'overcommit': runs.number(sum(vm['pes'] for vm in vms) / host['pes']), 'cores_allowed': cpu_sharing.allowed_cores(host, cpu)} if cpu else {}),
                      'vms_total': len(vms), 'vms': [{'id': vm['id'], 'name': names[vm['id']]} for vm in vms]})
    return found


def cut(hosts):
    """The first hosts, until there are HOSTS hosts or VMS VMs."""
    shown, left = [], VMS
    for host in hosts[:HOSTS]:
        if left:
            shown.append({**host, 'vms': host['vms'][:left]})
            left -= len(shown[-1]['vms'])
    return shown


def write(options, rows, named):
    if inside := run_report.inside_run(options.output.resolve()):
        raise Failure('USAGE', f'{options.output} is inside the run {inside}, and a run is never changed.', fix='Choose another --output.')
    file = io.StringIO()
    writer = csv.writer(file, lineterminator='\n')
    writer.writerow(('vm_id', 'vm', 'host_id', *(['host'] if named else []), 'host_class', *FIELDS))
    writer.writerows(rows)
    try:
        save(file.getvalue().encode(), options.output, options.replace, ())
    except OSError as error:
        raise failure(error) from error


# Text

def text(found, resolved, compare):
    where, value = found['compared_cases'], lambda number: f'{number:,.6g}'
    crowded, cpu = found.get('your_placement'), scenario.cpu_of(resolved)
    if crowded:
        compared = []
    elif found['best_value']:
        others = [row['algorithm'] + (f' ({row["cases"]} case{"s" if row["cases"] > 1 else ""})' if where == 'run' and found['replications'] > 1 else '') for row in found['same_value']]
        compared = [f'This is the best value of this {where}.', *(['The same value up to rounding, perhaps with another placement: ' + ', '.join(others) + '.'] if others else [])]
    else:
        better = found['better_case']
        compared = [f'Not the best of this {where}: {better["algorithm"]} in replication {better["replication"]} has {value(better["objective_value"])}.']
    lines = [f'{found["run"]}: {found["algorithm"]}, replication {found["replication"]}',
             *([textwrap.fill(crowded['text'], 100)] if crowded else
               [f'Predicted power {found["predicted_power_w"]:,.1f} W, highest CPU use {found["highest_cpu_percent"]:.1f} %',
                f'Objective {found["objective"]}: {value(found["objective_value"])} (lower is better)']), *compared, *([textwrap.fill(cpu_sharing.sentence(cpu), 100)] if cpu else []), '',
             f'{found["hosts_in_use"]:,} of {found["hosts_total"]:,} hosts in use, {found["hosts_empty"]:,} empty'
             + ({'off': ' (switched off)', 'idle': ' (on, so they use their idle power)'}[found['unused_hosts']] if found['hosts_empty'] else '')]
    if len(found['host_classes']) > 1:
        lines.append('In use of each kind: ' + ', '.join(f'{row["class"]} {row["in_use"]:,} of {row["hosts"]:,}' for row in found['host_classes']))
    if found['hosts_empty']:
        lines.append(('Empty hosts: ' if 'name' in found['hosts'][0] else 'Ids of the empty hosts: ') + found['empty_hosts'])
    share = lambda host, key: f'{host[key]["used"]}/{host[key]["total"]}'
    cores = lambda host: share(host, 'pes') + (f' ({100 * host["overcommit"]:.0f} %)' if cpu else '')
    rows = table([('HOST', 'KIND', 'CORES', *(['CPU USE'] if cpu or crowded else []), 'MEMORY', 'NETWORK', 'DISK', 'POWER W'), *(
        (host.get('name', host['id']), host['class'], cores(host), *([f'{host["cpu_percent"]:.0f} %'] if cpu or crowded else []), *(share(host, key) for key in RESOURCES if key != 'pes'),
         '-' if crowded else f'{host["power_w"]:.1f}') for host in found['hosts'])])
    lines += ['', rows[0]]
    for row, host in zip(rows[1:], found['hosts']):
        hidden = host['vms_total'] - len(host['vms'])
        lines += [row, *textwrap.wrap(', '.join(vm['name'] for vm in host['vms']) + (f' and {hidden:,} more' if hidden else ''), 80, initial_indent='      ',
                                      subsequent_indent='      ', break_on_hyphens=False)]
    lines += ['', *(['More than 100 % of the CORES is overcommit. CPU USE is the part of the CPU that the VMs really use.'] if cpu else []),
              *([] if not crowded else ['The overloaded hosts come first. With more than 100 % of CPU USE, the VMs of a host together get', 'less than they need.']
                if crowded['overloaded_hosts_total'] else ['The hosts at their limit come first. CPU USE is without the rounding, so it is not more than 100 %.']), 'Used/total. Memory and disk are in MiB, network in Mbit/s. KIND is the place in the configuration.', '',
              'Nobody checked if fewer hosts are enough. This shows if a better placement is possible:', compare]
    return '\n'.join(lines + (['Wrote ' + found['file']] if found['file'] else []))
