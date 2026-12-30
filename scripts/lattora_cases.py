"""What a finished run has to show: hosts, VMs, places and numbers, read from its folder.

Every number comes from the files of the run or from lattora_runs; the only thing that is added up here is what the VMs of one host
reserve, in the same way as lattora_placement does it.
"""
import csv
from itertools import groupby
import json
from operator import itemgetter
from pathlib import Path

from lattora_picture import Placement
from algorithm_table import GIVEN
from lattora_names import DAMAGED, titled
import lattora_runs as runs
from placement_file import host_names, vm_names

RESOURCES = {'memory': ('ramMiB', 1024, 'GiB'), 'cores': ('pes', 1, 'cores'), 'network': ('bwMbps', 1000, 'Gbit/s'), 'disk': ('storageMiB', 1024, 'GiB')}
RENAMED = dict(zip(('pes', 'mips_per_pe', 'ram_mib', 'bw_mbps', 'storage_mib', 'idle_w', 'max_w'), ('pes', 'mipsPerPe', 'ramMiB', 'bwMbps', 'storageMiB', 'idleW', 'maxW')))
CASE = itemgetter('scenario', 'replication', 'algorithm')
MOST_TRIES = 16 << 20       # Bytes of recorded tries that are read to say when a search stopped getting better.


def host_list(config):
    """The hosts of a configuration, one entry for each."""
    return [{RENAMED[key]: value for key, value in kind.items() if key in RENAMED} for kind in config['hosts'] for _ in range(kind['count'])]


class Case:
    """One placement of one algorithm."""
    def __init__(self, key, places, inputs, empty='off', names=(), hosts=None, named=None):
        self.key, self.places, self.inputs, self.empty, self.names, self.named = key, places, inputs, empty, names, named or ()
        self.scenario, self.replication, self.algorithm = key
        self.hosts = inputs['hosts'] if inputs else [None] * (hosts or max(places) + 1)
        self.used = len(set(places))

    def resources(self):
        """The resources of this case, the scarcest first. Without sizes there is only the number of VMs."""
        if not self.inputs:
            return ['VMs']
        need = {name: sum(vm[key] for vm in self.inputs['vms']) / sum(host[key] for host in self.hosts) for name, (key, _, _) in RESOURCES.items()}
        return sorted(need, key=need.get, reverse=True)

    def watts(self):
        """The power of each host as the model predicts it: idle power, and the rest in proportion to the reserved CPU."""
        load = [0] * len(self.hosts)
        for vm, host in zip(self.inputs['vms'], self.places):
            load[host] += vm['pes'] * vm['mipsPerPe']
        return [host['idleW'] + (host['maxW'] - host['idleW']) * used / (host['pes'] * host['mipsPerPe']) if used else host['idleW'] if self.empty == 'idle' else 0
                for host, used in zip(self.hosts, load)]

    def placement(self, resource):
        if not self.inputs:
            most = max(self.places.count(host) for host in set(self.places))
            return Placement([most] * len(self.hosts), [1] * len(self.places), self.places, [.35 + .13 * (vm % 4) for vm in range(len(self.places))])
        key, vms = RESOURCES[resource][0], self.inputs['vms']
        speed = [vm['pes'] * vm['mipsPerPe'] for vm in vms]
        low, high, watts = min(speed), max(speed), self.watts()
        return Placement([host[key] for host in self.hosts], [vm[key] for vm in vms], self.places,
                         [.75 - .75 * (value - low) / (high - low) if high > low else .5 for value in speed],
                         list(self.names), watts, max(watts), self.empty, list(self.named))

    def host(self, index):
        """What is on one host, as text."""
        inside, name = [vm for vm, host in enumerate(self.places) if host == index], self.named[index] if self.named else f'Host {index + 1}'
        if not self.inputs:
            return f'{name}: {len(inside)} VMs'
        if not inside:
            return f'{name} is ' + ('off' if self.empty == 'off' else 'on and does nothing')
        amount = lambda name, key, unit, word: f'{name} {sum(self.inputs["vms"][vm][key] for vm in inside) / unit:,.4g} of {self.hosts[index][key] / unit:,.4g}{" " + word if word != name else ""}'
        return f'{name}   {self.watts()[index]:,.0f} W   ' + '   '.join(amount(name, *how) for name, how in list(RESOURCES.items())[:3])

    def on_host(self, index):
        return [self.names[vm] if self.names else f'vm-{vm}' for vm, host in enumerate(self.places) if host == index]


