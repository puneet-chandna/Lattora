#!/usr/bin/env python3
"""Does a search plan better moves than the Drain rule? Six invented settings, 60 days each.

  study.py run JAR DIR [SETTING...] [--java JAVA]   run the settings and write DIR/SETTING.csv, one row per case
  study.py analyse DIR/*.csv                        savings and paired differences

All settings are changes of the preset day-planners. The names and the seed decide the traces, so keep both to get
the same days. A setting takes 1 to 5 minutes. The numbers and conclusions are in docs/dynamic-planners.md.
"""
import argparse
import csv
import json
from pathlib import Path
import random
from statistics import mean
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'scripts'))
import dynamic_runner

SEED, DAYS = 4242, 60
SETTINGS = ('small-4', 'base', 'price0', 'search-small', 'mixed-hosts', 'big-40')
FIELDS = ('setting', 'replication', 'replanner', 'energy_mj', 'work_done_mips_ms', 'violations', 'moves_done', 'outcome')


def document(setting):
    config = {**dynamic_runner.preset_config('day-planners'), 'name': 'm-' + setting, 'master_seed': SEED, 'replications': DAYS}
    host, generate = config['hosts'][0], config['generate']
    if setting == 'small-4':
        host['count'] = 4
        generate.update(vms=60, gap_ms={'min': 300000, 'max': 1800000})
    elif setting == 'big-40':
        host['count'] = 40
        generate.update(vms=500, gap_ms={'min': 20000, 'max': 280000})
    elif setting == 'price0':
        config['move_price_j_per_gib'] = 0
    elif setting == 'search-small':
        config['optimizer'] = {'population': 10, 'iterations': 10}
    elif setting == 'mixed-hosts':
        config['hosts'] = [{**host, 'count': 6}, {**host, 'count': 6, 'pes': 24, 'idle_w': 120, 'max_w': 350}]
    return config


def run(jar, java, folder, setting):
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as temporary:
        config = Path(temporary)/'config.json'
        config.write_text(json.dumps(document(setting)), encoding='utf-8')
        subprocess.run([java, '-Xmx512m', '-jar', jar, '--profile', 'dynamic', '--config', config, '--output-dir', temporary],
                       check=True, stdout=subprocess.DEVNULL)
        raw, = Path(temporary).glob('dynamic-*/raw')
        outcomes = dynamic_runner.vm_outcomes(raw/'vms.csv')
        with (raw/'cases.csv').open(newline='', encoding='utf-8') as source, \
                (folder/f'{setting}.csv').open('w', newline='', encoding='utf-8') as target:
            writer = csv.DictWriter(target, FIELDS, extrasaction='ignore', lineterminator='\n')
            writer.writeheader()
            for row in csv.DictReader(source):
                writer.writerow({**row, 'setting': setting, 'outcome': outcomes[row['replication'], row['replanner']]})


def interval(values):
    """Mean and 95 % percentile bootstrap interval, with a fixed seed."""
    draw = random.Random(1)
    means = sorted(mean(draw.choices(values, k=len(values))) for _ in range(4000))
    return f'{mean(values):+.2f} [{means[100]:+.2f}, {means[3899]:+.2f}]'


def analyse(files):
    for path in files:
        days = {}
        with open(path, newline='', encoding='utf-8') as file:
            for row in csv.DictReader(file):
                days.setdefault(row['replication'], {})[row['replanner']] = row
        equal = [day for day in days.values() if len({row['outcome'] for row in day.values()}) == 1]
        energy = lambda day, name: int(day[name]['energy_mj'])
        names = [name for name in equal[0] if name != 'None']
        saved = ', '.join(f'{name} {100 * (1 - sum(energy(day, name) for day in equal) / sum(energy(day, "None") for day in equal)):.2f}'
                          for name in names)
        print(f'{Path(path).stem}: {len(equal)} of {len(days)} days have the same outcome for every VM\n  saved against None, %: {saved}')
        for name in names:
            if name != 'RuleStartHO':
                print(f'  RuleStartHO against {name}, % less energy: '
                      + interval([100 * (1 - energy(day, 'RuleStartHO') / energy(day, name)) for day in equal]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    start = commands.add_parser('run')
    start.add_argument('jar', type=Path)
    start.add_argument('folder', type=Path)
    start.add_argument('settings', nargs='*', metavar='SETTING', help=', '.join(SETTINGS) + ' (default: all)')
    start.add_argument('--java', default='java')
    commands.add_parser('analyse').add_argument('files', nargs='+')
    args = parser.parse_args()
    if args.command == 'analyse':
        analyse(args.files)
    else:
        if unknown := set(args.settings) - set(SETTINGS):
            parser.error('unknown setting: ' + ', '.join(sorted(unknown)))
        for name in args.settings or SETTINGS:
            run(args.jar, args.java, args.folder, name)
            print(name, 'done', flush=True)
