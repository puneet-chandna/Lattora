"""A working run, followed while it writes. Every number comes from its files."""
from itertools import groupby
import json
from pathlib import Path

from lattora_cases import CASE, Case
from lattora_names import DAMAGED
from placement_file import host_names, vm_names

TAIL, MOST = 1 << 20, 1 << 53
ALSO_DONE = 'no_placement_cases', 'overloaded_cases'          # Finished without a simulation.
COUNTS = ('evaluation', 'computing_evaluation', 'population', 'iterations', 'time_ms', 'horizon_ms', 'replication')


def whole(data, names):
    """The counts of a record under these names. With one that cannot be a count the whole record is wrong, and the last good one stays."""
    found = {name: data[name] for name in names if data.get(name) is not None}
    if not all(type(value) is int and 0 <= value < MOST for value in found.values()):
        raise ValueError('a count is wrong')
    if found.get('successful_cases', 0) + sum(found.get(name, 0) for name in ALSO_DONE) > found.get('expected_cases', MOST):
        raise ValueError('more is done than there is to do')
    for done, of in (('successful_cases', 'expected_cases'), ('completed_cases', 'expected_cases'), ('completed_evaluations', 'expected_evaluations'), ('time_ms', 'horizon_ms')):
        if found.get(done, 0) > found.get(of, MOST):
            raise ValueError('more is done than there is to do')
    return found


def power(text):
    """Watts from a table."""
    if not 0 <= (value := float(text)) < MOST:         # Also not a number at all.
        raise ValueError('a power is wrong')
    return value


def told(path):
    """What a progress file says, with only what can be shown."""
    data = json.loads(path.read_text(encoding='utf-8'))
    active = data.get('current_case')
    active = active if isinstance(active, dict) else {}
    return {**whole(data, ('successful_cases', *ALSO_DONE, 'completed_cases', 'expected_cases', 'expected_evaluations', 'completed_evaluations')),
            'current_case': {**{name: active[name] for name in ('phase', 'scenario', 'algorithm', 'replanner') if isinstance(active.get(name), str)}, **whole(active, COUNTS)}}


class Table:
    """The new complete lines of a CSV file that another process still writes."""
    def __init__(self, path):
        self.path, self.place, self.names, self.rest = path, 0, None, b''

    def rows(self):
        try:
            with self.path.open('rb') as file:
                file.seek(self.place)
                data = file.read(8 * TAIL)
        except OSError:
            return
        self.place += len(data)
        *lines, self.rest = (self.rest + data).split(b'\n')
        for line in lines:
            values = line.decode('utf-8', 'replace').rstrip('\r').split(',')
            if self.names is None:
                self.names = values
            elif len(values) == len(self.names):
                yield dict(zip(self.names, values))


