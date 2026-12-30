"""The plain names of experiments. The real name of a preset stays visible beside it."""
from datetime import datetime, timezone

import lattora_runs as runs

TITLES = {
    'heterogeneous-hosts': 'Pack 48 VMs onto unequal hosts', 'resource-pressure': 'Pack 36 VMs that only just fit', 'provable-optimum': 'Nine algorithms, ten small puzzles',
    'order-sensitive': 'When the order of the VMs decides', 'known-answer-feasible': 'Two VMs that fit', 'known-answer-tight': 'Two VMs that fill every host',
    'known-answer-tradeoff': 'Power against the fullest host', 'known-answer-infeasible': 'VMs that cannot fit', 'known-answer-inventory': 'A list of single VMs',
    'day-hosts-off': 'A day: does moving VMs save energy?', 'day-planners': 'A day with every planner', 'day-hosts-idle': 'A day when empty hosts stay on',
    'slow-moves': 'Heavy VMs on a slow network', 'micro': '50 VMs on 10 hosts', 'tiny': '100 VMs on 20 hosts', 'small': '500 VMs on 100 hosts',
    'medium': '2,000 VMs on 400 hosts', 'large': '10,000 VMs on 2,000 hosts', 'xlarge': '20,000 VMs on 4,000 hosts',
    'smoke': 'Smoke: does everything work?', 'explore': 'Explore: 40 cases of the frozen protocol', 'research': 'Research: all 450 cases, with statistics'}
GROUPS = (('Pack VMs onto hosts', 'scenario', ('heterogeneous-hosts', 'resource-pressure', 'provable-optimum', 'order-sensitive', 'known-answer-feasible',
                                               'known-answer-tight', 'known-answer-tradeoff', 'known-answer-inventory', 'known-answer-infeasible')),
          ('Run through a day', 'dynamic', ('day-hosts-off', 'day-planners', 'day-hosts-idle', 'slow-moves')),
          ('Grow the data center', 'stress', ('micro', 'tiny', 'small', 'medium', 'large', 'xlarge')),
          ('Frozen protocol', '', ('smoke', 'explore', 'research')))
FROZEN = {'smoke': 'One small workload with four algorithms. It shows that the engine and the checks work.',
          'explore': 'Two workloads, five times each, with four algorithms. No research claims.',
          'research': 'Three workloads, thirty times each, then the independent statistics that may claim a difference.'}
FIRST = (('scenario', 'heterogeneous-hosts'), ('dynamic', 'day-hosts-off'), ('stress', 'tiny'))


def spoken(value, unit):
    return f'{value:,} {unit}' + ('' if value == 1 else 's')


def lasted(seconds):
    if seconds is None:
        return ''
    return f'{seconds:.1f} s' if seconds < 10 else f'{seconds:.0f} s' if seconds < 100 else f'{seconds / 60:.0f} min' if seconds < 5400 else f'{seconds / 3600:.1f} h'


def ago(stamp):
    try:
        seconds = (datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds()
    except (TypeError, ValueError):
        return ''
    for size, unit in ((86400, 'd'), (3600, 'h'), (60, 'min')):
        if seconds >= size:
            return f'{int(seconds // size)} {unit} ago'
    return 'just now'


def titled(data):
    name = runs.name_of(data) or data['profile']
    return TITLES.get(name, name)
