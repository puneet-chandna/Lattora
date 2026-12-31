#!/usr/bin/env python3
"""Dynamic workloads in Python: configuration, traces and a complete second simulation (stdlib only).

Written from docs/dynamic-format.md, not from the Java engine, so equal results are evidence that
both follow the contract. Every quantity is a whole number; fractions are compared over a common
denominator. Memory grows with hosts and VMs: rounds and moves are handed over as they happen.

HO, GA, RandomSearch and RuleStartHO run through search_replay, which repeats the engine's searches from
their seed. HO and RuleStartHO need library functions whose last bit Java leaves open. This script uses its
own values of them, so such a round may rarely end with another plan than Java's; dynamic_validator.py tells
such rounds apart.

Usage: python3 scripts/dynamic_model.py CONFIG OUTPUT_DIRECTORY
"""
import argparse
from collections import namedtuple
from decimal import Decimal
from functools import cached_property
import hashlib
from heapq import heappop, heappush
import math
from operator import le
from pathlib import Path
import re
import sys

from scenario_runner import CONFIG_NAME, INT_MAX, LONG_MAX, LONG_MIN, OPTIMIZER_KEYS, ConfigError, parse_request, read_request
import search_replay
from statistics_validator import JavaRandom, seed

PHASE = 'dynamic'
SEARCHES = ('HO', 'GA', 'RandomSearch', 'RuleStartHO')
REPLANNERS = ('None', 'Drain', *SEARCHES)
ARRIVAL_RULES = ('FirstFit', 'BestFit', 'Greedy')
MAX_TIME_MS = 2678400000
MAX_ROUNDS = 10000
MAX_REPLICATIONS = 1000
MAX_VMS = 100000
MAX_HOSTS = 1000
MAX_HOST_CLASSES = 16
MAX_HOST_MIPS = 1000000
MAX_LISTED_VALUES = 4096
DEFAULT_SLOWDOWN = 10

NO_OVERCOMMIT = 'overcommit is only possible in a scenario: in a dynamic experiment every VM uses all of its CPU'
NO_OVERLOAD = 'placement.cpu_overload is only possible in a scenario: in a dynamic experiment Lattora chooses every host and never overloads one'
TOP_KEYS = ('config_version', 'name', 'master_seed', 'replications', 'horizon_ms', 'unused_hosts', 'arrival_rule',
            'max_wait_ms', 'replanners', 'replan_every_ms', 'max_moves_per_round', 'move_price_j_per_gib',
            'migration_slowdown_percent', 'optimizer', 'hosts', 'trace', 'generate')
REPLAN_BOUNDS = {'replan_every_ms': (1000, 86400000), 'max_moves_per_round': (1, 1000),
                 'move_price_j_per_gib': (0, 1000000000), 'migration_slowdown_percent': (0, 90)}
HOST_BOUNDS = {'count': (1, MAX_HOSTS), 'pes': (1, INT_MAX), 'mips_per_pe': (1, INT_MAX), 'ram_mib': (1, INT_MAX),
               'bw_mbps': (1, INT_MAX), 'storage_mib': (1, INT_MAX), 'idle_w': (1, 10000), 'max_w': (1, 10000),
               'migration_mib_per_s': (1, 1000000)}
BOOT_BOUNDS = {'boot_ms': (0, 86400000), 'boot_w': (0, 10000)}
SIZES = ('pes', 'mips_per_pe', 'ram_mib', 'bw_mbps', 'storage_mib')
DRAWS = {'gap_ms': (0, MAX_TIME_MS), 'run_ms': (1, MAX_TIME_MS), **{size: (1, INT_MAX) for size in SIZES}}
TRACE_FIELDS = ('vm_id', 'arrival_ms', 'run_ms', *SIZES)
TRACE_BOUNDS = {'arrival_ms': (0, MAX_TIME_MS), **{field: DRAWS[field] for field in TRACE_FIELDS[2:]}}
# The longest valid trace: the header, and in every row a VM ID, seven other numbers and eight separators.
MAX_TRACE_BYTES = len(','.join(TRACE_FIELDS)) + 1 + MAX_VMS * (5 + 7 * 10 + 8)
WHOLE_NUMBER = re.compile('0|[1-9][0-9]*')

HEADERS = {
    'raw/cases.csv': 'replication,replanner,trace_sha256,rounds,evaluations,moves_planned,moves_done,moves_rejected,'
                     'moves_aborted,moves_dropped,moves_cut,ram_moved_mib,boots,finished,rejected,unfinished,violations,'
                     'undecided,energy_idle_mj,energy_cpu_mj,energy_boot_mj,energy_mj,work_done_mips_ms,work_total_mips_ms',
    'raw/hosts.csv': 'replication,replanner,host_id,on_ms,booting_ms,busy_percent_mips_ms,boots,energy_idle_mj,'
                     'energy_cpu_mj,energy_boot_mj',
    'raw/vms.csv': 'replication,replanner,vm_id,status,first_host,last_host,placed_ms,start_ms,end_ms,moves_done,'
                   'remaining_percent_ms,sla',
    'raw/rounds.csv': 'replication,replanner,round,time_ms,evaluations,score_stay_mj,score_plan_mj,moves_planned',
    'raw/moves.csv': 'replication,replanner,round,plan_order,vm_id,source,target,planned_ms,start_ms,end_ms,result',
}
MOVE_RESULTS = ('DONE', 'REJECTED', 'ABORTED', 'DROPPED', 'CUT')

