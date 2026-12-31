"""A placement made outside Lattora: a CSV file with a row for every VM, as SCENARIOS.md describes it.

Every error is a sentence for the person who exported the file. The engine (PlacementFile.java) reads the same file with its own
code and gives the same sentences. The checker uses this reader on the copy that a run keeps.
"""
from collections import Counter
import csv
from fractions import Fraction
import hashlib
import json
from math import isclose
import os
import re
import stat

from algorithm_table import GIVEN
import cpu_sharing

MAX_BYTES = 32 << 20
SHOWN = 20
SIZES = {'pes': 'pes', 'mips_per_pe': 'mipsPerPe', 'ram_mib': 'ramMiB', 'bw_mbps': 'bwMbps', 'storage_mib': 'storageMiB'}
COLUMNS = ('vm_id', 'vm', 'host_id', 'host', 'host_class', *SIZES)
# How other tools call the names, also with a space. With `vm` and `host`, only upper and lower case is wrong.
OTHER_NAMES = ('name', 'label', 'vm_name', 'host_name', 'hostname', 'vm', 'host')
# What the VMs of a host share, in the order of cpu_sharing.demand. mips_per_pe is a limit for each VM alone.
SHARED = ('CPU cores (pes)', 'MIPS of CPU', 'MiB of memory (ram_mib)', 'Mb/s of network (bw_mbps)', 'MiB of disk (storage_mib)')
CORES, MIPS = 0, 1


