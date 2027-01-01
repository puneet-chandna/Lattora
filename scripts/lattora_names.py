"""The plain names of experiments, and what each algorithm does. The real name of a preset stays visible beside its plain one."""
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from algorithm_table import GIVEN
import lattora_runs as runs

# What a record can raise that somebody has changed or cut off.
WRONG = (ArithmeticError, AttributeError, csv.Error, json.JSONDecodeError, LookupError, MemoryError, RecursionError, StopIteration, TypeError, UnicodeDecodeError)
DAMAGED = (*WRONG, OSError, ValueError)

TITLES = {
    'heterogeneous-hosts': 'Pack 48 VMs onto unequal hosts', 'resource-pressure': 'Pack 36 VMs that only just fit', 'provable-optimum': 'Nine algorithms, ten small puzzles',
    'order-sensitive': 'When the order of the VMs decides', 'known-answer-feasible': 'Two VMs that fit', 'known-answer-tight': 'Two VMs that fill every host',
    'known-answer-tradeoff': 'Power against the fullest host', 'known-answer-infeasible': 'VMs that cannot fit', 'known-answer-inventory': 'A list of single VMs',
    'day-hosts-off': 'A day: does moving VMs save energy?', 'day-planners': 'A day with every planner', 'day-hosts-idle': 'A day when empty hosts stay on',
    'slow-moves': 'Heavy VMs on a slow network', 'recorded-cloud': 'Two weeks with real VMs from a cloud', 'micro': '50 VMs on 10 hosts', 'tiny': '100 VMs on 20 hosts', 'small': '500 VMs on 100 hosts',
    'medium': '2,000 VMs on 400 hosts', 'large': '10,000 VMs on 2,000 hosts', 'xlarge': '20,000 VMs on 4,000 hosts, untested',
    'smoke': 'Smoke: does everything work?', 'explore': 'Explore: 40 cases of the frozen protocol', 'research': 'Research: all 450 cases, with statistics'}
GROUPS = (('Pack VMs onto hosts', 'scenario', ('heterogeneous-hosts', 'resource-pressure', 'provable-optimum', 'order-sensitive', 'known-answer-feasible',
                                               'known-answer-tight', 'known-answer-tradeoff', 'known-answer-inventory', 'known-answer-infeasible')),
          ('Run through a day', 'dynamic', ('recorded-cloud', 'day-hosts-off', 'day-planners', 'day-hosts-idle', 'slow-moves')),
          ('Grow the data center', 'stress', ('micro', 'tiny', 'small', 'medium', 'large', 'xlarge')),
          ('Frozen protocol', '', ('smoke', 'explore', 'research')))
FROZEN = {'smoke': 'One small workload with four algorithms. It shows that the engine and the checks work.',
          'explore': 'Two workloads, five times each, with four algorithms. No research claims.',
          'research': 'Three workloads, thirty times each, then the independent statistics that may claim a difference.'}
FIRST = (('scenario', 'heterogeneous-hosts'), ('dynamic', 'day-hosts-off'), ('stress', 'tiny'))

# What an algorithm does, in one line that needs no other knowledge. A search also says how many placements it tried.
METHODS = {
    'HO': 'a search', 'GA': 'a search', 'RandomSearch': 'random tries, the best one is kept', 'RandomRepair': 'random tries, the best one is kept',
    'RuleStartHO': 'a search that starts from the simple rules', 'FirstFit': 'a rule, takes the first host with room',
    'BestFit': 'a rule, takes the host with the least room left', 'Greedy': 'a rule, takes the host where the VM costs least',
    'GreedyDecreasing': 'the rule Greedy, largest VMs first', GIVEN: 'made outside Lattora, so nobody knows its effort'}
RULES = ('FirstFit', 'BestFit', 'Greedy', 'GreedyDecreasing')       # They place all VMs once and try nothing else.
PLANNERS = {
    'None': 'every VM stays where it was placed first', 'Drain': 'a rule, moves VMs away so that a host can switch off', 'HO': 'a search for better moves',
    'GA': 'a search for better moves', 'RandomSearch': 'random moves, the best ones are kept', 'RuleStartHO': 'a search that starts from the plan of Drain'}