class Following:
    """What a working run has written so far. Call `look` often; it reads only what is new."""
    def __init__(self, folder, profile):
        self.folder, self.profile, self.part = Path(folder), profile, None
        self.cases, self.series, self.at, self.now, self.stage, self.tables = {}, {}, {}, {}, '', {}
        self.told, self.tried, self.evaluations, self.done, self.total, self.expected = 0, 0, 0, 0, None, None
        self.config, self.power, self.current, self.group, self.active = None, {}, None, None, None
        self.ended, self.whole, self.most = (0, 0, set()), None, (0, 0)        # Of a tuning run: (cases, tries, folders) of the parts that have ended, (cases, tries) of all, and the most counted so far.

    def look(self):
        """A record that is damaged, or that is written at this moment, changes nothing."""
        try:
            self.read()
        except DAMAGED:
            pass

    def read(self):
        data = json.loads((self.folder/'runner.json').read_text(encoding='utf-8'))
        self.stage, self.config = str(data.get('status')), data.get('resolved_config')
        self.before(data)
        parts = sorted(self.folder.glob('*/*/artifacts/*/progress.json') if self.profile == 'tuning' else self.folder.glob('*/artifacts/*/progress.json') if self.profile in ('stress', 'scenario', 'dynamic') else self.folder.glob('*/run-*/raw'), key=lambda path: path.stat().st_ctime)
        if not parts:
            return
        if parts[-1].parent != self.part:
            self.part = parts[-1].parent
            self.group = self.part.relative_to(self.folder).parts[0]
            self.cases, self.series, self.at, self.power, self.told, self.evaluations, self.done, self.active = {}, {}, {}, {}, 0, 0, 0, None
            names = ('evaluations', 'placements', 'cases') if self.profile in ('stress', 'scenario', 'tuning') else ('optimizer_trace', 'placements', 'main_results')
            self.tables = {kind: Table(self.part/f'raw/{name}.csv') for kind, name in zip(('evaluations', 'placements', 'cases'), names)}
        try:
            self.now = told(self.part/'progress.json')
            self.done = self.now.get('successful_cases', self.now.get('completed_cases', 0)) + sum(self.now.get(name, 0) for name in ALSO_DONE)
            self.total, self.expected = self.now.get('expected_cases'), self.now.get('expected_evaluations')
        except DAMAGED:
            pass
        if self.profile == 'dynamic':
            return
        for row in self.tables['evaluations'].rows():
            key = row['scenario'], int(row['replication']), row['algorithm']
            value = row.get('best_power_w') or row.get('best_fitness_w')
            self.told += 1
            self.current = key
            if value:
                found = self.series.setdefault(key, [])
                if not found or power(value) < found[-1][1]:
                    found.append((int(row['evaluation']), power(value)))
                self.at[key] = int(row['evaluation'])
        # A search first computes its tries, and then it repeats and publishes them: its count is the greater of both. For the whole run only those count here that are not published yet.
        active = self.now.get('current_case') or {}
        case = tuple(active.get(name) for name in ('phase', 'scenario', 'replication', 'algorithm'))
        self.tried, self.active = max(active.get('evaluation') or 0, active.get('computing_evaluation') or 0, self.tried if case == self.active else 0), case
        published = self.now.get('completed_evaluations') or 0
        self.evaluations = max(self.told, self.evaluations, published + max(0, (active.get('computing_evaluation') or 0) - (active.get('evaluation') or 0)))
        for key, rows in groupby(self.tables['placements'].rows(), CASE):
            key = key[0], int(key[1]), key[2]
            self.cases.setdefault(key, []).extend(int(row['host_id']) for row in rows)
        for row in self.tables['cases'].rows():
            if row.get('status') == 'RUN_OK':
                self.power[row['scenario'], int(row['replication']), row['algorithm']] = power(row.get('predicted_power_w') or row.get('objective_w'))
            elif row.get('status') == 'OVERLOADED':
                self.power[row['scenario'], int(row['replication']), row['algorithm']] = None         # A placement without watts.

    def before(self, data):
        """How much of a tuning run is in the parts that have ended."""
        if self.profile == 'tuning':
            work, ended = data.get('planned_work') or {}, [part for part in data.get('parts') or () if part.get('validation') == 'PASS']
            self.ended = sum(part['cases'] for part in ended), sum(part['evaluations'] for part in ended), {part['directory'] for part in ended}
            self.whole = work.get('expected_cases'), work.get('expected_evaluations')

    def counts(self):
        """(cases, all cases, tries, all tries) of the whole run."""
        if not self.whole:
            return self.done, self.total, self.evaluations, self.expected
        cases, tries, ended = self.ended
        if self.part and self.part.relative_to(self.folder).parent.parent.as_posix() not in ended:
            cases, tries = cases + self.done, tries + self.evaluations
        self.most = max(self.most[0], cases), max(self.most[1], tries)         # A new part can be there before its predecessor is recorded.
        return self.most[0], self.whole[0], self.most[1], self.whole[1]

    def case(self, key):
        """A finished case that can be drawn, or None."""
        if key not in self.power:
            return None
        path = self.part/f'scenarios/replication-{key[1]}.json'
        try:
            inputs = json.loads(path.read_text(encoding='utf-8'))['inputs'] if path.is_file() else None
            places, config = self.cases[key], self.config
            if inputs and len(places) != len(inputs['vms']):
                return None
            return Case(key, places, inputs, (config or {}).get('unused_hosts', 'off'), vm_names(config, len(places)) if config else [f'vm-{vm}' for vm in range(len(places))], None, host_names(config) if config else None)
        except DAMAGED:
            return None
