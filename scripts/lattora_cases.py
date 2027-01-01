"""What a finished run has to show: hosts, VMs, places and numbers, read from its folder.

Every number comes from the files of the run or from lattora_runs; the only thing that is added up here is what the VMs of one host
reserve, in the same way as lattora_placement does it.
"""
import csv
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import groupby
import json
from operator import itemgetter
from pathlib import Path

import cpu_sharing
from lattora_picture import Placement
from algorithm_table import GIVEN
import dynamic_runner as dynamic
from lattora_names import DAMAGED, RULES, titled
import lattora_runs as runs
import scenario_runner as scenario
from placement_file import cpu_percent, host_names, overloads, real_percent, vm_names
import report_stats as stats

CPU_USE = 'CPU use'
RESOURCES = {'memory': (2, 1024, 'GiB'), 'cores': (0, 1, 'cores'), 'network': (3, 1000, 'Gbit/s'), 'disk': (4, 1024, 'GiB'), CPU_USE: (1, 1, 'MIPS')}      # The place in cpu_sharing.demand, the unit and its name.
RENAMED = dict(zip(('pes', 'mips_per_pe', 'ram_mib', 'bw_mbps', 'storage_mib', 'idle_w', 'max_w'), ('pes', 'mipsPerPe', 'ramMiB', 'bwMbps', 'storageMiB', 'idleW', 'maxW')))
CASE = itemgetter('scenario', 'replication', 'algorithm')
MOST_HOSTS = 1_000_000      # No configuration allows as many.
MOST_TRIES = 16 << 20       # Bytes of recorded tries that are read to say when a search stopped getting better.


def possible(count, most=MOST_HOSTS):
    """This number of hosts or of sets. A wrong one must fail here: a list of its length could take all memory, and no page would come back."""
    if type(count) is not int or not 0 < count <= most:
        raise ValueError(f'the number {str(count)[:20]} is wrong')
    return count


def empty_hosts(count):
    """Hosts of which only the number is known."""
    return Placement([1] * possible(count), [], None)


def host_list(config):
    """The hosts of a configuration, one entry for each."""
    return [{RENAMED[key]: value for key, value in kind.items() if key in RENAMED} for kind in config['hosts'] for _ in range(possible(kind['count']))]


