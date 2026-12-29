#!/usr/bin/env python3
"""Independent check of a finished dynamic run (stdlib only).

Usage: python3 scripts/dynamic_validator.py [--replay] RUN_DIRECTORY

Nothing recorded is trusted. The configuration is resolved again, generated traces are drawn again,
and every case is simulated again by dynamic_model, whose rows must equal the recorded files byte for
byte. `Intervals` then rebuilds reservations, capacity, boots, energy, work and SLA counts from the
recorded VM and move times alone, without an event loop, and must reach the same numbers.
Raw files are read one row at a time; memory grows with hosts and VMs, not with rounds or moves.

The rounds of HO, GA, RandomSearch and RuleStartHO are searched again from their seed. A round is only
checked when last-bit differences between Java platforms leave its search open, or when repeating it would
take too long (--replay repeats those too). Then its recorded plan must consist of allowed moves and beat
moving nothing, and that of RuleStartHO must not be worse than Drain's for the same round. The simulation
goes on with the recorded plan, so every row is still compared exactly. The output says how many rounds
were repeated and how many only checked.

A trace the user supplied is checked against its recorded copy only; the original file is not in the
run. Recorded provenance identifies the engine; it does not prove which engine wrote the files.
"""
import argparse
from collections import Counter, deque, namedtuple
import hashlib
from heapq import heapify, heappop, heappush
import json
from pathlib import Path
import re
import sys

import dynamic_model as model
from scenario_runner import load_config
from search_replay import Inconclusive
from statistics_validator import require, utc_instant
from stress_validator import digest

SCHEMA_VERSION = 1
PROTOCOL = 'dynamic_v1'
VALID_PREFIX = f'VALID dynamic dynamic_schema_version={SCHEMA_VERSION}; '
DECISIONS = 'timing/decisions.csv'
HEADERS = {**model.HEADERS, DECISIONS: 'replication,replanner,round,wall_ns'}
UUID = '[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}'
MANIFEST_KEYS = {'experiment_kind', 'dynamic_schema_version', 'protocol', 'run_id', 'config_name', 'config_sha256',
                 'master_seed', 'resolved_config', 'state', 'error', 'started_at', 'finished_at', 'expected_cases',
                 'completed_cases', 'model_limits', 'evidence_limit', 'source_version', 'artifact_sha256', 'git_revision',
                 'git_dirty', 'java_version', 'cloudsim_version', 'os', 'arch', 'max_heap_bytes', 'execution_workers',
                 'files'}
PROGRESS_KEYS = ('experiment_kind', 'dynamic_schema_version', 'run_id', 'state', 'error', 'expected_cases',
                 'completed_cases')
VmRow = namedtuple('VmRow', HEADERS['raw/vms.csv'].split(',')[2:])
MoveRow = namedtuple('MoveRow', HEADERS['raw/moves.csv'].split(',')[2:])
# Search steps repeated without --replay. A step took 0.4 to 2.1 microseconds here, so this is at most about 40 seconds.
STEP_LIMIT = 20_000_000
TOO_LARGE = 'above the step limit, --replay repeats them'
RELEASE, PLACE, MOVE_START = range(3)       # order of reservation changes on one host at one instant


def same(left, right):
    """Equal as JSON; unlike ==, this keeps true apart from 1."""
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


class Rows:
    """One CSV file read line by line; its header is checked on opening."""

    def __init__(self, directory, path):
        self.path, self.number = path, 1
        self.file = (directory / path).open('rb')
        self.columns = HEADERS[path].split(',')
        if self.file.readline() != (HEADERS[path] + '\n').encode():
            self.file.close()
            raise ValueError(f'{path}: wrong header')

    def __enter__(self):
        return self

    def __exit__(self, *error):
        self.file.close()

    def line(self):
        self.number += 1
        line = self.file.readline()
        require(line, f'{self.path}: row {self.number} is missing')
        return line

    def expect(self, replication, replanner, row):
        """The next line must be exactly this row; a difference names the first wrong column."""
        expected, line = model.csv_line(replication, replanner, row).encode(), self.line()
        if line == expected:
            return
        cells, wanted = line.decode('utf-8', 'replace').split(','), expected.decode().split(',')
        column = next((name for name, cell, value in zip(self.columns, cells, wanted) if cell != value), 'number of values')
        raise ValueError(f'{self.path}: row {self.number} differs from the repeated run in {column}: '
                         f'expected {expected.decode().strip()}, found {line.decode("utf-8", "replace").strip()[:500]}')

    def cells(self):
        """The next row's values after replication and re-planner."""
        line = self.line().decode()
        require(line.endswith('\n') and line.count(',') == len(self.columns) - 1, f'{self.path}: malformed row {self.number}')
        return line[:-1].split(',')[2:]

    def ahead(self, prefix):
        """The following lines while they start with prefix, without moving on. Nothing is kept in memory."""
        position = self.file.tell()
        try:
            while (line := self.file.readline()).startswith(prefix):
                yield line
        finally:
            self.file.seek(position)

    def finished(self):
        require(not self.file.readline(), f'{self.path}: extra row {self.number + 1}')