def waiting(config):
    """The empty hosts of a configuration, before anything is placed."""
    hosts = host_list(config)
    key = 'ramMiB'
    return Placement([host[key] for host in hosts], [], None, power=[1] * len(hosts))


class Scene:
    """A finished run with its placements. `cases` is in the order of the run."""
    def __init__(self, data):
        self.data, self.folder = data, Path(data['output_directory'])
        self.profile, self.name = data['profile'], titled(data)
        self.cases, self.result, self.problem, self.energy, self.improved = {}, None, None, {}, {}
        self.day = None
        try:
            self.problem = None if data['state'] in runs.WORKING else runs.problem(data)
            if data['state'] == 'complete':
                self.result = runs.result(data)
                if self.profile == 'dynamic':
                    self.day = Day(data)
                else:
                    self.read_cases()
        except runs.Failure as failure:
            self.problem = failure
        except DAMAGED as error:
            self.problem = runs.Failure('VALIDATION_FAILED', f'A part of its record is missing or damaged ({type(error).__name__}: {error})', run=self.folder.name)

    def read_cases(self):
        run, config = Path(self.data['run_directory']), self.data.get('resolved_config')
        main = 'raw/cases.csv' if (run/'raw/cases.csv').is_file() else 'raw/main_results.csv'
        runs.unchanged(self.data, 'raw/placements.csv', main)
        with (run/main).open(encoding='utf-8', newline='') as file:
            self.energy = {(row['scenario'], int(row['replication']), row['algorithm']): row for row in csv.DictReader(file) if row['status'] == 'RUN_OK'}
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
        tries = run/'raw/evaluations.csv'
        if tries.is_file() and tries.stat().st_size <= MOST_TRIES:
            runs.unchanged(self.data, 'raw/evaluations.csv')
            self.improved = last_improvements(tries)

    def best(self):
        """The first case to show: the first workload as the user placed it, or as the algorithm with the least mean energy did, so that the picture and the comparison agree."""
        first = next(iter(self.cases))[:2]
        if (*first, GIVEN) in self.cases:
            return *first, GIVEN
        means = {row['name']: row['energy_kj_mean'] for row in self.result['algorithms'] if row['workload'] == first[0] and row['energy_kj_mean'] is not None}
        return min((key for key in self.cases if key[:2] == first and key[2] in means), key=lambda key: means[key[2]], default=next(iter(self.cases)))

    def ranking(self, workload):
        """The algorithms of this workload that found a placement, from the least mean energy to the most."""
        rows = [row for row in self.result['algorithms'] if row['workload'] == workload and row['energy_kj_mean'] is not None]
        return [row['name'] for row in sorted(rows, key=lambda row: row['energy_kj_mean'])]

    def tries_of(self, key):
        value = self.energy.get(key, {}).get('evaluations')
        return int(value) if value else None

    def energy_of(self, key):
        row = self.energy.get(key, {})
        return float(row.get('observed_energy_j') or row.get('energy_j')) / 1000 if row else None

    def power_of(self, key):
        row = self.energy.get(key, {})
        value = row.get('predicted_power_w') or row.get('objective_w')
        return float(value) if value else None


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
        self.horizon, self.hosts = config['horizon_ms'], host_list(config)
        self.names, self.replications = config['replanners'], config['replications']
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
        self.rows = {key: self.parts(found) for key, found in stays.items()}
        self.moves = {}
        for key, found in done.items():
            self.moves[key[:2]] = self.moves.get(key[:2], 0) + len(found)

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