OFF, BOOTING, ON = 'OFF', 'BOOTING', 'ON'
WAITING, STARTING, RUNNING, FINISHED, REJECTED = 'WAITING', 'STARTING', 'RUNNING', 'FINISHED', 'REJECTED'

HostType = namedtuple('HostType', [key for key in HOST_BOUNDS if key != 'count'] + ['boot_ms', 'boot_w'])
Request = namedtuple('Request', TRACE_FIELDS[1:])


# Configuration

def _integer(value, minimum, maximum):
    # Compare before converting: a literal such as 1e999999999 must not be expanded.
    return (isinstance(value, (int, Decimal)) and not isinstance(value, bool)
            and minimum <= value <= maximum and value == int(value))


def _fields(value, allowed, path):
    """The given keys of an object; null counts as missing and an unknown key is an error."""
    if not isinstance(value, dict):
        raise ConfigError(f'{path} must be an object')
    prefix = path + '.' if path else ''
    for key in value:
        if key not in allowed:
            raise ConfigError(f'unknown field: {prefix}{key}')
    return {key: entry for key, entry in value.items() if entry is not None}


def _number(given, key, bounds, path=''):
    name = f'{path}.{key}' if path else key
    if not _integer(given.get(key), *bounds):
        raise ConfigError(f'{name} must be an integer from {bounds[0]} to {bounds[1]}')
    return int(given[key])


def _choice(given, key, allowed):
    if given.get(key) not in allowed:
        raise ConfigError(f'{key} must be one of ' + ', '.join(allowed))
    return given[key]


def _host_classes(value, unused_hosts):
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_HOST_CLASSES:
        raise ConfigError(f'hosts must be an array of 1 to {MAX_HOST_CLASSES} classes')
    classes = []
    for index, entry in enumerate(value):
        path = f'hosts[{index}]'
        given = _fields(entry, (*HOST_BOUNDS, *BOOT_BOUNDS), path)
        host = {key: _number(given, key, bounds, path) for key, bounds in HOST_BOUNDS.items()}
        if host['max_w'] < host['idle_w']:
            raise ConfigError(f'{path}.max_w must be at least idle_w')
        if host['pes'] * host['mips_per_pe'] > MAX_HOST_MIPS:
            raise ConfigError(f'{path}.pes multiplied by mips_per_pe must not exceed {MAX_HOST_MIPS}')
        for key, bounds in BOOT_BOUNDS.items():
            if unused_hosts == 'off':
                host[key] = _number(given, key, bounds, path)
            elif key in given:
                raise ConfigError(f'{path}.{key} is only allowed when unused_hosts is off')
        classes.append(host)
    if sum(host['count'] for host in classes) > MAX_HOSTS:
        raise ConfigError(f'hosts must not add up to more than {MAX_HOSTS} hosts (count)')
    return classes


def _generate(value):
    given = _fields(value, ('vms', *DRAWS), 'generate')
    resolved = {'vms': _number(given, 'vms', (1, MAX_VMS), 'generate')}
    for key, bounds in DRAWS.items():
        path, entry = f'generate.{key}', given.get(key)
        if isinstance(entry, list):
            if not 1 <= len(entry) <= MAX_LISTED_VALUES or not all(_integer(number, *bounds) for number in entry):
                raise ConfigError(f'{path} must list 1 to {MAX_LISTED_VALUES} integers from {bounds[0]} to {bounds[1]}')
            resolved[key] = [int(number) for number in entry]
        elif isinstance(entry, dict):
            ends = _fields(entry, ('min', 'max'), path)
            low, high = _number(ends, 'min', bounds, path), _number(ends, 'max', bounds, path)
            if low > high:
                raise ConfigError(f'{path}.min must not exceed max')
            if high - low + 1 > INT_MAX:
                raise ConfigError(f'{path} must not span more than {INT_MAX} values')
            resolved[key] = {'min': low, 'max': high}
        else:
            raise ConfigError(f'{path} must be a list of integers or an object with min and max')
    return resolved


def round_limit(resolved):
    """The largest possible number of planning rounds in one case."""
    return (resolved['horizon_ms'] - 1) // resolved['replan_every_ms']


def search_budget(optimizer):
    """Evaluations of one search, without the one for "move nothing"."""
    return optimizer['population'] * (1 + 3 * optimizer['iterations'])


def _optimizer(value, resolved):
    given = _fields(value, OPTIMIZER_KEYS, 'optimizer')
    optimizer = {'population': _number(given, 'population', (2, INT_MAX), 'optimizer'),
                 'iterations': _number(given, 'iterations', (1, INT_MAX), 'optimizer')}
    if optimizer['population'] % 2:
        raise ConfigError('optimizer.population must be even')
    searches = resolved['replications'] * sum(name in SEARCHES for name in resolved['replanners'])
    # One search must fit too, as in scenario documents: this only matters when there is no round at all.
    if max(1, searches * round_limit(resolved)) * search_budget(optimizer) > INT_MAX:
        raise ConfigError(f'optimizer must not lead to more than {INT_MAX} evaluations in one search or the whole run')
    return optimizer


