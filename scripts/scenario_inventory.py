"""Turn two CSV files, a list of VMs and a list of hosts, into one scenario configuration.

Every cell is checked before anything is written. The limits are the ones `lattora run` applies, and an error
names the file, the row and the column. Row 1 is the header.
"""
import argparse
import csv
import json
from pathlib import Path
import re
import shlex

import scenario_runner as scenario

OPTIONAL = {'vms': ('count', 'label'), 'hosts': ('count',)}
REQUIRED = {'vms': (*scenario.DEMANDS, 'length_seconds'),
            'hosts': tuple(key for key in scenario.HOST_KEYS if key != 'count')}
WHOLE_NUMBER = re.compile('[0-9]{1,18}')


def read_rows(path, kind):
    """[(row number, entry)] with whole numbers as integers; an empty optional cell is left out."""
    known, rows = (*OPTIONAL[kind], *REQUIRED[kind]), []
    try:
        with Path(path).open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.reader(stream, strict=True)
            header = [name.strip() for name in next(reader, [])]
            for problem, names in (('unknown', [name for name in header if name not in known]),
                                   ('duplicate', sorted({name for name in header if header.count(name) > 1})),
                                   ('missing', [name for name in REQUIRED[kind] if name not in header])):
                if names:
                    raise ValueError(f'{path} row 1: {problem} column: {", ".join(names)}. Columns are {", ".join(known)}; '
                                     f'{" and ".join(OPTIONAL[kind])} may be left out')
            for cells in reader:
                if not cells:
                    continue
                where = f'{path} row {reader.line_num}'
                if len(cells) != len(header):
                    raise ValueError(f'{where}: {len(cells)} cells, but the header has {len(header)}')
                entry = {}
                for name, cell in zip(header, map(str.strip, cells)):
                    if not cell:
                        if name in REQUIRED[kind]:
                            raise ValueError(f'{where}, {name}: the value is missing')
                    elif name == 'label':
                        entry[name] = cell
                    elif WHOLE_NUMBER.fullmatch(cell):
                        entry[name] = int(cell)
                    else:
                        raise ValueError(f'{where}, {name}: must be a whole number, not {cell!r}')
                rows.append((reader.line_num, {key: entry[key] for key in known if key in entry}))
    except UnicodeDecodeError as error:
        raise ValueError(f'{path} must be UTF-8 text') from error
    except csv.Error as error:
        raise ValueError(f'{path} row {reader.line_num}: {error}') from error
    if not rows:
        raise ValueError(f'{path} has no rows below the header')
    return rows


def host_classes(rows):
    """Equal hosts on consecutive rows become one class, so host ids keep the file order."""
    classes = []
    for number, entry in rows:
        entry = {'count': 1, **entry}
        previous = classes[-1][1] if classes else None
        # A count of zero stays on its own row, where the shared limits reject it.
        if previous and previous['count'] and entry['count'] and all(previous[key] == entry[key] for key in REQUIRED['hosts']):
            previous['count'] += entry['count']
        else:
            classes.append((number, entry))
    return classes


def build(vms_path, hosts_path, name='inventory'):
    """The checked configuration; a rejected value is reported by file, row and column."""
    vms, hosts = read_rows(vms_path, 'vms'), host_classes(read_rows(hosts_path, 'hosts'))
    if len(hosts) > scenario.LIMITS['MAX_HOST_CLASSES']:
        raise ValueError(f'{hosts_path} has {len(hosts)} groups of equal hosts, but at most '
                         f'{scenario.LIMITS["MAX_HOST_CLASSES"]} are supported. Put equal hosts on consecutive rows')
    config = {'config_version': 1, 'name': name, 'master_seed': 123456, 'replications': 1,
              'algorithms': list(scenario.DEFAULT_ALGORITHMS), 'optimizer': {'population': 10, 'iterations': 4},
              'hosts': [entry for _, entry in hosts], 'vms': [entry for _, entry in vms],
              'workload': {'utilization': 1.0, 'release_seconds': 0.0}}
    try:
        return config, scenario.resolve_config(config)
    except scenario.ConfigError as error:
        found = re.fullmatch(r'(vms|hosts)\[(\d+)\]\.(\w+) (.*)', str(error), re.DOTALL)
        if not found:
            raise
        kind, index, field, problem = found.groups()
        path, rows = (vms_path, vms) if kind == 'vms' else (hosts_path, hosts)
        raise ValueError(f'{path} row {rows[int(index)][0]}, {field}: {problem}') from error


def main(argv=None):
    parser = argparse.ArgumentParser(prog='lattora inventory', description=__doc__, allow_abbrev=False,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    for kind in ('vms', 'hosts'):
        parser.add_argument('--'+kind, type=Path, required=True, metavar='CSV',
                            help=f'columns: {", ".join(REQUIRED[kind])}; optional: {", ".join(OPTIONAL[kind])}')
    parser.add_argument('--output', type=Path, required=True, help='new configuration file; an existing file is never replaced')
    parser.add_argument('--name', default='inventory', help='scenario name (default: %(default)s)')
    args = parser.parse_args(argv)
    config, resolved = build(args.vms, args.hosts, args.name)
    with args.output.open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(config, indent=2)+'\n')
    print(f'Wrote {args.output}: {scenario.vm_count(resolved)} VMs, {sum(entry["count"] for entry in resolved["hosts"])} hosts.')
    print('Next: ' + shlex.join(['lattora', 'run', '--profile', 'scenario', '--config', str(args.output), '--dry-run']))
    return 0