def number(text):
    """A recorded whole number, or None for an empty value."""
    if text == '':
        return None
    require(re.fullmatch('0|[1-9][0-9]*', text), f'Not a whole number: {text[:40]}')
    return int(text)


class HostUse:
    """What the recorded times say about one host, followed forward in time."""

    def __init__(self, host_id, kind):
        self.id, self.type = host_id, kind
        self.capacity = (kind.pes, kind.pes * kind.mips_per_pe, kind.ram_mib, kind.bw_mbps, kind.storage_mib)
        self.used = [0] * 5
        self.arrivals = deque()         # (placed time, VM) still to come
        self.leaving = []               # heap of (finish time, VM); a VM that moved away is skipped
        self.vms = set()
        self.reservations = 0
        self.opened = self.emptied = None       # the current stretch of time with something reserved
        self.last_move_end = 0
        self.busy = self.on_ms = self.booting_ms = self.boots = 0


class Intervals:
    """One case's totals from its recorded VM and move rows: sums over intervals instead of an event loop.

    A host takes part in one move at a time, so once a move of it is read, everything that happened on
    that host up to the move's end is known. Each host therefore advances on its own and moves need not be kept.
    """

    def __init__(self, resolved, requests, rows):
        self.resolved, self.requests, self.rows = resolved, requests, rows
        self.horizon, self.off = resolved['horizon_ms'], resolved['unused_hosts'] == 'off'
        self.slowdown = resolved.get('migration_slowdown_percent', 0)
        self.hosts = [HostUse(host_id, kind) for host_id, kind in enumerate(model.host_types(resolved))]
        self.where = [row.first_host for row in rows]
        self.since = [row.start_ms for row in rows]     # running on `where` since then
        self.moving = [0] * len(rows)                   # ms spent moving
        self.last_rate = [100] * len(rows)              # percent speed just before finishing
        self.moves = [0] * len(rows)
        self.results = dict.fromkeys(model.MOVE_RESULTS, 0)
        self.ram_moved = self.last_result_ms = 0
        for vm_id, row in enumerate(rows):
            require(row.vm_id == vm_id, f'VM {vm_id}: wrong ID')
            self.check_status(vm_id, row)
            if row.placed_ms is not None:
                require(row.first_host < len(self.hosts), f'VM {vm_id}: unknown host')
                self.hosts[row.first_host].arrivals.append((row.placed_ms, vm_id))
        for host in self.hosts:
            host.arrivals = deque(sorted(host.arrivals))

    def check_status(self, vm_id, row):
        arrival, limit = self.requests[vm_id].arrival_ms, self.resolved['max_wait_ms']
        placed = row.placed_ms is not None
        require(placed == (row.first_host is not None) == (row.last_host is not None)
                and (placed or row.start_ms is None), f'VM {vm_id}: incomplete placement')
        require(not placed or arrival <= row.placed_ms <= min(arrival + limit, self.horizon - 1),
                f'VM {vm_id}: placed outside its waiting time')
        if row.status == 'FINISHED':
            require(row.start_ms is not None and row.end_ms is not None and row.start_ms < row.end_ms <= self.horizon,
                    f'VM {vm_id}: finished without running')
        elif row.status == 'REJECTED':
            require(not placed and row.end_ms == arrival + limit < self.horizon, f'VM {vm_id}: wrong rejection time')
        else:
            require(row.status == 'UNFINISHED' and row.end_ms is None, f'VM {vm_id}: wrong status or end')
            require(placed or arrival + limit >= self.horizon, f'VM {vm_id}: waited too long')

    def demand(self, vm_id):
        request = self.requests[vm_id]
        return (request.pes, request.pes * request.mips_per_pe, request.ram_mib, request.bw_mbps, request.storage_mib)

    def mips(self, vm_id):
        return self.requests[vm_id].pes * self.requests[vm_id].mips_per_pe

    # Reservations of one host, in time order

    def advance(self, host, time, kind):
        """Handle every finish and placement on this host before (time, kind)."""
        while True:
            while host.leaving and host.leaving[0][1] not in host.vms:
                heappop(host.leaving)
            finish = (host.leaving[0][0], RELEASE) if host.leaving else None
            placed = (host.arrivals[0][0], PLACE) if host.arrivals else None
            due = min((entry for entry in (finish, placed) if entry is not None), default=None)
            if due is None or due >= (time, kind):
                return
            if due == finish:
                vm_id = heappop(host.leaving)[1]
                host.vms.remove(vm_id)
                self.free(host, vm_id, due[0])
            else:
                vm_id = host.arrivals.popleft()[1]
                self.take(host, vm_id, due[0])
                self.stay(host, vm_id)
                self.check_start(host, vm_id, due[0])

    def take(self, host, vm_id, time):
        for index, need in enumerate(self.demand(vm_id)):
            host.used[index] += need
            require(host.used[index] <= host.capacity[index], f'Host {host.id}: over capacity at {time} ms with VM {vm_id}')
        require(self.requests[vm_id].mips_per_pe <= host.type.mips_per_pe, f'Host {host.id}: too slow for VM {vm_id}')
        if not host.reservations and host.emptied != time:
            self.close(host)
            host.opened = time
        host.reservations += 1

    def free(self, host, vm_id, time):
        for index, need in enumerate(self.demand(vm_id)):
            host.used[index] -= need
        host.reservations -= 1
        if not host.reservations:
            host.emptied = time

    def close(self, host):
        """Add up the stretch that ended when the host became empty: a boot, then time on."""
        if self.off and host.opened is not None:
            end = host.emptied if not host.reservations else self.horizon
            booting = min(host.type.boot_ms, end - host.opened)
            host.boots += 1
            host.booting_ms += booting
            host.on_ms += end - host.opened - booting

    def stay(self, host, vm_id):
        """The VM lives on this host from now on, until it finishes unless a later move takes it away."""
        host.vms.add(vm_id)
        if self.rows[vm_id].end_ms is not None:
            heappush(host.leaving, (self.rows[vm_id].end_ms, vm_id))
        if len(host.leaving) > 2 * len(host.vms) + 64:
            host.leaving = [(self.rows[other].end_ms, other) for other in host.vms if self.rows[other].end_ms is not None]
            heapify(host.leaving)

    def check_start(self, host, vm_id, placed):
        ready = max(placed, host.opened + host.type.boot_ms) if self.off else placed
        require(self.rows[vm_id].start_ms == (ready if ready < self.horizon else None), f'VM {vm_id}: wrong start')

    # Moves, in the order their results were decided

    def move(self, move):
        vm_id, name = move.vm_id, f'Move {move.round}/{move.plan_order}'
        require(move.result in self.results, f'{name}: unknown result')
        require(max(vm_id + 1 - len(self.rows), move.source + 1 - len(self.hosts), move.target + 1 - len(self.hosts)) <= 0
                and move.source != move.target and move.source == self.where[vm_id], f'{name}: wrong VM, source or target')
        require(move.planned_ms == move.round * self.resolved['replan_every_ms'] and self.last_result_ms <= move.end_ms
                and move.planned_ms <= move.end_ms <= self.horizon, f'{name}: wrong plan or end time')
        self.last_result_ms = move.end_ms
        self.results[move.result] += 1
        started = move.result in ('DONE', 'ABORTED', 'CUT')
        require(started == (move.start_ms is not None), f'{name}: wrong start time')
        if not started:
            return
        source, target = self.hosts[move.source], self.hosts[move.target]
        require(move.start_ms >= max(move.planned_ms, source.last_move_end, target.last_move_end, self.since[vm_id]),
                f'{name}: overlaps another move or starts too early')
        ram = self.requests[vm_id].ram_mib
        link = min(source.type.migration_mib_per_s, target.type.migration_mib_per_s)
        full = (1000 * ram + link - 1) // link
        spent, end = move.end_ms - move.start_ms, move.end_ms
        require(spent == full if move.result == 'DONE' else spent <= full and (
            end == self.rows[vm_id].end_ms if move.result == 'ABORTED' else spent < full and end == self.horizon),
                f'{name}: wrong duration')
        self.advance(target, move.start_ms, MOVE_START)
        require(target.reservations or not self.off or target.emptied == move.start_ms, f'{name}: target is off')
        require(not self.off or target.opened + target.type.boot_ms <= move.start_ms, f'{name}: target is booting')
        self.take(target, vm_id, move.start_ms)
        self.advance(target, end, RELEASE)
        self.advance(source, end, RELEASE)
        self.moving[vm_id] += spent
        target.busy += self.slowdown * self.mips(vm_id) * spent
        source.last_move_end = target.last_move_end = end
        if move.result == 'DONE':
            require(vm_id in source.vms, f'{name}: the VM is not on its source')
            source.vms.remove(vm_id)
            self.free(source, vm_id, end)
            self.stay(target, vm_id)
            source.busy += 100 * self.mips(vm_id) * (end - self.since[vm_id])
            self.where[vm_id], self.since[vm_id] = move.target, end
            self.moves[vm_id] += 1
            self.ram_moved += ram
        elif move.result == 'ABORTED':
            self.free(target, vm_id, end)
            self.last_rate[vm_id] = 100 - self.slowdown

    # Totals

    def finish(self):
        """Rows of hosts.csv, and the columns of cases.csv that the recorded times decide."""
        counts = dict.fromkeys(('FINISHED', 'REJECTED', 'UNFINISHED', 'OK', 'VIOLATION', 'UNDECIDED'), 0)
        done = total = 0
        for vm_id, row in enumerate(self.rows):
            request, mips = self.requests[vm_id], self.mips(vm_id)
            work = 0
            if row.start_ms is not None:
                end = self.horizon if row.end_ms is None else row.end_ms
                self.hosts[self.where[vm_id]].busy += 100 * mips * (end - self.since[vm_id])
                work = 100 * (end - row.start_ms) - self.slowdown * self.moving[vm_id]
            left = 100 * request.run_ms - work
            if row.status == 'FINISHED':
                # Rounding up to a whole millisecond may leave a surplus, but less than one millisecond of work.
                require(-self.last_rate[vm_id] < left <= 0, f'VM {vm_id}: did not do its work')
                left = 0
            else:
                require(left > 0, f'VM {vm_id}: had no work left')
            require(row.remaining_percent_ms == left, f'VM {vm_id}: wrong remaining work')
            require((row.last_host, row.moves_done) == (self.where[vm_id], self.moves[vm_id]), f'VM {vm_id}: wrong last host or moves')
            waited = (self.horizon if row.status == 'UNFINISHED' else row.end_ms) - request.arrival_ms
            late = row.status == 'REJECTED' or 10 * waited > 11 * request.run_ms
            sla = 'VIOLATION' if late else 'OK' if row.status == 'FINISHED' else 'UNDECIDED'
            require(row.sla == sla, f'VM {vm_id}: wrong sla')
            counts[row.status] += 1
            counts[sla] += 1
            done += mips * (100 * request.run_ms - left)
            total += mips * request.run_ms
        host_rows = []
        for host in self.hosts:
            self.advance(host, self.horizon, PLACE)
            self.close(host)
            if not self.off:
                host.on_ms = self.horizon
            kind = host.type
            host_rows.append((host.id, host.on_ms, host.booting_ms, host.busy, host.boots, kind.idle_w * host.on_ms,
                              (kind.max_w - kind.idle_w) * host.busy // (100 * host.capacity[1]), kind.boot_w * host.booting_ms))
        idle, cpu, boot = (sum(row[column] for row in host_rows) for column in (5, 6, 7))
        case = {'moves_planned': sum(self.results.values()), 'ram_moved_mib': self.ram_moved,
                'boots': sum(row[4] for row in host_rows), 'finished': counts['FINISHED'], 'rejected': counts['REJECTED'],
                'unfinished': counts['UNFINISHED'], 'violations': counts['VIOLATION'], 'undecided': counts['UNDECIDED'],
                'energy_idle_mj': idle, 'energy_cpu_mj': cpu, 'energy_boot_mj': boot, 'energy_mj': idle + cpu + boot,
                'work_done_mips_ms': done // 100, 'work_total_mips_ms': total,
                **{'moves_' + result.lower(): count for result, count in self.results.items()}}
        return host_rows, case


class Searches:
    """Which search rounds of a run are repeated, and the check of the recorded plans of all others."""

    def __init__(self, resolved, files, replay):
        self.files, self.replay = files, replay
        self.repeated, self.checked = 0, Counter()
        self.repeated_cases = self.open_cases = 0
        self.population, self.iterations = (resolved.get('optimizer', {}).get(key, 0) for key in ('population', 'iterations'))
        self.budget = model.search_budget(resolved['optimizer']) if 'optimizer' in resolved else 0
        rounds = resolved['replications'] * model.round_limit(resolved) * sum(
            name in model.SEARCHES for name in resolved['replanners']) if self.budget else 0
        # Half of the limit is there from the start; the rest comes in equal parts per round, so that a long run
        # is repeated here and there up to its end instead of only at its beginning.
        self.credit = STEP_LIMIT / 2
        self.income = self.credit / max(1, rounds)

    def affordable(self, search_round):
        self.credit += self.income
        genes = len(search_round.vms)
        steps = self.budget * (genes + 8)       # 8 stands for the fixed cost of one evaluation
        # In HO half of the members average up to all members in every iteration. RuleStartHO also compares every
        # candidate with all members.
        if search_round.algorithm in ('HO', 'RuleStartHO'):
            steps += self.iterations * self.population ** 2 * genes // (40 if search_round.algorithm == 'HO' else 20)
        if self.replay:
            return True
        if steps > self.credit:
            return False
        self.credit -= steps
        return True

    def plan(self, replication, replanner, search_round):
        if self.affordable(search_round):
            try:
                plan = search_round.search()
                self.repeated += 1
                return plan
            except Inconclusive as doubt:
                reason = str(doubt)
        else:
            reason = TOO_LARGE
        self.checked[reason] += 1
        return self.recorded_plan(f'{replication},{replanner},', search_round)

    def recorded_plan(self, case, search_round):
        """The plan in the files, if every move is allowed. Its rows are compared later, like all others."""
        name, moves_file = f'{case}{search_round.number}', f'raw/moves.csv: round {case}{search_round.number}'
        row = next(self.files['raw/rounds.csv'].ahead(f'{name},'.encode()), b'').decode().rstrip('\n').split(',')
        require(len(row) == 8, f'raw/rounds.csv: round {name} has no valid row')
        planned, limit = number(row[7]), min(search_round.case.max_moves, len(search_round.vms))
        require(planned is not None and planned <= limit, f'raw/rounds.csv: round {name} plans more than {limit} moves')
        moves = {}
        if planned:
            # Moves are recorded when their result is known, so those of later rounds may come in between.
            for line in self.files['raw/moves.csv'].ahead(case.encode()):
                if line.startswith(f'{name},'.encode()):
                    cells = line.decode().split(',')
                    require(len(cells) == 11, f'{moves_file} has a malformed move')
                    order, vm_id, _, target = map(number, cells[3:7])
                    require(order not in moves, f'{moves_file} has move {order} twice')
                    moves[order] = vm_id, target
                    if len(moves) == planned:
                        break
        require(moves.keys() == set(range(1, planned + 1)), f'{moves_file} does not have the {planned} moves of raw/rounds.csv')
        movable, on = ({entry.id: entry for entry in entries} for entries in (search_round.vms, search_round.targets))
        plan, room, previous = [], {}, -1
        for order in range(1, planned + 1):
            vm_id, target = moves[order]
            require(vm_id in movable and target in on, f'{moves_file}: move {order} is not of a running VM to a host that is on')
            require(vm_id > previous, f'{moves_file}: move {order} is not in VM ID order')
            require(search_round.allowed(movable[vm_id], on[target], room),
                    f'{moves_file}: move {order} goes to its own host or to one without room')
            search_round.add(movable[vm_id], on[target], plan, room)
            previous = vm_id
        score = search_round.exact_score(plan)
        require(not plan or score < search_round.stay, f'{moves_file}: the plan is not better than no moves')
        # The search compares scores as doubles, so only those are ordered. An empty plan can be worse as well.
        require(search_round.algorithm != 'RuleStartHO' or float(score) <= float(search_round.drained[0]),
                f"{moves_file}: the plan is worse than Drain's")
        return plan

    def case_finished(self, checked_before):
        if self.checked.total() == checked_before:
            self.repeated_cases += 1
        else:
            self.open_cases += 1

    def summary(self):
        cases = self.repeated_cases + self.open_cases
        text = f'REPEATED {self.repeated_cases} of {cases} cases with equal rows'
        if self.open_cases:
            text += f' and {self.open_cases} by following some recorded plans'
        if self.budget:
            text += f'; search rounds: {self.repeated} repeated, {self.checked.total()} only checked'
            if self.checked:
                text += ' (' + '; '.join(f'{count} {reason}' for reason, count in sorted(self.checked.items())) + ')'
        return text


def check_case(resolved, requests, trace_sha256, replication, replanner, files, second_moves, searches):
    """Repeat one case against its recorded rows, then add it up again from those rows."""
    def moved(row):
        files['raw/moves.csv'].expect(replication, replanner, row)

    def planned(row):
        files['raw/rounds.csv'].expect(replication, replanner, row)
        timing = files[DECISIONS]
        line = timing.line().decode()
        require(re.fullmatch(f'{replication},{replanner},{row[0]},(0|[1-9][0-9]*)\n', line)
                and int(line.rsplit(',', 1)[1]) <= model.LONG_MAX, f'{DECISIONS}: wrong row {timing.number}')

    checked = searches.checked.total()
    case = model.Simulation(resolved, requests, replanner, planned, moved, replication,
                            lambda search_round: searches.plan(replication, replanner, search_round)).run()
    rows = []
    for row in case.vm_rows():
        files['raw/vms.csv'].expect(replication, replanner, row)
        rows.append(VmRow(*row))
    host_rows = list(case.host_rows())
    for row in host_rows:
        files['raw/hosts.csv'].expect(replication, replanner, row)
    case_row = case.case_row(trace_sha256)
    files['raw/cases.csv'].expect(replication, replanner, case_row)
    del case
    recount(resolved, requests, rows, (read_move(second_moves) for _ in range(case_row[3])), host_rows, case_row)
    searches.case_finished(checked)


def read_move(rows):
    *numbers, result = rows.cells()
    return MoveRow(*map(number, numbers), result)


def recount(resolved, requests, rows, moves, host_rows, case_row):
    """The second calculation must agree with the recorded host rows and case row."""
    intervals = Intervals(resolved, requests, rows)
    for move in moves:
        intervals.move(move)
    counted_hosts, counted = intervals.finish()
    for recorded, own in zip(host_rows, counted_hosts, strict=True):
        require(recorded == own, f'Host {own[0]}: recorded totals differ from its VM and move times: {recorded} and {own}')
    recorded = dict(zip(HEADERS['raw/cases.csv'].split(',')[2:], case_row, strict=True))
    for field, value in counted.items():
        require(recorded[field] == value, f'Case {field} is {recorded[field]}, but its VM and move times give {value}')


def check_manifest(directory, resolved, requested):
    manifest = load_config(directory / 'run.json')
    require(manifest.get('experiment_kind') == 'dynamic' and same(manifest.get('dynamic_schema_version'), SCHEMA_VERSION)
            and manifest.get('protocol') == PROTOCOL, f'Requires dynamic schema {SCHEMA_VERSION} and protocol {PROTOCOL}')
    require(manifest.get('state') == 'COMPLETE' and manifest.get('error') is None, 'Requires a COMPLETE run without error')
    different = sorted(MANIFEST_KEYS ^ manifest.keys())
    require(not different, 'run.json has missing or unknown fields: ' + ', '.join(different))
    require(isinstance(manifest['run_id'], str) and re.fullmatch('dynamic-' + UUID, manifest['run_id']), 'run.json: invalid run_id')
    cases = resolved['replications'] * len(resolved['replanners'])
    for key, value in [('config_name', resolved['name']), ('config_sha256', hashlib.sha256(requested).hexdigest()),
                       ('master_seed', resolved['master_seed']), ('resolved_config', resolved),
                       ('expected_cases', cases), ('completed_cases', cases)]:
        require(same(manifest[key], value), f'run.json: wrong {key}')
    require(utc_instant(manifest['started_at']) <= utc_instant(manifest['finished_at']), 'run.json: finished before it started')
    for key in ('model_limits', 'evidence_limit', 'source_version', 'java_version', 'os', 'arch'):
        require(isinstance(manifest[key], str) and manifest[key].strip(), f'run.json: missing {key}')
    require(manifest['cloudsim_version'] == '8.5.7' and type(manifest['git_dirty']) is bool, 'run.json: invalid provenance')
    for key in ('max_heap_bytes', 'execution_workers'):
        require(type(manifest[key]) is int and manifest[key] > 0, f'run.json: invalid {key}')
    if manifest['artifact_sha256'] is None:
        require(manifest['source_version'] == 'development (unpackaged)' and manifest['git_revision'] == 'unknown'
                and manifest['git_dirty'], 'run.json: unlabeled unpackaged artifact')
    else:
        for key, length in (('artifact_sha256', 64), ('git_revision', 40)):
            require(isinstance(manifest[key], str) and re.fullmatch(f'[a-f0-9]{{{length}}}', manifest[key]), f'run.json: invalid {key}')
    progress = load_config(directory / 'progress.json')
    require(same(progress, {**{key: manifest[key] for key in PROGRESS_KEYS}, 'current_case': None}),
            'progress.json does not describe this complete run')
    return manifest


def check_files(directory, resolved, recorded):
    """Exactly the expected files exist, and each has its recorded hash."""
    files = {'config/requested.json', 'config/resolved.json', *HEADERS,
             *(f'traces/replication-{replication}.csv' for replication in range(resolved['replications']))}
    folders = {file.split('/')[0] for file in files}
    found = {path.relative_to(directory).as_posix() for path in directory.rglob('*')}
    different = sorted(found ^ (files | folders | {'run.json', 'progress.json'}))
    require(not different, 'Missing or unexpected in the run directory: ' + ', '.join(different[:5]))
    require(isinstance(recorded, dict) and recorded.keys() == files, 'run.json: files must list every result file')
    for file in sorted(files):
        require(recorded[file] == digest(directory / file), f'Hash mismatch: {file}')


def validate(directory, replay=False):
    """Raise ValueError unless the whole run checks out; return a one-line summary. replay ignores the step limit."""
    try:
        return _validate(Path(directory), replay)
    except (OSError, KeyError, TypeError, OverflowError, RecursionError) as error:
        raise ValueError(f'Invalid or missing dynamic evidence: {error!r}') from error


def _validate(directory, replay):
    requested = (directory / 'config/requested.json').read_bytes()
    resolved = model.read_config(directory / 'config/requested.json')
    manifest = check_manifest(directory, resolved, requested)
    require(same(load_config(directory / 'config/resolved.json'), resolved),
            'config/resolved.json differs from the requested configuration')
    check_files(directory, resolved, manifest['files'])
    files = {}
    searches = Searches(resolved, files, replay)
    try:
        for path in HEADERS:
            files[path] = Rows(directory, path)
        with Rows(directory, 'raw/moves.csv') as second_moves:
            for replication in range(resolved['replications']):
                name = f'traces/replication-{replication}.csv'
                trace = (directory / name).read_bytes()
                require('trace' in resolved or trace == model.generate_trace(resolved, replication),
                        f'{name} differs from the trace drawn from the seed')
                requests = model.parse_trace(trace, resolved)
                for replanner in resolved['replanners']:
                    check_case(resolved, requests, hashlib.sha256(trace).hexdigest(), replication, replanner, files,
                               second_moves, searches)
        for rows in files.values():
            rows.finished()
    finally:
        for rows in files.values():
            rows.file.close()
    source = 'supplied trace checked as recorded' if 'trace' in resolved else 'traces drawn again'
    return f'{searches.summary()}; {source}'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('run_directory', type=Path)
    parser.add_argument('--replay', action='store_true', help='repeat every search round, however long that takes')
    args = parser.parse_args()
    try:
        status = validate(args.run_directory, args.replay)
    except ValueError as error:
        print(f'INVALID: {error}', file=sys.stderr)
        return 1
    print(VALID_PREFIX + status)
    return 0


if __name__ == '__main__':
    sys.exit(main())