def resolve(document):
    """The document with defaults filled in and re-planners in canonical order, or a ConfigError naming the field."""
    if isinstance(document, dict) and 'overcommit' in document:
        raise ConfigError(NO_OVERCOMMIT)
    if isinstance(document, dict) and isinstance(document.get('placement'), dict) and 'cpu_overload' in document['placement']:
        raise ConfigError(NO_OVERLOAD)
    given = _fields(document, TOP_KEYS, '')
    resolved = {'config_version': _number(given, 'config_version', (1, 1))}
    name = given.get('name')
    if not isinstance(name, str) or re.fullmatch(CONFIG_NAME, name) is None:
        raise ConfigError('name must be a string matching ' + CONFIG_NAME)
    resolved['name'] = name
    resolved['master_seed'] = _number(given, 'master_seed', (LONG_MIN, LONG_MAX))
    resolved['replications'] = _number(given, 'replications', (1, MAX_REPLICATIONS))
    resolved['horizon_ms'] = _number(given, 'horizon_ms', (1, MAX_TIME_MS))
    resolved['unused_hosts'] = _choice(given, 'unused_hosts', ('off', 'idle'))
    resolved['arrival_rule'] = _choice(given, 'arrival_rule', ARRIVAL_RULES)
    resolved['max_wait_ms'] = _number(given, 'max_wait_ms', (0, MAX_TIME_MS))
    names = given.get('replanners')
    if (not isinstance(names, list) or any(entry not in REPLANNERS for entry in names)
            or len(set(names)) != len(names) or 'None' not in names):
        raise ConfigError('replanners must be an array without duplicates from ' + ', '.join(REPLANNERS)
                          + ' and must contain None')
    resolved['replanners'] = [entry for entry in REPLANNERS if entry in names]
    for key, bounds in REPLAN_BOUNDS.items():
        if len(names) > 1:
            optional = {'migration_slowdown_percent': DEFAULT_SLOWDOWN}
            resolved[key] = _number({**optional, **given}, key, bounds)
        elif key in given:
            raise ConfigError(f'{key} is only allowed when replanners has more than None')
    if len(names) > 1 and round_limit(resolved) > MAX_ROUNDS:
        raise ConfigError(f'replan_every_ms must not give more than {MAX_ROUNDS} rounds before horizon_ms')
    if any(name in SEARCHES for name in names):
        if 'optimizer' not in given:
            raise ConfigError('optimizer is required when replanners has ' + ', '.join(SEARCHES))
        resolved['optimizer'] = _optimizer(given['optimizer'], resolved)
    elif 'optimizer' in given:
        raise ConfigError('optimizer is only allowed when replanners has ' + ', '.join(SEARCHES))
    resolved['hosts'] = _host_classes(given.get('hosts'), resolved['unused_hosts'])
    if ('trace' in given) == ('generate' in given):
        raise ConfigError('exactly one of trace and generate is required')
    if 'trace' in given:
        file = _fields(given['trace'], ('file',), 'trace').get('file')
        if not isinstance(file, str) or not file or '\0' in file or any('\ud800' <= letter <= '\udfff' for letter in file):
            raise ConfigError('trace.file must be a file name')
        if resolved['replications'] != 1:
            raise ConfigError('replications must be 1 with trace')
        resolved['trace'] = {'file': file}
    else:
        resolved['generate'] = _generate(given['generate'])
    return resolved


def read_config(path):
    """Strictly read and resolve one configuration file."""
    return resolve_request(read_request(path))


def resolve_request(data):
    """Strictly parse and resolve the bytes of one configuration file."""
    try:
        return resolve(parse_request(data))
    except RecursionError as error:
        raise ConfigError('invalid JSON: nested too deeply') from error


def host_types(resolved):
    """One HostType per host, by host ID."""
    return [HostType(*(entry.get(key, 0) for key in HostType._fields))
            for entry in resolved['hosts'] for _ in range(entry['count'])]


# Trace

def _misfit(request, types):
    """The first field that no host left by the earlier fields can hold, or None when an empty host fits.

    PEs and MIPS per PE that fit an empty host always fit its total MIPS, so the product needs no check.
    """
    for field in ('mips_per_pe', 'pes', 'ram_mib', 'bw_mbps', 'storage_mib'):
        types = [host for host in types if getattr(request, field) <= getattr(host, field)]
        if not types:
            return field
    return None


def parse_trace(data, resolved):
    """The requests of a trace's exact bytes, by VM ID; anything invalid names its row and field."""
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError as error:
        before = data[:error.start].split(b'\n')
        field = TRACE_FIELDS[min(before[-1].count(b','), len(TRACE_FIELDS) - 1)]
        raise ConfigError(f'trace row {len(before)}: {field} is not valid UTF-8') from error
    header, *lines = text.split('\n')
    if header != ','.join(TRACE_FIELDS):
        raise ConfigError('trace row 1: the header must be exactly ' + ','.join(TRACE_FIELDS))
    if not lines or lines.pop() != '':
        raise ConfigError(f'trace row {len(lines) + 2}: the file must end with a line feed')
    if not 1 <= len(lines) <= MAX_VMS:
        raise ConfigError(f'trace must have 1 to {MAX_VMS} rows (vm_id)')
    types = [HostType(*(entry.get(key, 0) for key in HostType._fields)) for entry in resolved['hosts']]
    requests, previous, misfits = [], 0, {}
    for row, line in enumerate(lines, 2):
        def reject(field, message):
            raise ConfigError(f'trace row {row}: {field} {message}')
        cells = line.split(',')
        if len(cells) != len(TRACE_FIELDS):
            reject(TRACE_FIELDS[min(len(cells), len(TRACE_FIELDS) - 1)],
                   f'is wrong: the row has {len(cells)} values instead of {len(TRACE_FIELDS)}')
        for field, cell in zip(TRACE_FIELDS, cells):
            if WHOLE_NUMBER.fullmatch(cell) is None:
                reject(field, 'must be a whole number without sign or leading zeros')
            if len(cell) > 10:
                reject(field, 'is too large')
        vm_id, *values = map(int, cells)
        if vm_id != row - 2:
            reject('vm_id', f'must be {row - 2}')
        request = Request(*values)
        for field, (low, high) in TRACE_BOUNDS.items():
            if not low <= getattr(request, field) <= high:
                reject(field, f'must be from {low} to {high}')
        if request.arrival_ms < previous:
            reject('arrival_ms', 'must not decrease')
        if request.arrival_ms >= resolved['horizon_ms']:
            reject('arrival_ms', 'must be below horizon_ms')
        previous = request.arrival_ms
        size = request[2:]
        if size not in misfits:
            misfits[size] = _misfit(request, types)
        if misfits[size] is not None:
            reject(misfits[size], 'does not fit any empty host')
        requests.append(request)
    return requests