def spoken(value, unit):
    return f'{value:,} {unit}' + ('' if value == 1 else 's')


def lasted(seconds):
    if seconds is None:
        return ''
    return f'{seconds:.1f} s' if seconds < 10 else f'{seconds:.0f} s' if seconds < 100 else f'{seconds / 60:.0f} min' if seconds < 5400 else f'{seconds / 3600:.1f} h'


def called(algorithm):
    """What an algorithm is called on a screen. The placement of the user is none."""
    return 'Your placement' if algorithm == GIVEN else algorithm


def ago(stamp):
    try:
        seconds = (datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds()
    except (TypeError, ValueError):
        return ''
    for size, unit in ((86400, 'd'), (3600, 'h'), (60, 'min')):
        if seconds >= size:
            return f'{int(seconds // size)} {unit} ago'
    return 'just now'


def real(data):
    """The name that a preset, a file or a profile gives a run."""
    try:
        return runs.shared.sanitize(runs.name_of(data) or data['profile'])
    except DAMAGED:
        return 'unknown'


def titled(data):
    """The plain name of a run. A file of the user, or a preset with changes, keeps the name that it gives itself."""
    try:
        name, arguments, size = str(runs.name_of(data) or data['profile']), data.get('arguments') or [], data.get('effective_config')
        if data['profile'] == 'stress' and name not in TITLES and isinstance(size, dict) and isinstance(size.get('vms'), int) and isinstance(size.get('hosts'), int):
            return f'{size["vms"]:,} VMs on {size["hosts"]:,} hosts'
        ready = data['profile'] in FROZEN or data['profile'] == 'stress' or ('--preset', name) in zip(arguments, arguments[1:]) and not data.get('changes')
        return ('Tuning: ' if data['profile'] == 'tuning' else '') + (TITLES[name] if ready and name in TITLES else runs.shared.sanitize(name))
    except DAMAGED:
        return 'A damaged record'


def at_home(path):
    """A path to be read: shorter, and without control characters that a terminal would obey. Only a path that has some is another one for a shell."""
    home, path = runs.shared.sanitize(os.environ.get('HOME', '')), runs.shared.sanitize(path)
    return '~' + path[len(home):] if len(home) > 1 and path.startswith(home + '/') else path


def both_ends(name, width):
    """The name of a host in this width. The end stays, because names such as datacenter-east-01 and datacenter-east-02 differ there."""
    end = (width - 1) * 2 // 3
    return name if len(name) <= width else f'{name[:width - 1 - end]}…{name[-end:]}'


def shortened(text, width):
    return text if len(text) <= width else text[:max(1, width - 1)].rstrip() + '…'


def results_table(found, width):
    """The runs for a person at a terminal: plain names first, and the short RUN that every command accepts."""
    rows = [(ago(data.get('started_at')), titled(data), real(data),
             data['state'] if data['state'] != 'complete' or data.get('validation') == 'PASS' else f'complete, check {data.get("validation") or "missing"}',
             Path(data['output_directory']).name.rpartition('-')[2]) for data in found]
    rows = [('WHEN', 'EXPERIMENT', 'NAME', 'STATE', 'RUN'), *rows]
    wide = [max(len(row[column]) for row in rows) for column in range(5)]
    over = sum(wide) + 8 - width
    if over > 0:        # Names from files can be very long, so both columns give way; the short RUN never does.
        wide[2] = max(min(wide[2], 23), wide[2] - over)
        wide[1] = max(12, wide[1] - max(0, sum(wide) + 8 - width))
    return ['  '.join(shortened(runs.shared.sanitize(cell), size).ljust(size) for cell, size in zip(row, wide)).rstrip() for row in rows]


def presets_table(found):
    """The presets for a person at a terminal, in the groups of the app."""
    known, lines = {row['name']: row for row in found}, []
    for title, profile, names in GROUPS:
        rows = [known[name] for name in names if name in known]
        if rows:
            lines += [*([''] if lines else []), f'{title}: lattora run --profile {profile} --preset NAME',
                      *(f'  {row["name"]:<23}  {TITLES[row["name"]]:<37}  {spoken(row["cases"], "case"):>8}' for row in rows)]
    return lines
