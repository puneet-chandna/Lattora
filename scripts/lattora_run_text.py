"""What the app says about a run: the plan before it, the answer after it, and the reason when it failed."""
import re
import textwrap

from rich.text import Text

from lattora_cases import waiting
from lattora_names import spoken
import lattora_runs as runs


def plan(options, resolved):
    """What a run is going to do, in the order in which it does it."""
    if options.profile == 'scenario':
        sets, names = resolved['replications'], resolved['algorithms']
        vms = resolved['vms']
        first, second = f'{vms["count"] if isinstance(vms, dict) else len(vms):,} VMs are waiting', f'on the same {len(waiting(resolved).capacity):,} hosts'
    elif options.profile == 'dynamic':
        sets, names = resolved['replications'], resolved['replanners']
        first, second = f'{resolved["horizon_ms"] / 3600000:g} hours of arriving VMs', f'on the same {len(waiting(resolved).capacity):,} hosts'
    elif options.profile == 'stress':
        sets, names, first, second = options.replications, ('HO', 'GA', 'FirstFit', 'BestFit'), f'{options.vms:,} VMs are waiting', f'on the same {options.hosts:,} hosts'
    else:
        return 'The frozen workloads', '', 'HO, GA, FirstFit and BestFit', '  place the same VMs.', '', 'Then a second program', '  checks every result.'
    named = textwrap.wrap(', '.join(names), 34)
    return (first, *([f'  {sets:,} different sets of them.'] if sets > 1 else []), '', *named,
            f'  {"each" if len(names) > 1 else "alone"} {second}.', '', 'Then a second program', '  checks every result.')


def shortage(message):
    """(what is missing, how much the VMs need, how much the hosts have), when the engine says so."""
    found = re.search(r'total (\w+) demand (\d+) exceeds total host \w+ capacity (\d+)', message)
    kinds = {'ram_mib': ('memory', 1024, 'GiB'), 'storage_mib': ('disk', 1024, 'GiB'), 'bw_mbps': ('network', 1000, 'Gbit/s'), 'pes': ('cores', 1, 'cores'), 'mips': ('computing power', 1, 'MIPS')}
    return (kinds[found[1]], int(found[2]), int(found[3])) if found and found[1] in kinds else None


def short_text(short, c, width):
    (name, divisor, unit), need, there = short
    held = round(width * there / need)
    return Text.assemble((f'All hosts together have too little {name}.\n\n', c['muted']), (f'{"The VMs need":<16}', c['muted']), ('█' * held, c['high']), ('█' * (width - held), c['hot']), (f'  {need / divisor:,.1f} {unit}\n\n', c['text']),
                         (f'{"The hosts have":<16}', c['muted']), ('█' * held, c['line']), (' ' * (width - held), c['text']), (f'  {there / divisor:,.1f} {unit}', c['text']))


def headline(scene, key=None, short=False):
    """(the answer in one sentence, the facts below it)."""
    if scene.data['state'] in runs.WORKING:
        return 'This run works now', 'Open it to watch.'
    if scene.problem:
        said = scene.problem.message.rstrip('.') + '.'
        return {'INFEASIBLE': 'These VMs cannot fit on these hosts', 'CANCELLED': 'You stopped this run', 'TIME_LIMIT': 'The time limit ended this run',
                'RUN_LOST': 'This run ended without a result', 'RUN_NOT_COMPLETE': 'This run still works'}.get(scene.problem.code, 'This run did not finish'), said[0].upper() + said[1:]
    if scene.day:
        replication, planner = key or (0, scene.day.names[-1])
        lit, day = scene.day.lit((replication, planner)), f'on day {replication + 1}' if scene.day.replications > 1 else 'on average'
        against = next((row for row in scene.result['overall'] if row['algorithm'] == planner), None)
        if against is None or against['saving_percent'] is None:
            return f'{planner}: {lit:.1f} of {len(scene.day.hosts)} hosts are busy {day}', ('Every VM stays where it was placed first' if planner == 'None' else '')
        saving, less = against['saving_percent'], against['work_done_difference_percent']
        moves = next(row['moves'] for row in scene.result['algorithms'] if row['name'] == planner)
        other = scene.day.lit((replication, scene.day.names[0]))
        return (f'{planner} needs {abs(saving):.1f} % {"less" if saving >= 0 else "more"} energy than no moves' if abs(saving) >= .05 else f'{planner} needs as much energy as no moves',
                '   '.join((spoken(moves, 'move'), f'{abs(less):.2f} % {"less" if less < 0 else "more"} work done' if less is not None and abs(less) >= .005 else 'the same work done',
                            f'{lit:.1f} of {len(scene.day.hosts)} hosts busy {day}' + (f', without moves {other:.1f}' if not short else ''))))
    if not scene.cases:
        return f'{scene.name}: complete', ''
    key = key or scene.best()
    case, watts, energy = scene.cases[key], scene.power_of(key), scene.energy_of(key)
    off = len(case.hosts) - case.used
    return (f'{case.algorithm} uses {case.used:,} of {len(case.hosts):,} hosts for {len(case.places):,} VMs',
            '   '.join(part for part in (f'{off:,} {"is" if off == 1 else "are"} {"off" if case.empty == "off" else "idle"}' if off else 'every host is in use', f'{watts:,.0f} W predicted' if watts else '',
                                       f'{energy:,.1f} kJ simulated' if energy else '') if part))