def generate_trace(resolved, replication):
    """The exact bytes of one replication's generated trace."""
    def draw(random, values):
        if isinstance(values, list):
            return values[random.integer(len(values))]
        return values['min'] + random.integer(values['max'] - values['min'] + 1)

    ranges = resolved['generate']
    timing, sizes = (JavaRandom(seed(resolved['master_seed'], PHASE, resolved['name'], replication, component))
                     for component in ('timing', 'sizes'))
    lines, arrival = [','.join(TRACE_FIELDS)], 0
    for vm_id in range(ranges['vms']):
        arrival += draw(timing, ranges['gap_ms'])
        run = draw(timing, ranges['run_ms'])
        lines.append(','.join(map(str, [vm_id, arrival, run] + [draw(sizes, ranges[size]) for size in SIZES])))
    return ('\n'.join(lines) + '\n').encode()


# Simulation

ABSENT = (1 << 62,) * 6
STAY = -1          # what a gene below 0.5 asks for, in place of a host's position


class FitIndex:
    """Six-value entries in a fixed order; finds the first entry from a position that is within a limit everywhere.

    A binary tree of minimums skips whole groups that cannot fit.
    """

    def __init__(self, entries):
        self.size = 1
        while self.size < len(entries):
            self.size *= 2
        self.nodes = [ABSENT] * self.size + list(entries) + [ABSENT] * (self.size - len(entries))
        for node in range(self.size - 1, 0, -1):
            self.nodes[node] = tuple(map(min, self.nodes[2 * node], self.nodes[2 * node + 1]))

    def get(self, position):
        return self.nodes[self.size + position]

    def set(self, position, entry):
        node = self.size + position
        self.nodes[node] = entry
        while node > 1:
            node //= 2
            self.nodes[node] = tuple(map(min, self.nodes[2 * node], self.nodes[2 * node + 1]))

    def first(self, limit, start=0):
        if start >= self.size:
            return None
        node = self.size + start
        while True:
            if all(map(le, self.nodes[node], limit)):
                if node >= self.size:
                    return node - self.size
                node *= 2
            else:
                while node % 2:
                    node //= 2
                if node == 0:
                    return None
                node += 1


class Host:
    """One host's reservations and the time and work added up until `since`."""
    __slots__ = ('id', 'type', 'total', 'state', 'free', 'vms', 'move', 'rate', 'since', 'boot_end',
                 'on_ms', 'booting_ms', 'busy', 'boots')

    def __init__(self, host_id, kind, state):
        self.id, self.type, self.state = host_id, kind, state
        self.total = kind.pes * kind.mips_per_pe
        # What a VM may still ask for: MIPS per PE, then the five reserved resources.
        self.free = (kind.mips_per_pe, kind.pes, self.total, kind.ram_mib, kind.bw_mbps, kind.storage_mib)
        self.vms = set()       # VMs placed here, including one that is moving away
        self.move = None       # the active move this host takes part in
        self.rate = self.since = self.boot_end = 0
        self.on_ms = self.booting_ms = self.busy = self.boots = 0

    @property
    def reserved(self):
        return self.total - self.free[2]

    def settle(self, now):
        gap, self.since = now - self.since, now
        if self.state == ON:
            self.on_ms += gap
            self.busy += self.rate * gap
        elif self.state == BOOTING:
            self.booting_ms += gap

    def energy(self):
        """Idle, CPU and boot energy in mJ."""
        kind = self.type
        return (kind.idle_w * self.on_ms, (kind.max_w - kind.idle_w) * self.busy // (100 * self.total),
                kind.boot_w * self.booting_ms)


class Vm:
    """One VM's state; `remaining` counts percent-milliseconds and is exact at `since`."""
    __slots__ = ('id', 'request', 'demand', 'mips', 'state', 'host', 'move', 'remaining', 'rate', 'since', 'finish_at',
                 'first_host', 'placed', 'start', 'end', 'moves_done')

    def __init__(self, vm_id, request):
        self.id, self.request = vm_id, request
        self.mips = request.pes * request.mips_per_pe
        self.demand = (request.mips_per_pe, request.pes, self.mips, request.ram_mib, request.bw_mbps, request.storage_mib)
        self.state = WAITING
        self.host = self.move = self.finish_at = self.first_host = self.placed = self.start = self.end = None
        self.remaining, self.rate, self.since, self.moves_done = 100 * request.run_ms, 0, 0, 0


class Move:
    """A planned move; it is active once `start` is set."""
    __slots__ = ('round', 'order', 'vm', 'source', 'target', 'planned', 'start', 'end')

    def __init__(self, number, order, vm, target, now):
        self.round, self.order, self.vm, self.source, self.target = number, order, vm, vm.host, target
        self.planned, self.start, self.end = now, None, None


def fits(demand, free):
    return all(map(le, demand, free))