class Case:
    """One placement of one algorithm."""
    def __init__(self, key, places, inputs, empty='off', names=(), hosts=None, named=None):
        self.key, self.places, self.inputs, self.empty, self.names, self.named = key, places, inputs, empty, names, named or ()
        self.scenario, self.replication, self.algorithm = key
        self.hosts = inputs['hosts'] if inputs else [None] * possible(hosts or max(places) + 1)
        self.used = len(set(places))
        self.cpu = inputs.get('cpu') if inputs else None        # The entry of cpu_sharing: how the VMs share the cores.
        self.load, self.worst, self.full, self.real, self.cpu_first = [], [], [], '', False
        if self.algorithm == GIVEN and inputs and (over := overloads(places, inputs)):
            self.measure_load(over)

    def measure_load(self, over):
        """An overloaded placement has no watts. It has this instead: `load`, what the VMs of each host need of its CPU, as (percent, the percent of that which they
        get), `worst`, the hosts above 100 %, the worst first, and `full`, those that only the rounding of a run puts there. The percent is without that rounding,
        as everywhere where people read it. `real` is the exact one of the first full host."""
        need, has = [0] * len(self.hosts), [host['pes'] * host['mipsPerPe'] for host in self.hosts]
        for vm, host in zip(self.inputs['vms'], self.places):
            need[host] += vm['pes'] * vm['mipsPerPe'] * (self.cpu['utilizationPercent'] if self.cpu else 100)
        self.load = [(cpu_percent(exact, room), min(100, 10_000 * room // exact) if exact else 100) for exact, room in zip(need, has)]
        order = sorted(over, key=lambda host: (-Fraction(need[host], has[host]), host))
        self.worst, self.full, self.cpu_first = [host for host in order if self.load[host][0] > 100], [host for host in order if self.load[host][0] <= 100], True
        self.real = real_percent(need[self.full[0]], has[self.full[0]]) if self.full else ''

    def called(self, host):
        """Hosts without a name have a number in the picture. An overloaded one is looked for in the file of the user, where the first is 0."""
        return self.named[host] if self.named else f'Host {host + 1}' + (f' (id {host})' if self.load else '')

    def amounts(self, name):
        """(what each VM takes of a resource, what each host may give of it). These are the limits that the engine uses."""
        place = RESOURCES[name][0]
        return [cpu_sharing.demand(vm, self.cpu)[place] for vm in self.inputs['vms']], [cpu_sharing.capacity(host, self.cpu)[place] for host in self.hosts]

    def resources(self):
        """The resources of this case, the scarcest first. Without sizes there is only the number of VMs."""
        if not self.inputs:
            return ['VMs']
        need = {}
        for name in RESOURCES:
            if name != CPU_USE or self.cpu or self.cpu_first:         # With full use of real cores it says the same as the cores.
                takes, gives = self.amounts(name)
                need[name] = sum(takes) / sum(gives)
        return sorted(need, key=lambda name: (self.cpu_first and name == CPU_USE, need[name]), reverse=True)

    def watts(self):
        """The power of each host as the model predicts it: idle power, and the rest in proportion to the CPU that its VMs use. Nothing for an overloaded placement."""
        if self.load:
            return []
        load = [0] * len(self.hosts)
        for used, host in zip(self.amounts(CPU_USE)[0], self.places):
            load[host] += used
        return [host['idleW'] + (host['maxW'] - host['idleW']) * used / (host['pes'] * host['mipsPerPe']) if used else host['idleW'] if self.empty == 'idle' else 0
                for host, used in zip(self.hosts, load)]

    def placement(self, resource):
        if not self.inputs:
            most = max(self.places.count(host) for host in set(self.places))
            return Placement([most] * len(self.hosts), [1] * len(self.places), self.places, [.35 + .13 * (vm % 4) for vm in range(len(self.places))])
        takes, gives = self.amounts(resource)
        speed = [vm['pes'] * vm['mipsPerPe'] for vm in self.inputs['vms']]
        real = [host['pes'] / most for host, most in zip(self.hosts, gives)] if resource == 'cores' and self.overcommitted() else []
        low, high, watts = min(speed), max(speed), self.watts()
        return Placement(gives, takes, self.places,
                         [.75 - .75 * (value - low) / (high - low) if high > low else .5 for value in speed],
                         list(self.names), watts, max(watts, default=1), self.empty, list(self.named), real, [percent for percent, _ in self.load], self.load != [] and resource == CPU_USE)

    def overcommitted(self):
        return bool(self.cpu) and self.cpu['overcommitPercent'] > 100

    def host(self, index):
        """What is on one host, as text."""
        inside, name = [vm for vm, host in enumerate(self.places) if host == index], self.called(index)
        if not self.inputs:
            return f'{name}: {len(inside)} VMs'
        if not inside:
            return f'{name} is ' + ('off' if self.empty == 'off' else 'on and does nothing')

        def amount(what):
            (_, unit, word), (takes, gives) = RESOURCES[what], self.amounts(what)
            held, most = sum(takes[vm] for vm in inside), gives[index]
            if what == CPU_USE:
                return f'CPU {100 * held / most:.0f} %'
            if what == 'cores' and self.overcommitted():
                return f'{held:,} cores promised, {self.hosts[index]["pes"]:,} real'
            return f'{what} {held / unit:,.4g} of {most / unit:,.4g}{" " + word if word != what else ""}'
        if self.load:
            percent, get = self.load[index]
            return f'{name}   CPU {percent:,} %' + (f', the VMs get {get} % of that' if percent > 100 else '') + '   ' + '   '.join(map(amount, ('cores', 'memory')))
        return f'{name}   {self.watts()[index]:,.0f} W   ' + '   '.join(map(amount, (CPU_USE, 'cores', 'memory') if self.cpu else ('memory', 'cores', 'network')))

    def on_host(self, index):
        return [self.names[vm] if self.names else f'vm-{vm}' for vm, host in enumerate(self.places) if host == index]


def waiting(config):
    """The empty hosts of a configuration, before anything is placed."""
    hosts = host_list(config)
    key = 'ramMiB'
    return Placement([host[key] for host in hosts], [], None, power=[1] * len(hosts))


@dataclass
class Fair:
    """What may be compared: only the sets of VMs, or the days, that every compared algorithm finished with the same work. The rules are those of
    `lattora report`: a pair with a missing or unequal side says nothing, and two values that differ only by rounding are equal."""
    of: int                                             # How many sets or days the run has.
    sets: list = field(default_factory=list)            # Those that all of `rows` have.
    rows: list = field(default_factory=list)            # (algorithm, energy in kJ, percent more than the base or None), the least first.
    have: dict = field(default_factory=dict)            # For each algorithm the sets that it has.
    pairs: dict = field(default_factory=dict)           # For each planner its comparison with no moves, over `sets`.
    totals: dict = field(default_factory=dict)          # For each planner its sums over `sets`.

    def percent(self, name):
        return next((percent for other, _, percent in self.rows if other == name), None)


def compared(values, of):
    """The Fair of {algorithm: {set: value}}. An algorithm that finished nothing is not compared, so it does not take the others with it."""
    have = {name: found for name, found in values.items() if found}
    sets = sorted(set.intersection(*map(set, have.values()))) if have else []
    means = sorted(((name, stats.average([found[number] for number in sets])) for name, found in have.items() if sets), key=itemgetter(1))
    return Fair(of, sets, [(name, mean, stats.difference(mean, means[0][1])[1]) for name, mean in means], {name: sorted(found) for name, found in values.items()})


def compared_days(cases, outcomes, names, of):
    """The same for a dynamic run, whose base is always no moves. The numbers are those of dynamic_runner for the days that count."""
    have = {name: [] for name in names if name != 'None'}
    for case, _, same in dynamic.pairs(cases, outcomes):
        if same:
            have[case['replanner']].append(int(case['replication']))
    found = {name: days for name, days in have.items() if days}
    days = sorted(set.intersection(*map(set, found.values()))) if found else [] if have else list(range(of))
    here = [case for case in cases if int(case['replication']) in days and case['replanner'] in (*found, 'None')]
    pairs = {pair['algorithm']: pair for pair in dynamic.comparison_facts(here, outcomes)[0]}
    totals = {row['replanner']: row for row in dynamic.totals(here)}
    saved = lambda name: 0.0 if name == 'None' else pairs[name]['saving_percent'] and -pairs[name]['saving_percent']
    return Fair(of, days, sorted(((name, row['energy_mj'] / 1e6, saved(name)) for name, row in totals.items()), key=itemgetter(1)), have, pairs, totals)


class Scene:
    """A finished run with its placements. `cases` is in the order of the run."""
    cloud, reach = None, ()         # The answer of a run with the VMs of `recorded-cloud`, and the fewest and the most servers in use.

    def __init__(self, data):
        self.data, self.folder = data, Path(data['output_directory'])
        self.profile, self.name = data['profile'], titled(data)
        self.cases, self.result, self.problem, self.energy, self.improved = {}, None, None, {}, {}
        self.words = None       # The answer of a tuning run. It has many placements and no single one to show.
        self.day, self.found, self.cpu, self.crowded = None, {}, None, False       # `crowded`: the placement of the user overloads a host.
        try:
            self.cpu = scenario.cpu_of(data.get('resolved_config') or {}) if self.profile in ('scenario', 'tuning') else None
            self.problem = None if runs.works(data) else runs.problem(data)
            if data['state'] == 'complete':
                self.result = runs.result(data)
                if self.profile == 'dynamic':
                    self.day, self.cloud = Day(data), self.result.get('recorded_cloud')
                elif self.profile == 'tuning':
                    self.words = self.result['answer']
                else:
                    self.read_cases()
                    if self.cases:          # What the pages show first.
                        first = self.cases[self.best()]
                        first.placement(first.resources()[0])
                        self.power_of(self.best())
        except runs.Failure as failure:
            self.problem = failure
        except DAMAGED as error:
            self.fail(error)

    def fail(self, error):
        """Something in the files of this run is not as Lattora wrote it. Then nothing of it is a result, and no other run suffers from it."""
        self.problem, self.cases, self.day, self.cloud, self.cpu, self.words = runs.damaged(self.data, error), {}, None, None, None, None

    def read_cases(self):
        run, config = Path(self.data['run_directory']), self.data.get('resolved_config')
        main = 'raw/cases.csv' if (run/'raw/cases.csv').is_file() else 'raw/main_results.csv'
        runs.unchanged(self.data, 'raw/placements.csv', main)
        with (run/main).open(encoding='utf-8', newline='') as file:
            rows = {(row['scenario'], int(row['replication']), row['algorithm']): row for row in csv.DictReader(file)}
        self.energy = {key: row for key, row in rows.items() if row['status'] == 'RUN_OK'}
        for row in self.energy.values():        # All of them now, not while a page is drawn.
            energy(row), watts(row)
        inputs = {}
        for key, places in read_places(run/'raw/placements.csv'):
            replication = key[1]
            if replication not in inputs:
                path = run/f'scenarios/replication-{replication}.json'
                if path.is_file():
                    runs.unchanged(self.data, f'scenarios/replication-{replication}.json')
                inputs[replication] = json.loads(path.read_text(encoding='utf-8'))['inputs'] if path.is_file() else None
            count = int(self.energy.get(key, {}).get('host_count') or 0) or None
            names = vm_names(config, len(places)) if config else [f'vm-{vm}' for vm in range(len(places))]
            self.cases[key] = Case(key, places, inputs[replication], (config or {}).get('unused_hosts', 'off'), names, count, host_names(config) if config else None)
        for key, case in self.cases.items():
            if bool(case.load) != (rows.get(key, {}).get('status') == 'OVERLOADED'):
                raise ValueError('the placement and what the run says about it do not agree')
        self.crowded = any(case.load for case in self.cases.values())
        for case in self.cases.values():        # The same picture for every algorithm, so that they can be compared.
            case.cpu_first = self.crowded
        tries = run/'raw/evaluations.csv'
        if tries.is_file() and tries.stat().st_size <= MOST_TRIES:
            runs.unchanged(self.data, 'raw/evaluations.csv')
            self.improved = last_improvements(tries)

    def best(self):
        """The first case to show: the first workload as the user placed it, or as the algorithm with the least mean energy did, so that the picture and the comparison agree."""
        first = next(iter(self.cases))
        if (*first[:2], GIVEN) in self.cases:
            return *first[:2], GIVEN
        fair = self.fair(first[0])
        return (first[0], fair.sets[0], fair.rows[0][0]) if fair.sets else first

    def values(self, workload, value):
        """{algorithm: {replication: value}} of this workload; `value` takes the row of a case."""
        names = [row['name'] for row in self.result['algorithms'] if row['workload'] == workload]
        return {name: {key[1]: value(row) for key, row in self.energy.items() if key[0] == workload and key[2] == name} for name in names}

    def fair(self, workload):
        """What may be compared for this workload, or for the days of a dynamic run."""
        if self.day:
            return self.day.fair
        if workload not in self.found:
            of = max((row['cases'] + row['without_placement'] + row.get('overloaded_cases', 0) for row in self.result['algorithms'] if row['workload'] == workload), default=0)
            self.found[workload] = compared(self.values(workload, energy), of)
        return self.found[workload]

    def lost_to(self, key):
        """(the simple rule that did best, was it measured by another goal than power) if one did better than this algorithm on the sets that all of them placed,
        measured by what the algorithms had to make small; else None. Values that differ only by rounding are equal."""
        fair = compared(self.values(key[0], lambda row: float(row.get('objective_score') or energy(row))), 0)
        means = {name: mean for name, mean, _ in fair.rows}
        rule = next((name for name in means if name in RULES), None)
        if rule is None or key[2] not in means or (stats.difference(means[rule], means[key[2]])[0] or 0) >= 0:
            return None
        return rule, ((self.data.get('resolved_config') or {}).get('objective') or {}).get('kind', 'power') != 'power'

    def tries_of(self, key):
        value = self.energy.get(key, {}).get('evaluations')
        return int(value) if value else None

    def energy_of(self, key):
        row = self.energy.get(key)
        return energy(row) if row else None

    def power_of(self, key):
        return watts(self.energy.get(key, {}))


def energy(row):
    """The simulated energy of a recorded case in kJ."""
    return amount(row.get('observed_energy_j') or row.get('energy_j')) / 1000


def watts(row):
    value = row.get('predicted_power_w') or row.get('objective_w')
    return amount(value) if value else None


def amount(text):
    """A number of a table that cannot be less than nothing."""
    if not 0 <= (value := float(text)) < 1e18:         # Also not a number at all.
        raise ValueError(f'the number {str(text)[:20]} is wrong')
    return value


def read_places(path):
    """((scenario, replication, algorithm), the host of each VM) for every case in a file of placements."""
    with path.open(encoding='utf-8', newline='') as file:
        for key, rows in groupby((row for row in csv.DictReader(file) if row.get('phase') != 'sensitivity'), CASE):
            yield (key[0], int(key[1]), key[2]), [int(row['host_id']) for row in rows]


def last_improvements(path):
    """For each case: the number of the try that gave the final placement, and the share by which the second half of the tries made it better."""
    better, tries = {}, {}
    with path.open(encoding='utf-8', newline='') as file:
        for row in csv.DictReader(file):
            value = row.get('best_objective_score') or row.get('best_power_w') or row.get('best_fitness_w')
            key = row['scenario'], int(row['replication']), row['algorithm']
            tries[key] = int(row['evaluation'])
            if value and (key not in better or float(value) < better[key][-1][1]):
                better.setdefault(key, []).append((tries[key], float(value)))
    found = {}
    for key, steps in better.items():
        before = [value for number, value in steps if number <= tries[key] / 2] or [steps[0][1]]
        found[key] = steps[-1][0], 1 - steps[-1][1] / before[-1] if before[-1] else 0
    return found


class Day:
    """When each host had a VM on it in a dynamic run, for each replication and re-planner."""
    def __init__(self, data):
        run, config = Path(data['run_directory']), data['resolved_config']
        self.horizon, self.hosts = possible(config['horizon_ms'], 1 << 53), host_list(config)
        for host in config['hosts']:
            possible(host['pes'], 1 << 53)
        self.names, self.replications = config['replanners'], possible(config['replications'], dynamic.model.MAX_REPLICATIONS)
        runs.unchanged(data, 'raw/vms.csv', 'raw/moves.csv', *(f'traces/replication-{number}.csv' for number in range(self.replications)))
        cores = {}
        for number in range(self.replications):
            with (run/f'traces/replication-{number}.csv').open(encoding='utf-8', newline='') as file:
                cores[number] = {row['vm_id']: int(row['pes']) for row in csv.DictReader(file)}
        done = {}
        with (run/'raw/moves.csv').open(encoding='utf-8', newline='') as file:
            for move in csv.DictReader(file):
                if move['result'] == 'DONE':
                    done.setdefault((int(move['replication']), move['replanner'], move['vm_id']), []).append(move)
        stays = {}
        with (run/'raw/vms.csv').open(encoding='utf-8', newline='') as file:
            for row in csv.DictReader(file):
                key = int(row['replication']), row['replanner']
                if not row['placed_ms']:
                    continue
                host, since, need = int(row['first_host']), int(row['placed_ms']), cores[key[0]][row['vm_id']]
                for move in done.get((*key, row['vm_id']), ()):
                    stays.setdefault(key, []).append((host, since, int(move['end_ms']), need))
                    host, since = int(move['target']), int(move['start_ms'])
                stays.setdefault(key, []).append((host, since, int(row['end_ms'] or self.horizon), need))
        self.rows = {(number, name): self.parts(stays.get((number, name), ())) for number in range(self.replications) for name in self.names}
        with (run/'raw/cases.csv').open(encoding='utf-8', newline='') as file:
            self.fair = compared_days(list(csv.DictReader(file)), dynamic.vm_outcomes(run/'raw/vms.csv'), self.names, self.replications)

    def parts(self, stays):
        changes = [[] for _ in self.hosts]
        for host, start, end, need in stays:
            changes[host] += [(start, need), (end, -need)]
        rows = []
        for host, found in enumerate(changes):
            held, since, parts = 0, 0, []
            for time, now in groupby(sorted(found), itemgetter(0)):
                if held > 0 and time > since:
                    parts.append((since, time, held / self.hosts[host]['pes']))
                held, since = held + sum(change for _, change in now), time
            rows.append(parts)
        return rows

    def lit(self, key):
        """The mean number of hosts with a VM over the whole time."""
        return sum(end - start for parts in self.rows[key] for start, end, _ in parts) / self.horizon
