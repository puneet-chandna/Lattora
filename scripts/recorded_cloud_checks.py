#!/usr/bin/env python3
"""Is the small sample of `recorded-cloud` good enough, and do its answers hold for other samples and for another week?

It needs the download of recorded_cloud_sample.py and a built engine, and takes some minutes. The limits were chosen after first trials, and not changed after that.
docs/recorded-cloud.md has the results. This program is not part of the installed app and never runs in CI.

    python3 scripts/recorded_cloud_checks.py DOWNLOADED.zip --folder NEW_FOLDER
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import csv
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys

import dynamic_runner as dynamic
import recorded_cloud_sample as sample

ROOT = Path(__file__).resolve().parents[1]
# The limits. Nobody may change them after seeing a result.
NEED_PERCENT = 10           # A sample against the whole trace: servers needed, mean and peak.
SAVING_POINTS = 2           # The savings by moving in all samples lie within so many percentage points, and all are above 0.
FULLNESS_PERCENT = 95       # 5 points above 90 %, the highest number of Azure for "a key utilization metric" (Protean, OSDI 2020).
EQUAL_POINTS = .25          # Two rules whose energies differ by less than this part of the energy without moves (in percent) count as equal.
OTHERS = range(101, 111)    # Samples that nobody had looked at. Number 0 is the preset.
STEPS = 12                  # Of an hour, for the need: every five minutes.
CPU_USE = 30, 50, 100       # Percent, besides the 10 of the preset.
PLANNERS = ['None', 'Drain', 'HO', 'RuleStartHO']


def need(entries, days=sample.DAYS):
    """Servers needed if VMs could be cut into pieces, over time: the resource of which most is reserved decides."""
    step, size = sample.EDGE_MS // STEPS, [sample.SERVER[name] for name in ('pes', 'ram_mib', 'bw_mbps', 'storage_mib')]
    count = days * 24 * STEPS
    change = [[0] * (count + 1) for _ in size]
    for _, arrival, run, cpu, _, *rest in entries:
        first, last = min(count, -(-arrival // step)), min(count, -(-(arrival + run) // step))
        for resource, amount in zip(change, (cpu, *rest)):
            resource[first] += amount
            resource[last] -= amount
    held, found = [0] * len(size), []
    for moment in range(count):
        held = [amount + resource[moment] for amount, resource in zip(held, change)]
        found.append(max(amount / whole for amount, whole in zip(held, size)))
    return statistics.mean(found), max(found)


def configuration(days, **changes):
    document = deepcopy(dynamic.preset_config('recorded-cloud'))
    document.update(horizon_ms=days * sample.DAY_MS, **changes)
    document['hosts'][0]['count'] = 230         # Enough for every sample.
    if document['unused_hosts'] == 'idle':
        for key in ('boot_ms', 'boot_w'):
            del document['hosts'][0][key]
    if len(document['replanners']) == 1:
        for key in ('replan_every_ms', 'max_moves_per_round', 'move_price_j_per_gib'):
            del document[key]
    return document


def run(folder, name, entries, document):
    """One checked run of Lattora: {planner: its row of raw/cases.csv}, its folder, and the savings that Lattora gives."""
    place = folder/name
    place.mkdir()
    (place/dynamic.RECORDED_PATH.name).write_bytes(sample.trace(entries))
    (place/'config.json').write_text(json.dumps(document))
    done = subprocess.run([sys.executable, '-B', str(ROOT/'scripts/lattora.py'), 'run', '--profile', 'dynamic', '--config', str(place/'config.json'), '--output-dir', str(place/'results'),
                           '--skip-build', '--json', '--yes'], capture_output=True, text=True)
    answer = json.loads(done.stdout)
    if done.returncode or answer['data']['run']['validation'] != 'PASS':
        raise RuntimeError(f'{name}: {done.stdout[-500:]} {done.stderr[-500:]}')
    path, = (place/'results').glob('dynamic-*/production/artifacts/dynamic-*')
    with (path/'raw/cases.csv').open(newline='') as file:
        cases = {row['replanner']: row for row in csv.DictReader(file)}
    return cases, path, {row['algorithm']: row for row in answer['data']['overall']}, answer['data']


def energy(cases, name):
    return int(cases[name]['energy_mj'])


def always_on(path, cases, document):
    """What the case without moves would have used if no server had been switched off: the same placement, and idle power instead of off and boot."""
    host = document['hosts'][0]
    with (path/'raw/hosts.csv').open(newline='') as file:
        rows = [row for row in csv.DictReader(file) if row['replanner'] == 'None']
    return energy(cases, 'None') + sum(host['idle_w'] * (document['horizon_ms'] - int(row['on_ms'])) - int(row['energy_boot_mj']) for row in rows)


def fullness(path, entries, document):
    """The part of the CPU that is reserved on servers that are in use, for each day of the case without moves."""
    size, day = {str(entry[0]): entry[3] for entry in entries}, sample.DAY_MS
    days = document['horizon_ms'] // day
    reserved, events = [0] * days, {}
    spread = lambda since, until: ((number, min(until, (number + 1) * day) - max(since, number * day)) for number in range(since // day, min(days, -(-until // day))))
    with (path/'raw/vms.csv').open(newline='') as file:
        for row in csv.DictReader(file):
            if row['replanner'] == 'None' and row['placed_ms']:
                since, until = int(row['placed_ms']), int(row['end_ms'] or document['horizon_ms'])
                for number, length in spread(since, until):
                    reserved[number] += size[row['vm_id']] * length
                events.setdefault(row['first_host'], []).append((since, until))
    used = [0] * days
    for spans in events.values():
        end = 0
        for since, until in sorted(spans):
            if until > end:
                for number, length in spread(max(since, end), until):
                    used[number] += length
                end = until
    return [100 * part / (time * document['hosts'][0]['pes']) for part, time in zip(reserved, used)]


def order(cases, without):
    """The rules from the least energy to the most; those that are equal stand together."""
    base, groups = energy(cases, 'None'), []
    for amount, name in sorted([(without, 'always on'), *((energy(cases, name), name) for name in cases)]):
        if groups and 100 * (amount - groups[-1][0]) / base < EQUAL_POINTS:
            groups[-1][1].append(name)
        else:
            groups.append((amount, [name]))
    return [sorted(names) for _, names in groups]


def rounded(value):
    """Three digits after the point are more than anybody needs."""
    if isinstance(value, dict):
        return {key: rounded(entry) for key, entry in value.items()}
    return [rounded(entry) for entry in value] if isinstance(value, list) else round(value, 3) if isinstance(value, float) else value


def checks(archive, folder, jobs):
    found = {'limits': {'need_percent': NEED_PERCENT, 'saving_points': SAVING_POINTS, 'fullness_percent': FULLNESS_PERCENT, 'equal_points': EQUAL_POINTS}}
    with sample.opened(archive) as connection:
        everything, _ = sample.rows(connection, share=1)
        mean, peak = need(everything)
        found['whole trace'] = {'vms': len(everything), 'servers_mean': mean, 'servers_peak': peak}
        del everything
        samples = {number: sample.rows(connection, number)[0] for number in (0, *OTHERS)}
        weeks = {(number, week): sample.rows(connection, number, 7 * week, 7)[0] for number in (0, *OTHERS[:3]) for week in (0, 1)}
    if sample.trace(samples[0]) != dynamic.RECORDED_PATH.read_bytes():
        raise ValueError('The list of VMs of the preset is not sample 0')
    found['need'] = {}
    for number, entries in samples.items():
        own = [sample.SHARE * value for value in need(entries)]
        found['need'][number] = {'vms': len(entries), 'mean_percent': 100 * (own[0] / mean - 1), 'peak_percent': 100 * (own[1] / peak - 1)}
    plans = {}
    for number, entries in samples.items():
        plans[f'sample-{number}-BestFit'] = entries, configuration(14)
        plans[f'sample-{number}-FirstFit'] = entries, configuration(14, arrival_rule='FirstFit')
    plans['sample-0-always-on'] = samples[0], configuration(14, unused_hosts='idle', replanners=['None'])
    watts = json.loads((ROOT/'scripts/measured-server.json').read_text(encoding='utf-8'))['watts_at_load_percent']
    for percent in CPU_USE:
        plans[f'sample-0-cpu-{percent}'] = samples[0], configuration(14)
        plans[f'sample-0-cpu-{percent}'][1]['hosts'][0]['max_w'] = watts[str(percent)]
    for (number, week), entries in weeks.items():
        plans[f'sample-{number}-week-{week + 1}'] = entries, configuration(7, replanners=PLANNERS, replan_every_ms=3600000, max_moves_per_round=100, optimizer={'population': 10, 'iterations': 10})
    with ThreadPoolExecutor(jobs) as pool:
        runs = dict(zip(plans, pool.map(lambda name: run(folder, name, *plans[name]), plans)))

    def facts(name):
        entries, document = plans[name]
        cases, path, overall, data = runs[name]
        without = always_on(path, cases, document)
        # As many servers as the preset has for its sample: a tenth more than were needed.
        peak = next(row['most_hosts_in_use'] for row in data['algorithms'] if row['name'] == 'None')
        spare = round(1.1 * peak)
        without -= (document['hosts'][0]['count'] - spare) * document['hosts'][0]['idle_w'] * document['horizon_ms']
        return {'servers': peak, 'servers_always_on': spare, 'refused': int(cases['None']['rejected']), 'kwh': {'always on': without / 3.6e9, **{planner: energy(cases, planner) / 3.6e9 for planner in cases}},
                'saving_off_percent': 100 * (1 - energy(cases, 'None') / without),
                'saving_percent': {planner: row['saving_percent'] for planner, row in overall.items()}, 'moves': {planner: int(row['moves_done']) for planner, row in cases.items()},
                'fullness_percent': fullness(path, entries, document), 'order': order(cases, without), 'replay': data['claims']['replay']}
    found['runs'] = {name: facts(name) for name in plans if name != 'sample-0-always-on'}
    cases, path = runs['sample-0-BestFit'][:2]
    counted, really = always_on(path, cases, plans['sample-0-BestFit'][1]), energy(runs['sample-0-always-on'][0], 'None')
    found['always on, counted against a second run'] = {'counted_kwh': counted / 3.6e9, 'second_run_kwh': really / 3.6e9, 'difference_percent': 100 * (counted / really - 1)}

    best, first = ({number: found['runs'][f'sample-{number}-{rule}'] for number in samples} for rule in ('BestFit', 'FirstFit'))
    others = [found['need'][number] for number in OTHERS]
    savings = [entry['saving_percent']['Drain'] for entry in best.values()]
    lower = [best[number]['kwh']['None'] < first[number]['kwh']['None'] for number in samples]
    full = [max(entry['fullness_percent'][day] for entry in best.values()) for day in range(sample.DAYS)]
    pairs = {number: [found['runs'][f'sample-{number}-week-{week}']['order'] for week in (1, 2)] for number in (0, *OTHERS[:3])}
    found['samples where BestFit needs less energy than FirstFit'] = f'{sum(lower)} of {len(lower)}'         # If not all agree, nobody is called better.
    found['passed'] = {
        'need': all(abs(entry[key]) <= NEED_PERCENT for entry in others for key in ('mean_percent', 'peak_percent')),
        'saving by moving': None not in savings and min(savings) > 0 and max(savings) - min(savings) <= SAVING_POINTS,
        'week 2 has the order of week 1': all(one == two for one, two in pairs.values()),
        'fullness on every day': max(full) <= FULLNESS_PERCENT, 'fullness from day 7 on': max(full[6:]) <= FULLNESS_PERCENT}
    return rounded(found)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument('archive', type=Path, help='the downloaded .zip file')
    parser.add_argument('--folder', type=Path, required=True, help='new folder for the runs and results.json, about 350 MB')
    parser.add_argument('--jobs', type=int, default=max(1, (os.cpu_count() or 2) // 3), help='runs at the same time')
    options = parser.parse_args(argv)
    options.folder.mkdir(parents=True)
    found = checks(options.archive, options.folder.resolve(), options.jobs)
    lines = re.sub(r'\[[^\[\]{}]*\]', lambda row: ' '.join(row[0].split()), json.dumps(found, indent=1))        # A row of numbers stays in one line.
    (options.folder/'results.json').write_text(lines + '\n')
    print(lines)


if __name__ == '__main__':
    main()