class SearchRound:
    """One round of a search: what may move, and the plan and score of any genes.

    A plan is a list of (VM, target host) in VM ID order. `place`, `score`, `by_power`, `wanted` and `rule_starts`
    are what search_replay needs.
    """
    by_power = True

    def __init__(self, case, algorithm):
        self.case, self.algorithm, self.number = case, algorithm, case.round
        self.targets = [host for host in case.hosts if host.state == ON]
        self.vms = [vm for vm in map(case.vms.__getitem__, sorted(vm_id for host in self.targets for vm_id in host.vms))
                    if vm.move is None]
        self.final = case.mips_after_moves()
        self.parts = list(map(case.host_score, case.hosts, self.final))
        self.stay = sum(self.parts)
        self.possible = bool(self.vms) and len(self.targets) > 1

    def place(self, low, high, choose=None):
        """The plan of these genes; low and high are the ends of what each gene may be on another Java platform."""
        limit, plan, room = self.case.max_moves, [], {}
        for vm, lowest, highest in zip(self.vms, low, high):
            if highest < 0.5:
                continue
            if len(plan) == limit:
                break
            last = self.choice(highest)
            first = last if lowest == highest else self.choice(lowest)
            if first != last:
                # Certain only if the VM stays whatever the gene really is.
                if any(self.allowed(vm, self.targets[at], room) for at in range(max(0, first), last + 1)):
                    raise search_replay.Inconclusive('last-bit differences between Java platforms may change a move')
                continue
            target = self.targets[last]
            if self.allowed(vm, target, room):
                self.add(vm, target, plan, room)
        return plan

    def choice(self, gene):
        """What a gene asks for, possible or not: the position of a host in `targets`, or STAY."""
        count = len(self.targets)
        return STAY if gene < 0.5 else min(count - 1, int((gene - 0.5) * 2 * count))

    def wanted(self, low, high):
        """The choice of a gene between these ends, which RuleStartHO compares to avoid repeats."""
        choice = self.choice(low)
        if low != high and choice != self.choice(high):
            raise search_replay.Inconclusive('last-bit differences between Java platforms may change a wanted host')
        return choice

    @cached_property
    def drained(self):
        """Score and moves of Drain's plan for this same round and state; the case itself does not change."""
        _, score, _, plan = self.case.drain()
        return score, plan

    def rule_starts(self):
        """RuleStartHO's first member as genes that give Drain's moves, or None (a random one) if Drain plans none."""
        moves = {vm.id: target.id for vm, target in self.drained[1]}
        position = {host.id: at for at, host in enumerate(self.targets)}
        return [[0.5 + (position[moves[vm.id]] + 0.5) / (2 * len(self.targets)) if vm.id in moves else 0.25
                 for vm in self.vms] if moves else None]

    @staticmethod
    def allowed(vm, target, room):
        """Whether the VM may move there; `room` holds what the plan so far leaves on its targets."""
        return target is not vm.host and fits(vm.demand, room.get(target.id, target.free))

    @staticmethod
    def add(vm, target, plan, room):
        free = room.get(target.id, target.free)
        room[target.id] = (free[0], *(have - need for have, need in zip(free[1:], vm.demand[1:])))
        plan.append((vm, target))

    def exact_score(self, plan):
        """The plan's score in mJ; only hosts that take part in a move are scored again."""
        mips, ram = {}, 0
        for vm, target in plan:
            source = vm.host.id
            mips[source] = mips.get(source, self.final[source]) - vm.mips
            mips[target.id] = mips.get(target.id, self.final[target.id]) + vm.mips
            ram += vm.request.ram_mib
        case = self.case
        return (self.stay + sum(case.host_score(case.hosts[at], value) - self.parts[at] for at, value in mips.items())
                + 1000 * case.price * ram // 1024)

    def score(self, plan):
        """Power and objective are both the plan's score, rounded to the nearest double."""
        value = float(self.exact_score(plan))
        return value, 0.0, 0.0, value

    def search(self, ranges=True):
        """The plan of this round's search. With ranges, search_replay.Inconclusive if another platform may differ."""
        case = self.case
        random = search_replay.SearchRandom(seed(*case.identity, 'optimizer', f'{self.algorithm}:{self.number}'))
        best = search_replay.run(self.algorithm, case.optimizer['population'], case.optimizer['iterations'], len(self.vms),
                                 random, self, lambda *evaluation: None, ranges=ranges)
        return best.plan if self.exact_score(best.plan) < self.stay else []


class Simulation:
    """One case. `on_round` and `on_move` receive each row of rounds.csv and moves.csv as soon as it is known.

    `choose` gives the plan of a SearchRound in which a search runs.
    """

    def __init__(self, resolved, requests, replanner, on_round=lambda row: None, on_move=lambda row: None, replication=0,
                 choose=lambda search_round: search_round.search(ranges=False)):
        self.horizon, self.max_wait = resolved['horizon_ms'], resolved['max_wait_ms']
        self.switch_off = resolved['unused_hosts'] == 'off'
        self.rule = resolved['arrival_rule']
        self.replanner, self.replans = replanner, replanner != 'None'
        self.identity = resolved['master_seed'], PHASE, resolved['name'], replication
        self.optimizer, self.choose = resolved.get('optimizer'), choose
        if self.replans:
            self.every, self.max_moves = resolved['replan_every_ms'], resolved['max_moves_per_round']
            self.price, self.slowdown = resolved['move_price_j_per_gib'], resolved['migration_slowdown_percent']
        self.on_round, self.on_move = on_round, on_move
        self.hosts = [Host(host_id, kind, OFF if self.switch_off else ON)
                      for host_id, kind in enumerate(host_types(resolved))]
        # x / total MIPS becomes the whole number x * scale[total], comparable between hosts.
        common = math.lcm(*(host.total for host in self.hosts))
        self.common, self.scale = common, {host.total: common // host.total for host in self.hosts}
        # Drain's targets: the lowest added watts per MIPS first, then the lower ID.
        self.cheapest = sorted(self.hosts, key=lambda host: (
            (host.type.max_w - host.type.idle_w) * self.scale[host.total], host.id))
        self.position = {host.id: position for position, host in enumerate(self.cheapest)}
        self.vms = [Vm(vm_id, request) for vm_id, request in enumerate(requests)]
        self.now = 0
        self.arrived = 0                # VMs with a lower ID have arrived
        self.oldest = 0                 # no VM with a lower ID is waiting
        self.new = []                   # arrivals of this instant
        self.waiting = FitIndex([ABSENT] * len(self.vms))
        self.freed = set()              # hosts that lost a reservation at this instant
        self.finishes, self.move_ends, self.boot_ends = [], [], []
        self.planned = []               # moves of the last plan that have not started, in plan order
        self.active = {}                # active moves by VM ID
        self.round = self.evaluations = self.ram_moved = 0
        self.results = dict.fromkeys(MOVE_RESULTS, 0)

    def run(self):
        while True:
            self.now = self.next_instant()
            self.freed.clear()
            self.finish()
            self.end_moves()
            if self.now == self.horizon:
                break
            self.end_boots()
            self.arrive()
            self.place()
            self.give_up()
            if self.replans and self.now == (self.round + 1) * self.every:
                self.replan()
            self.start_moves()
            if self.switch_off:
                self.turn_off()
        for move in sorted(self.active.values(), key=lambda move: (move.round, move.order)):
            self.decide(move, 'CUT')
        for move in self.planned:
            self.decide(move, 'DROPPED')
        for host in self.hosts:
            host.settle(self.horizon)
        for vm in self.vms:
            self.work(vm)
        return self

    def next_instant(self):
        """The earliest time at which something is due; entries that no longer apply are dropped."""
        while self.finishes and self.vms[self.finishes[0][1]].finish_at != self.finishes[0][0]:
            heappop(self.finishes)
        while self.move_ends and self.move_ends[0][2].vm.move is not self.move_ends[0][2]:
            heappop(self.move_ends)
        due = [self.horizon]
        due.extend(queue[0][0] for queue in (self.finishes, self.move_ends, self.boot_ends) if queue)
        if self.arrived < len(self.vms):
            due.append(self.vms[self.arrived].request.arrival_ms)
        while self.oldest < self.arrived and self.vms[self.oldest].state != WAITING:
            self.oldest += 1
        if self.oldest < self.arrived:
            due.append(self.vms[self.oldest].request.arrival_ms + self.max_wait)
        if self.replans:
            due.append((self.round + 1) * self.every)
        return min(due)

    # State changes

    def reserve(self, vm, host):
        free = host.free
        host.free = (free[0], *(have - need for have, need in zip(free[1:], vm.demand[1:])))

    def release(self, vm, host):
        free = host.free
        host.free = (free[0], *(have + need for have, need in zip(free[1:], vm.demand[1:])))
        self.freed.add(host)

    def busier(self, host, change):
        host.settle(self.now)
        host.rate += change

    def work(self, vm):
        """Take off the work done since the last change."""
        vm.remaining = max(0, vm.remaining - vm.rate * (self.now - vm.since))
        vm.since = self.now

    def set_rate(self, vm, rate):
        self.work(vm)
        vm.rate = rate
        vm.finish_at = self.now - -vm.remaining // rate
        heappush(self.finishes, (vm.finish_at, vm.id))

    def start(self, vm):
        vm.state, vm.start, vm.since = RUNNING, self.now, self.now
        self.busier(vm.host, 100 * vm.mips)
        self.set_rate(vm, 100)

    def unlink(self, move):
        """End an active move's use of both hosts' links and of the target's CPU."""
        self.busier(move.target, -self.slowdown * move.vm.mips)
        move.source.move = move.target.move = move.vm.move = None
        del self.active[move.vm.id]

    def decide(self, move, result):
        self.results[result] += 1
        if result == 'DONE':
            self.ram_moved += move.vm.request.ram_mib
        self.on_move((move.round, move.order, move.vm.id, move.source.id, move.target.id, move.planned,
                      move.start, self.now, result))

    # Steps, in order

    def finish(self):
        while self.finishes and self.finishes[0][0] == self.now:
            vm = self.vms[heappop(self.finishes)[1]]
            if vm.finish_at != self.now:
                continue
            self.work(vm)
            vm.state, vm.end, vm.rate, vm.finish_at = FINISHED, self.now, 0, None
            self.busier(vm.host, -100 * vm.mips)
            vm.host.vms.remove(vm.id)
            self.release(vm, vm.host)
            move = vm.move
            if move is not None and move.start is not None:
                self.release(vm, move.target)
                self.unlink(move)
                self.decide(move, 'ABORTED')
            elif move is not None:
                self.planned.remove(move)
                vm.move = None
                self.decide(move, 'DROPPED')

    def end_moves(self):
        while self.move_ends and self.move_ends[0][0] == self.now:
            move = heappop(self.move_ends)[2]
            vm = move.vm
            if vm.move is not move:
                continue
            self.unlink(move)
            self.busier(move.source, -100 * vm.mips)
            self.busier(move.target, 100 * vm.mips)
            move.source.vms.remove(vm.id)
            move.target.vms.add(vm.id)
            self.release(vm, move.source)
            vm.host = move.target
            vm.moves_done += 1
            self.set_rate(vm, 100)
            self.decide(move, 'DONE')

    def end_boots(self):
        while self.boot_ends and self.boot_ends[0][0] == self.now:
            self.turn_on(self.hosts[heappop(self.boot_ends)[1]])

    def turn_on(self, host):
        host.settle(self.now)
        host.state = ON
        for vm_id in sorted(host.vms):
            self.start(self.vms[vm_id])

    def arrive(self):
        self.new = []
        while self.arrived < len(self.vms) and self.vms[self.arrived].request.arrival_ms == self.now:
            self.new.append(self.vms[self.arrived])
            self.arrived += 1

    def place(self):
        """Older VMs first. They fitted nowhere last time, so only hosts freed since then can take them."""
        freed = sorted(self.freed, key=lambda host: host.id)
        vm_id = -1
        while freed:
            most = tuple(map(max, *(host.free for host in freed))) if len(freed) > 1 else freed[0].free
            vm_id = self.waiting.first(most, vm_id + 1)
            if vm_id is None:
                break
            if self.try_place(self.vms[vm_id], freed):
                self.waiting.set(vm_id, ABSENT)
        for vm in self.new:
            if not self.try_place(vm, self.hosts):
                self.waiting.set(vm.id, vm.demand)

    def try_place(self, vm, hosts):
        """Place the VM on the arrival rule's choice of these hosts, which are in ID order."""
        candidates = (host for host in hosts if fits(vm.demand, host.free))
        if self.rule == 'FirstFit':
            host = next(candidates, None)
        elif self.rule == 'BestFit':
            host = min(candidates, key=lambda host: (host.free[2] - vm.mips) * self.scale[host.total], default=None)
        else:
            host = min(candidates, key=lambda host: (host.type.max_w - host.type.idle_w) * vm.mips * self.scale[host.total]
                       + (host.type.idle_w * self.common if host.state == OFF else 0), default=None)
        if host is None:
            return False
        self.reserve(vm, host)
        host.vms.add(vm.id)
        vm.state, vm.host, vm.first_host, vm.placed = STARTING, host, host, self.now
        if host.state == ON:
            self.start(vm)
        elif host.state == OFF:
            host.settle(self.now)
            host.state = BOOTING
            host.boots += 1
            if host.type.boot_ms:
                heappush(self.boot_ends, (self.now + host.type.boot_ms, host.id))
            else:
                self.turn_on(host)
        return True

    def give_up(self):
        while self.oldest < self.arrived:
            vm = self.vms[self.oldest]
            if vm.state == WAITING:
                if vm.request.arrival_ms + self.max_wait > self.now:
                    break
                vm.state, vm.end = REJECTED, self.now
                self.waiting.set(vm.id, ABSENT)
            self.oldest += 1

    def replan(self):
        for move in self.planned:
            move.vm.move = None
            self.decide(move, 'DROPPED')
        self.round += 1
        stay, score, evaluations, chosen = self.drain() if self.replanner == 'Drain' else self.search()
        self.planned = [Move(self.round, order, vm, target, self.now) for order, (vm, target) in enumerate(chosen, 1)]
        for move in self.planned:
            move.vm.move = move
        self.evaluations += evaluations
        self.on_round((self.round, self.now, evaluations, stay, score, len(chosen)))

    def start_moves(self):
        kept = []
        for move in self.planned:
            source, target, vm = move.source, move.target, move.vm
            if source.move is not None or target.move is not None:
                kept.append(move)
            elif target.state == ON and fits(vm.demand, target.free):
                link = min(source.type.migration_mib_per_s, target.type.migration_mib_per_s)
                move.start, move.end = self.now, self.now - -1000 * vm.request.ram_mib // link
                source.move = target.move = self.active[vm.id] = move
                self.reserve(vm, target)
                self.busier(target, self.slowdown * vm.mips)
                self.set_rate(vm, 100 - self.slowdown)
                heappush(self.move_ends, (move.end, vm.id, move))
            else:
                vm.move = None
                self.decide(move, 'REJECTED')
        self.planned = kept

    def turn_off(self):
        # Only a host that lost a reservation at this instant can have become empty.
        for host in self.freed:
            if host.state == ON and host.reserved == 0:
                host.settle(self.now)
                host.state = OFF

    # Re-planning

    def host_score(self, host, mips):
        """One host's part of the score in mJ when these MIPS stay reserved."""
        if mips == 0 and self.switch_off:
            return 0
        kind = host.type
        return kind.idle_w * self.every + (kind.max_w - kind.idle_w) * self.every * mips // host.total

    def mips_after_moves(self):
        """MIPS on each host once the active moves are done; a host takes part in at most one."""
        return [host.reserved - (host.move.vm.mips if host.move is not None and host.move.source is host else 0)
                for host in self.hosts]

    def search(self):
        """Like drain, for the searches."""
        search_round = SearchRound(self, self.replanner)
        if not search_round.possible:
            return search_round.stay, search_round.stay, 1, []
        plan = self.choose(search_round)
        return search_round.stay, search_round.exact_score(plan), 1 + search_budget(self.optimizer), plan

    def drain(self):
        """Score of staying, score of the plan, evaluations, and the planned (VM, target) pairs in order."""
        final = self.mips_after_moves()
        power = stay = score = sum(map(self.host_score, self.hosts, final))
        evaluations, moved_ram, plan, received = 1, 0, [], set()
        # Room as negative numbers, so "at most minus the demand" means "enough room".
        room = FitIndex([tuple(-value for value in host.free) if host.state == ON else ABSENT
                         for host in self.cheapest])
        for source in sorted(self.hosts, key=lambda host: (host.reserved * self.scale[host.total], host.id)):
            if (source.state != ON or source.id in received
                    or source.move is not None and source.move.target is source):
                continue
            movers = [vm for vm in map(self.vms.__getitem__, sorted(source.vms)) if vm.move is None]
            if not movers or len(plan) + len(movers) > self.max_moves:
                continue
            place = self.position[source.id]
            undo, step, mips = [(place, room.get(place))], [], {source.id: final[source.id]}
            room.set(place, ABSENT)
            for vm in movers:
                place = room.first(tuple(-value for value in vm.demand))
                if place is None:
                    break
                old, target = room.get(place), self.cheapest[place]
                undo.append((place, old))
                room.set(place, (old[0], *(have + need for have, need in zip(old[1:], vm.demand[1:]))))
                step.append((vm, target))
                mips[source.id] -= vm.mips
                mips[target.id] = mips.get(target.id, final[target.id]) + vm.mips
            else:
                evaluations += 1
                new_power = power + sum(self.host_score(self.hosts[host_id], value)
                                        - self.host_score(self.hosts[host_id], final[host_id])
                                        for host_id, value in mips.items())
                new_ram = moved_ram + sum(vm.request.ram_mib for vm in movers)
                new_score = new_power + 1000 * self.price * new_ram // 1024
                if new_score < score:
                    power, moved_ram, score = new_power, new_ram, new_score
                    for host_id, value in mips.items():
                        final[host_id] = value
                    plan.extend(step)
                    received.update(target.id for _, target in step)
                    continue
            for place, old in reversed(undo):
                room.set(place, old)
        return stay, score, evaluations, plan

    # Results

    def vm_rows(self):
        """Rows of vms.csv without replication and re-planner."""
        for vm in self.vms:
            status = vm.state if vm.state in (FINISHED, REJECTED) else 'UNFINISHED'
            yield (vm.id, status, None if vm.first_host is None else vm.first_host.id,
                   None if vm.host is None else vm.host.id, vm.placed, vm.start, vm.end, vm.moves_done, vm.remaining,
                   self.sla(vm))

    def sla(self, vm):
        if vm.state == REJECTED:
            return 'VIOLATION'
        end = vm.end if vm.state == FINISHED else self.horizon
        if 100 * (end - vm.request.arrival_ms) > 110 * vm.request.run_ms:
            return 'VIOLATION'
        return 'OK' if vm.state == FINISHED else 'UNDECIDED'

    def host_rows(self):
        """Rows of hosts.csv without replication and re-planner."""
        for host in self.hosts:
            yield (host.id, host.on_ms, host.booting_ms, host.busy, host.boots, *host.energy())

    def case_row(self, trace_sha256):
        """The row of cases.csv without replication and re-planner."""
        states = [vm.state for vm in self.vms]
        slas = [self.sla(vm) for vm in self.vms]
        finished, rejected = states.count(FINISHED), states.count(REJECTED)
        energies = [sum(parts) for parts in zip(*(host.energy() for host in self.hosts))]
        return (trace_sha256, self.round, self.evaluations, sum(self.results.values()), *self.results.values(),
                self.ram_moved, sum(host.boots for host in self.hosts), finished, rejected,
                len(self.vms) - finished - rejected, slas.count('VIOLATION'), slas.count('UNDECIDED'),
                *energies, sum(energies),
                sum(vm.mips * (100 * vm.request.run_ms - vm.remaining) for vm in self.vms) // 100,
                sum(vm.mips * vm.request.run_ms for vm in self.vms))


def csv_line(replication, replanner, row):
    return ','.join(['' if value is None else str(value) for value in (replication, replanner, *row)]) + '\n'


def write_results(resolved, directory, supplied=None):
    """Write the traces and every raw file; `supplied` holds the bytes of the configuration's own trace file."""
    directory = Path(directory)
    for folder in ('traces', 'raw'):
        (directory / folder).mkdir(parents=True, exist_ok=True)
    files = {path: (directory / path).open('w', encoding='utf-8', newline='') for path in HEADERS}
    try:
        for path, header in HEADERS.items():
            files[path].write(header + '\n')
        for replication in range(resolved['replications']):
            trace = generate_trace(resolved, replication) if 'generate' in resolved else supplied
            requests = parse_trace(trace, resolved)
            (directory / f'traces/replication-{replication}.csv').write_bytes(trace)
            for replanner in resolved['replanners']:
                def write(path, row):
                    files[path].write(csv_line(replication, replanner, row))
                case = Simulation(resolved, requests, replanner, lambda row: write('raw/rounds.csv', row),
                                  lambda row: write('raw/moves.csv', row), replication).run()
                for row in case.vm_rows():
                    write('raw/vms.csv', row)
                for row in case.host_rows():
                    write('raw/hosts.csv', row)
                write('raw/cases.csv', case.case_row(hashlib.sha256(trace).hexdigest()))
    finally:
        for file in files.values():
            file.close()


def main():
    parser = argparse.ArgumentParser(description='Compute the traces and raw result files of a dynamic configuration.')
    parser.add_argument('config', type=Path)
    parser.add_argument('output', type=Path, help='a new directory')
    args = parser.parse_args()
    try:
        resolved = read_config(args.config)
        supplied = (args.config.parent / resolved['trace']['file']).read_bytes() if 'trace' in resolved else None
        args.output.mkdir()
        write_results(resolved, args.output, supplied)
    except (ConfigError, OSError, search_replay.Inconclusive) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