def read(path, links=True):
    """At most one byte more than allowed. Only a regular file: a pipe could wait forever and a device never ends."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC | (0 if links else os.O_NOFOLLOW))
    with open(descriptor, 'rb') as file:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError('not a regular file')
        return file.read(MAX_BYTES + 1)


def kept_digest(path):
    """SHA-256 of the copy that a run keeps. OSError if that is no regular file or only a link. A file that is too large has another hash."""
    return hashlib.sha256(read(path, links=False)).hexdigest()


def vm_names(resolved, count):
    """A name for each VM id. An entry with `label` web and `count` 3 gives web-1, web-2 and web-3; without a label it is vm-ID.
    A name that is there twice also gets the id. No label can have a parenthesis, so every name is unique."""
    entries = resolved['vms'] if isinstance(resolved['vms'], list) else [{'count': count}]
    if not all(0 < entry['count'] <= count for entry in entries) or sum(entry['count'] for entry in entries) != count:
        raise ValueError('the configuration has another number of VMs')         # Before a wrong number becomes a list without an end.
    names = []
    for entry in entries:
        label = entry.get('label')
        for number in range(1, entry['count'] + 1):
            names.append(f'vm-{len(names)}' if label is None else label if entry['count'] == 1 else f'{label}-{number}')
    often = Counter(names)
    return [name if often[name] == 1 else f'{name} (id {index})' for index, name in enumerate(names)]


def host_names(resolved):
    """The name of each host by its id, or None: either all hosts have a name, or none."""
    return [name for kind in resolved['hosts'] for name in kind['names']] if 'names' in resolved['hosts'][0] else None


def parse(data, resolved, inputs):
    """The host id of every VM, by VM id. A ValueError says what is wrong with the file, or why it does not fit the hosts."""
    if len(data) > MAX_BYTES:
        raise ValueError('placement must be at most 32 MiB')
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError as error:
        raise ValueError('placement must be UTF-8 text; in Excel, save it as CSV UTF-8') from error
    lines = [line.removesuffix('\r') for line in text.removeprefix('\ufeff').split('\n')]
    vms, hosts = inputs['vms'], inputs['hosts']
    names = vm_names(resolved, len(vms))
    classes = [f'hosts.{index}' for index, kind in enumerate(resolved['hosts']) for _ in range(kind['count'])]
    known = {}
    for vm, name in enumerate(names):
        # Also the name without the id that makes it unique.
        for key in {name.strip(' \t'), name.removesuffix(f' (id {vm})').strip(' \t')}:
            known.setdefault(key, []).append(vm)
    shown = lambda vm: f'VM {vm} ({names[vm]})'
    named = host_names(resolved)
    titles, ids = named or [str(host) for host in range(len(hosts))], {name: host for host, name in enumerate(named or [])}
    header = _header(lines[0], named)
    place, seen = [None] * len(vms), {}
    for row, line in enumerate(lines[1:], 2):
        if not line.strip(' \t,"'):
            continue
        found = line.count(',') + 1
        if found != len(header):
            raise _error(row, f'{found} cell{"" if found == 1 else "s"}, but the header has {len(header)}')
        cells = dict.fromkeys(COLUMNS, '') | dict(zip(header, _cells(line, row)))
        vm = _vm(cells['vm_id'], cells['vm'], names, known, row)
        if vm in seen:
            raise _error(row, f'{shown(vm)} is already in row {seen[vm]}')
        seen[vm] = row
        host = place[vm] = _host(cells['host_id'], cells['host'], titles, ids, row)
        if cells['host_class'] not in ('', classes[host]):
            raise _error(row, f'host_class is {_clip(cells["host_class"])}, but host {titles[host]} is {classes[host]}')
        for column, field in SIZES.items():
            if cells[column]:
                size = _whole(cells[column])
                if size is None:
                    raise _error(row, f'{column} must be a whole number')
                if size != vms[vm][field]:
                    raise _error(row, f'{column} is {size}, but {shown(vm)} has {vms[vm][field]}')
    missing = [vm for vm, host in enumerate(place) if host is None]
    if missing:
        raise ValueError('placement has no host for ' + ('1 VM: ' if len(missing) == 1 else f'{len(missing)} VMs; the first is ') + shown(missing[0]))
    _fits(place, vms, hosts, classes, shown, titles, inputs.get('cpu'), allowed_load(resolved))
    return place


def allowed_load(resolved):
    """How much of its CPU a host may be asked for by this placement, in percent. 100 allows no overload."""
    return round(100 * (resolved.get('placement') or {}).get('cpu_overload', 1))


def overloads(place, inputs):
    """{host id: (needed MIPS, MIPS of the host, exact need)} of the hosts whose VMs need more CPU than there is, in the order of the ids. The needed MIPS
    are rounded up to 8 for each core, as everywhere in a run. The exact need is not, and is in hundredths of a MIPS."""
    needs, cpu = {}, inputs.get('cpu')
    for vm, host in zip(inputs['vms'], place):
        rounded, exact = needs.get(host, (0, 0))
        needs[host] = rounded + cpu_sharing.demand(vm, cpu)[MIPS], exact + vm['pes'] * vm['mipsPerPe'] * (cpu['utilizationPercent'] if cpu else 100)
    rooms = {host: cpu_sharing.capacity(inputs['hosts'][host], None)[MIPS] for host in needs}
    return {host: (needs[host][0], rooms[host], needs[host][1]) for host in sorted(needs) if needs[host][0] > rooms[host]}


TOO_SMALL = 'All hosts together have too little CPU, so no placement without overload can exist'
ROUNDED = f'after the rounding to {cpu_sharing.SPEED_STEP} MIPS for each core'
ROUNDS = f'Lattora rounds what each core needs up to a multiple of {cpu_sharing.SPEED_STEP} MIPS'


def real_percent(exact, has):
    """What VMs really need of a CPU, for a text about the rounding: with two decimals, and rounded up. `exact` is in hundredths of a MIPS."""
    return cpu_sharing.text(-(-100 * exact // has))


def too_small(vms, hosts, cpu):
    """Do all VMs together need more MIPS than all hosts have? None, 'yes', or the percent that they really need if only the rounding makes it too much."""
    has = sum(cpu_sharing.capacity(host, None)[MIPS] for host in hosts)
    if sum(cpu_sharing.demand(vm, cpu)[MIPS] for vm in vms) <= has:
        return None
    exact = sum(vm['pes'] * vm['mipsPerPe'] for vm in vms) * (cpu['utilizationPercent'] if cpu else 100)
    return 'yes' if exact > 100 * has else real_percent(exact, has)


def why_too_small(small):
    """What `too_small` has found, as a sentence. Only a real lack is a reason to say that no placement can exist."""
    return TOO_SMALL if small == 'yes' else (f'The VMs really need {small} % of the CPU of all hosts together, but {ROUNDED} it is too much, so Lattora finds no placement')


def none_after(cpu):
    """What a proof that there is no placement has counted, if that can be more than the VMs really need."""
    return f', {ROUNDED}' if cpu and cpu['utilizationPercent'] < 100 else ''


def called(facts):
    """What a table says about a placement with these `overloaded_hosts_total` and `hosts_at_limit_total`, where others have a number of cases."""
    return 'overloaded' if facts['overloaded_hosts_total'] else 'at its limit'


def cpu_percent(exact, has):
    """What the VMs of a host need of its CPU, in whole percent, from the exact need in hundredths of a MIPS. Rounded up, so that no host looks better than it
    is: above 100 always means overloaded. Everything that shows such a percent uses this."""
    return -(-exact // has)


class Crowd:
    """The hosts that a placement overloads, for people, worst first. `at_limit` are those that only the rounding puts above their CPU.

    `total` is the number of all hosts, and `small` says if all of them together have too little CPU, see `too_small`."""

    def __init__(self, loads, resolved, small=None):
        classes, names = [f'hosts.{index}' for index, kind in enumerate(resolved['hosts']) for _ in range(kind['count'])], host_names(resolved)
        every = [{'id': host, **({'name': names[host]} if names else {}), 'class': classes[host], 'needed_mips': need, 'capacity_mips': has, 'cpu_percent': cpu_percent(exact, has),
                  'vms_get_percent': min(100, 10_000 * has // exact)} for host, (need, has, exact) in sorted(loads.items(), key=lambda entry: (-Fraction(entry[1][2], entry[1][1]), entry[0]))]
        self.hosts, self.at_limit = ([host for host in every if (host['cpu_percent'] > 100) == real] for real in (True, False))
        self.total, self.small, self.real = len(classes), small, {host: real_percent(exact, has) for host, (_, has, exact) in loads.items()}

    def facts(self, limit=None):
        """For answers in JSON. `limit`: so many hosts of each list."""
        return {'overloaded_hosts': self.hosts[:limit], 'overloaded_hosts_total': len(self.hosts), **({'hosts_at_limit': self.at_limit[:limit], 'hosts_at_limit_total': len(self.at_limit)} if self.at_limit else {})}

    def short(self):
        """What Given does, for a sentence that is about something else."""
        return 'overloads hosts' if self.hosts else 'has hosts at their limit, only through the rounding'

    def lines(self, rest):
        """All overloaded hosts, one in a line, if the text does not name all of them. `rest` says where to find those that are too many for a text."""
        if len(self.hosts) <= 3:
            return []
        return ['Overloaded hosts, the worst first: what their VMs need of the CPU, and what they get of that:',
                *(f'  {_title(host)}: {host["cpu_percent"]} %, {host["vms_get_percent"]} %' for host in self.hosts[:SHOWN]), *([f'  and {len(self.hosts) - SHOWN:,} more: {rest}'] if len(self.hosts) > SHOWN else [])]

    def text(self):
        """Which hosts are too full, by how much, and what that means."""
        limits = f'{"is at its" if len(self.at_limit) == 1 else "are at their"} limit only through the rounding'
        needs = _named([f'{_title(host)} {self.real[host["id"]]} %' for host in self.at_limit]) if self.at_limit else ''
        if not self.hosts:
            return (f'Your placement (Given) overloads no host, but {len(self.at_limit):,} of {self.total:,} hosts {limits}: {ROUNDS}. '
                    + (f'The VMs on {_title(self.at_limit[0])} really need {self.real[self.at_limit[0]["id"]]} % of its CPU.' if len(self.at_limit) == 1 else f'This is what their VMs really need of the CPU: {needs}.')
                    + ' So Lattora cannot simulate it.')
        worst, single = self.hosts[0], len(self.hosts) == 1
        which = (f'1 of {self.total:,} hosts: the VMs on {_title(worst)} need {worst["cpu_percent"]} % of its CPU.' if single else
                 f'{len(self.hosts):,} of {self.total:,} hosts. This is what their VMs need of the CPU, the worst first: ' + _named([f'{_title(host)} {host["cpu_percent"]} %' for host in self.hosts]) + '.')
        limit = f' At the limit only through the rounding to {cpu_sharing.SPEED_STEP} MIPS for each core, with what the VMs really need: {needs}.' if self.at_limit else ''
        return (f'Your placement (Given) overloads {which} {"They" if single else "On " + _title(worst) + " they"} get {worst["vms_get_percent"]} % of what they need, and work that runs all the time takes up to '
                f'{cpu_sharing.text(worst["cpu_percent"])} times as long, if all of them slow down equally.{limit}')


def _title(host):
    return host.get('name', f'host {host["id"]}')


def _named(names):
    """a, b and c; or the first three and how many more there are."""
    more = len(names) - 3
    return ', '.join(names[:3]) + f' and {more:,} more' if more > 0 else names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]


def planned_overload(data, resolved, inputs):
    """The Crowd before a run, from the bytes of a placement that `parse` accepts, or None without an overload."""
    loads = overloads(parse(data, resolved, inputs), inputs)
    return Crowd(loads, resolved, too_small(inputs['vms'], inputs['hosts'], inputs.get('cpu'))) if loads else None


def recorded_overload(run):
    """The Crowd that a run recorded."""
    resolved = json.loads((run/'config/resolved.json').read_text(encoding='utf-8'))
    with (run/'analysis/overloaded_hosts.csv').open(encoding='utf-8', newline='') as file:
        return Crowd({int(row['host_id']): tuple(int(row[column]) for column in ('needed_mips', 'capacity_mips', 'exact_need_hundredths')) for row in csv.DictReader(file)}, resolved)


def _fits(place, vms, hosts, classes, shown, titles, cpu, limit):
    """The checker checks the same again for every placement of a run, but it does not name what is missing."""
    used = {}
    for vm, host in enumerate(place):
        if vms[vm]['mipsPerPe'] > hosts[host]['mipsPerPe']:
            raise ValueError(f'placement puts {shown(vm)} on host {titles[host]} ({classes[host]}), but the VM needs mips_per_pe '
                             f'{vms[vm]["mipsPerPe"]} and the host has {hosts[host]["mipsPerPe"]}')
        if vms[vm]['pes'] > hosts[host]['pes']:
            raise ValueError(f'placement puts {shown(vm)} on host {titles[host]} ({classes[host]}), but the VM has {vms[vm]["pes"]} CPU cores (pes) '
                             f'and the host has {hosts[host]["pes"]}. A VM cannot have more cores than its host')
        used[host] = [taken + need for taken, need in zip(used.get(host, [0] * len(SHARED)), cpu_sharing.demand(vms[vm], cpu))]
    number, lacks = cpu_sharing.text, []        # (host, kind, what is missing) of every limit that is broken, in the order of the hosts.
    for host in sorted(used):
        rooms = list(cpu_sharing.capacity(hosts[host], cpu))
        mips, rooms[MIPS] = rooms[MIPS], rooms[MIPS] * limit // 100
        for kind, (need, room) in enumerate(zip(used[host], rooms)):
            if need > room:
                use = f' at utilization {number(cpu["utilizationPercent"] if cpu else 100)}' if kind == MIPS else ''
                has = f'{mips} and placement.cpu_overload {number(limit)} allows {room}' if kind == MIPS and limit > 100 else room
                has = f'{hosts[host]["pes"]} and may promise {room} at overcommit.cpu {number(cpu["overcommitPercent"])}' if kind == CORES and cpu and cpu['overcommitPercent'] > 100 else has
                lacks.append((host, kind, f'the VMs on host {titles[host]} ({classes[host]}) need {need} {SHARED[kind]}{use}, but the host has {has}'))
    if lacks:
        fullest, first, text = lacks[0]
        loads = overloads(place, {'vms': vms, 'hosts': hosts, 'cpu': cpu})
        real = any(exact > 100 * has for _, has, exact in loads.values())
        fits = real_percent(loads[fullest][2], loads[fullest][1]) if first == MIPS and loads[fullest][2] <= 100 * loads[fullest][1] else None
        # What a higher ratio cannot solve is said at once, not after somebody has set the ratio.
        hard = next((lack for _, kind, lack in lacks if kind > MIPS), None)
        advice = ('Only CPU cores can be overcommitted' if first > MIPS else f'overcommit.cpu and workload.utilization cannot solve this: {hard}' if hard
                  else _advice(place, vms, used, hosts, cpu, limit, first == MIPS, next((lack for _, kind, lack in lacks if kind == MIPS), None), real, fits, too_small(vms, hosts, cpu)))
        raise ValueError(f'placement does not fit: {text}. Hosts that are too full: {len({host for host, _, _ in lacks})}. {advice}')


def _advice(place, vms, used, hosts, cpu, limit, first, busy, real, fits, small):
    """What to do if hosts have given out too many cores or MIPS. The numbers are those of the fullest and of the busiest host, so that they solve it for all.
    `real`: a host needs too much also without the rounding. `fits`: what the VMs of the first host really need of its CPU, in percent, if only the rounding makes it
    too much. `small`: see `too_small`."""
    text = cpu_sharing.text
    ratio = max(-(-100 * load[CORES] // hosts[host]['pes']) for host, load in used.items())
    percent = max(-(-100 * load[MIPS] // (hosts[host]['pes'] * hosts[host]['mipsPerPe'])) for host, load in used.items())
    if ratio > 100 * cpu_sharing.MAX_OVERCOMMIT:
        return f'One host has given out {text(ratio)} times its cores, and at most {cpu_sharing.MAX_OVERCOMMIT} is possible'
    full = not cpu or cpu['utilizationPercent'] == 100
    higher, part = f'overcommit.cpu to at least {text(ratio)}', 'workload.utilization to the part that they use'
    if not busy:
        return f'If the VMs do not use all of their CPU, set {higher} and {part}' if full and limit == 100 else 'Set ' + higher
    cores = higher + ' and ' if ratio > (cpu['overcommitPercent'] if cpu else 100) else ''
    only = (f'A host may need at most {cpu_sharing.MAX_OVERLOAD} times its CPU' if percent > 100 * cpu_sharing.MAX_OVERLOAD
            else f'To only calculate how {"much the hosts are overloaded" if real else "full the hosts are"}, set {cores}placement.cpu_overload to at least {text(percent)}'
            + (f'. {why_too_small(small)}: ' + ('Lattora will then only name the overloaded hosts, and run nothing' if small == 'yes' else 'it will then only name these hosts, and run nothing') if small else ''))
    most = _largest_use(place, vms, hosts) if full else 0
    if most:
        return f'workload.utilization is 1, so every VM uses all of its CPU. If they use at most {text(most)} of it, set {cores}{part}. {only}'
    return ((f'The VMs really need {fits} % of its CPU, and only the rounding to 8 MIPS for each core puts them above what the host has' if fits else 'The VMs use more CPU than the host has') if first else f'A higher overcommit.cpu does not solve this: {busy}') + '. ' + only


def _largest_use(place, vms, hosts):
    """The largest part of their CPU that all VMs can use here, in percent, or 0 if even the smallest is too much."""
    def enough(percent):
        used = [0] * len(hosts)
        for vm, host in zip(vms, place):
            used[host] += cpu_sharing.demand(vm, cpu_sharing.of(100, percent))[MIPS]
        return all(need <= host['pes'] * host['mipsPerPe'] for need, host in zip(used, hosts))
    return cpu_sharing.largest(0, 100, enough)


def _header(line, named):
    if not line.strip(' \t,"'):
        raise _error(1, 'the names of the columns are missing')
    if ',' not in line and (';' in line or '\t' in line):
        raise _error(1, 'the cells must be separated by commas')
    header = _cells(line, 1)
    for position, name in enumerate(header):
        if not name:
            raise _error(1, f'column {position + 1} has no name')
        if name not in COLUMNS:
            if name.isascii() and name.lower().replace(' ', '_') in OTHER_NAMES:
                raise _error(1, f'unknown column: {name}; use vm for the name of a VM and host for the name of its host')
            raise _error(1, f'unknown column: {_clip(name)}; rename or remove it. The columns are ' + ', '.join(COLUMNS))
        if name in header[:position]:
            raise _error(1, f'duplicate column: {name}')
    if named and 'host' not in header:
        raise _error(1, 'host is needed, because the hosts have names')
    if 'host_id' not in header and 'host' not in header:
        raise _error(1, 'host_id or host is needed')
    if 'vm_id' not in header and 'vm' not in header:
        raise _error(1, 'vm_id or vm is needed')
    if 'host' in header and not named:
        raise _error(1, 'host needs the names of the hosts, but the configuration has none. Add the column name to hosts.csv or names to hosts in the '
                        'configuration, or use host_id')
    return header


def _cells(line, row):
    """Double quotes may enclose a whole cell. No cell can hold a comma or a quote, so every comma separates two cells."""
    cells = []
    for cell in line.split(',', len(COLUMNS)):
        cell = cell.strip(' \t')
        if len(cell) > 1 and cell[0] == cell[-1] == '"':
            cell = cell[1:-1].strip(' \t')
        if '"' in cell:
            raise _error(row, 'a quote is only allowed around a whole cell')
        cells.append(cell)
    return cells


def _vm(number, name, names, known, row):
    if not number:
        if not name:
            raise _error(row, 'vm_id or vm is needed')
        found = known.get(name, [])
        if not found:
            raise _unknown(row, 'vm', name, 'VMs', known, names)
        if len(found) > 1:
            raise _error(row, f'vm {name} is the name of {len(found)} VMs; use vm_id')
        return found[0]
    vm = _whole(number)
    if vm is None:
        raise _error(row, 'vm_id must be a whole number')
    if vm >= len(names):
        raise _error(row, f'vm_id {vm} is unknown; ids go from 0 to {len(names) - 1}')
    if name and vm not in known.get(name, []):
        raise _error(row, f'vm_id {vm} is {names[vm]}, not {_clip(name)}')
    return vm


def _host(number, name, titles, ids, row):
    if ids:
        # Lattora groups equal hosts, so the number of a named host is often not its place in hosts.csv. It only checks the name.
        if not name:
            raise _error(row, 'host is needed, because the hosts have names')
        if name not in ids:
            raise _unknown(row, 'host', name, 'hosts', ids, titles)
        if number and _whole(number) != ids[name]:
            raise _error(row, f'host_id is {_clip(number)}, but host {name} has {ids[name]}. The numbers follow the order of the configuration, not of '
                              'hosts.csv. You can leave out host_id')
        return ids[name]
    if not number:
        raise _error(row, 'host_id or host is needed')
    host = _whole(number)
    if host is None:
        raise _error(row, 'host_id must be a whole number: hosts are numbered from 0 in the order of the configuration. A name goes into the column host')
    if host >= len(titles):
        raise _error(row, f'host_id {host} is unknown; ids go from 0 to {len(titles) - 1}')
    return host


def _unknown(row, column, name, things, known, names):
    # All names are ASCII. Other letters can have an ASCII letter as their lower case.
    same = next((other for other in known if other.lower() == name.lower()), None) if name.isascii() else None
    return _error(row, f'{column} {_clip(name)} is not in the list of {things}' + (
        f'; the first is {names[0]}, the last {names[-1]}' if same is None else f', but {same} is. Upper and lower case must be the same'))


def _whole(cell):
    return int(cell) if re.fullmatch('[0-9]{1,18}', cell) else None


def _clip(text):
    """Text of the file in a message: one short line without control characters."""
    safe = re.sub('[^ -~]', '?', text)
    return safe[:80] + '...' if len(safe) > 80 else safe


def shown_path(path):
    """A path in a message: its last part, without control characters and marks that turn the text around."""
    safe = re.sub('[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]', '?', path)
    return '...' + safe[-120:] if len(safe) > 120 else safe


def _error(row, message):
    return ValueError(f'placement row {row}: {message}')


# What a result says about it

def compared(run, cases, objective, unused_hosts, cpu=None):
    """The user's placement next to the best one of the run, by the objective that the run used. `cases` are the rows of its raw/cases.csv.
    `better` is None if no placement is better. Its numbers belong to `algorithm`. The `equally_good` ones have the same objective value,
    but can use other hosts and watts. Every replication has the same VMs, so all cases count."""
    cases, used = list(cases), {}
    with (run/'raw/placements.csv').open(encoding='utf-8', newline='') as file:
        for row in csv.DictReader(file):
            used.setdefault((row['replication'], row['algorithm']), set()).add(row['host_id'])
    rows = [{'algorithm': case['algorithm'], 'hosts_in_use': len(used[case['replication'], case['algorithm']]),
             'power_w': float(case['predicted_power_w']), 'objective_value': float(case['objective_score'])} for case in cases if case['status'] == 'RUN_OK']
    alone = all(case['algorithm'] == GIVEN for case in cases)
    crowded = next((case for case in cases if case['status'] == 'OVERLOADED'), None)
    own = next((row for row in rows if row['algorithm'] == GIVEN), None)
    best = min(rows, key=lambda row: row['objective_value'], default=None)
    # The same hosts in another order can differ in the last digits.
    equal = [row for row in rows if isclose(row['objective_value'], best['objective_value'], rel_tol=2e-12)]
    better = None if own in equal or not equal else {**equal[0], 'equally_good': [name for name in dict.fromkeys(row['algorithm'] for row in equal) if name != equal[0]['algorithm']]}
    if crowded:
        crowd = recorded_overload(run)
        return {'hosts_in_use': len(used[crowded['replication'], GIVEN]), 'power_w': None, 'objective_value': None, 'better': better, 'proven': False, **crowd.facts(SHOWN),
                'text': verdict(None, better, objective, unused_hosts, cpu, alone=alone, crowd=crowd)}
    del own['algorithm']
    return {**own, 'better': better, 'proven': False, 'text': verdict(own, better, objective, unused_hosts, cpu, alone=alone)}


def verdict(own, better, objective, unused_hosts, cpu=None, proven=False, alone=False, crowd=None):
    """One paragraph for the person who asked, with what decides the numbers and what the answer leaves out.
    `proven`: `better`, or their own placement if that is None, is the best possible one."""
    def size(row, note=''):
        return (f'{row["hosts_in_use"]:,} host{"" if row["hosts_in_use"] == 1 else "s"} and {row["power_w"]:,.1f} W'
                + ('' if objective == 'power' else f' (objective {objective}: {row["objective_value"]:,.6g}{note})'))
    if crowd:
        fits = 'without overload' if crowd.hosts else 'that fits after the rounding'
        text = crowd.text() + ' The watts and energy of this placement are not calculated' + (', because an overloaded host would look cheaper than it is. ' if crowd.hosts else '. ')
        if better is None:
            return text + (f'It is proven that no placement {fits} exists{none_after(cpu) if crowd.hosts else ""}.' if proven else 'This run has no other algorithm. Add one, such as FirstFit or HO, to see what a placement '
                           f'{fits} needs.' if alone else f'No algorithm of this run found a placement {fits}, but that is no proof that none exists.')
        text += f'The best possible placement {fits} uses {size(better)}' if proven else f'The best placement {fits} that was found, by {better["algorithm"]}, uses {size(better)}'
    else:
        text = f'Your placement (Given) uses {size(own, ", lower is better")}. '
    if better is None:
        text += ('It is the best possible one. This is proven.' if proven else 'This run has no other algorithm to compare it with.' if alone
                 else 'No algorithm of this run found a better one, but that is no proof that none exists.')
    else:
        if not crowd:
            text += f'The best possible one uses {size(better)}' if proven else f'The best one that was found, by {better["algorithm"]}, uses {size(better)}'
        if objective == 'power' and not crowd:
            saved = f'{100 * (1 - better["power_w"] / own["power_w"]):.1f}'
            text += f', which saves {"less than 0.1" if saved == "0.0" else saved} % of the power'
        text += '. '
        if better['equally_good']:
            *others, last = better['equally_good']
            text += f'{", ".join(others)} and {last} found equally good ones. ' if others else f'{last} found an equally good one. '
        text += 'This is proven.' if proven else 'It is not proven that this is the best possible one.'
    return text + (f' The watts are calculated with every VM {cpu_sharing.load(cpu)} and empty hosts {"left on" if unused_hosts == "idle" else "switched off"}. '
                   'Moving the VMs and keeping a host free for a failure are not part of this answer.')
