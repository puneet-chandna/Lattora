"""Turn two CSV files, a list of VMs and a list of hosts, into one scenario configuration.

Every cell is checked before anything is written. The limits are the ones `lattora run` applies, and an error
names the file, the row and the column. Row 1 is the header.
"""
import argparse
import csv
from pathlib import Path
import re

from lattora_context import CodedError
import scenario_runner as scenario

OPTIONAL = {'vms': ('count', 'label'), 'hosts': ('count', 'name')}
REQUIRED = {'vms': (*scenario.DEMANDS, 'length_seconds'),
            'hosts': tuple(key for key in scenario.HOST_KEYS if key != 'count')}
WHOLE_NUMBER = re.compile('[0-9]{1,18}')
# The column for a name, and what people write instead.
NAME = {'vms': 'label', 'hosts': 'name'}
OTHER_NAMES = ('label', 'name', 'host', 'host_name', 'hostname', 'vm', 'vm_name')


class CellError(CodedError):
    """A wrong place in a CSV file, which is `field` in JSON."""
    def __init__(self, place, problem):
        super().__init__('CONFIG_INVALID', f'{place}: {problem}')
        self.field = place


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
                    named = problem == 'unknown' and any(name.lower().replace(' ', '_') in OTHER_NAMES for name in names)
                    raise CellError(f'{path} row 1', f'{problem} column: {", ".join(names)}. ' + (f'The name of a {kind[:-1].replace("vm", "VM")} goes into the column {NAME[kind]}. ' if named else '')
                                     + f'Columns are {", ".join(known)}; '
                                     f'{" and ".join(OPTIONAL[kind])} may be left out')
            for cells in reader:
                if not cells:
                    continue
                where = f'{path} row {reader.line_num}'
                if len(cells) != len(header):
                    raise CellError(where, f'{len(cells)} cells, but the header has {len(header)}')
                entry = {}
                for name, cell in zip(header, map(str.strip, cells)):
                    if not cell:
                        if name in REQUIRED[kind]:
                            raise CellError(f'{where}, {name}', 'the value is missing')
                    elif name in NAME.values():
                        entry[name] = cell
                    elif WHOLE_NUMBER.fullmatch(cell):
                        entry[name] = int(cell)
                    else:
                        raise CellError(f'{where}, {name}', f'must be a whole number, not {cell!r}')
                rows.append((reader.line_num, {key: entry[key] for key in known if key in entry}))
    except OSError as error:
        error.error_code = 'CONFIG_UNREADABLE'
        raise
    except UnicodeDecodeError as error:
        raise CodedError('CONFIG_INVALID', f'{path} must be UTF-8 text') from error
    except csv.Error as error:
        raise CellError(f'{path} row {reader.line_num}', error) from error
    if not rows:
        raise CodedError('CONFIG_INVALID', f'{path} has no rows below the header')
    return rows


def named_classes(path, rows):
    """Equal hosts become one class in the order of their first rows. Nobody needs their ids, because every host has a name."""
    classes, seen = {}, {}
    for number, entry in rows:
        name, where = entry.get('name'), f'{path} row {number}'
        if name is None:
            raise CellError(f'{where}, name', 'the value is missing. Either all hosts have a name, or none')
        if re.fullmatch(scenario.HOST_NAME, name) is None:
            raise CellError(f'{where}, name', 'must have 1 to 253 letters, digits, spaces or . _ : / - and start with a letter or a digit')
        if name in seen:
            raise CellError(f'{where}, name', f'{name} is already in row {seen[name]}')
        if entry.get('count', 1) != 1:
            raise CellError(f'{where}, count', 'must be 1 or empty, because a name is for one host')
        seen[name] = number
        sizes = {key: entry[key] for key in REQUIRED['hosts']}
        _, found = classes.setdefault(tuple(sizes.values()), (number, {'count': 0, **sizes, 'names': []}))
        found['count'] += 1
        found['names'].append(name)
    return list(classes.values())


def host_classes(path, rows):
    """Equal hosts on consecutive rows become one class, so host ids keep the file order."""
    if any('name' in entry for _, entry in rows):
        return named_classes(path, rows)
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


def with_nearest(error, hosts):
    """The text of an error of the reader, which has already accepted the hosts. A speed that is no multiple of 8 gets the two nearest
    that are and that a host has."""
    found = re.search(r'mips_per_pe value (\d+) must be a multiple of (\d+)', str(error))
    if not found:
        return str(error)
    value, step = map(int, found.groups())
    lower = value // step * step
    possible = [str(right) for right in (lower, lower + step) if 0 < right <= max(host['mips_per_pe'] for host in hosts)]
    return f'{error}. Use {" or ".join(possible)}' if possible else str(error)


def document(name, hosts, vms):
    """A configuration of listed VMs, with the settings that nobody has chosen."""
    return {'config_version': 1, 'name': name, 'master_seed': 123456, 'replications': 1,
            'algorithms': list(scenario.DEFAULT_ALGORITHMS), 'optimizer': {'population': 10, 'iterations': 4},
            'hosts': hosts, 'vms': vms, 'workload': {'utilization': 1.0, 'release_seconds': 0.0}}


def build(vms_path, hosts_path, name='inventory', change=lambda config: config, changed=()):
    """The checked configuration; a rejected value is reported by file, row and column, except in the lists that are `changed`."""
    vms, hosts = read_rows(vms_path, 'vms'), host_classes(hosts_path, read_rows(hosts_path, 'hosts'))
    if len(hosts) > scenario.LIMITS['MAX_HOST_CLASSES']:
        raise CodedError('CONFIG_INVALID', f'{hosts_path} has {len(hosts)} groups of equal hosts, but at most '
                         f'{scenario.LIMITS["MAX_HOST_CLASSES"]} are supported. ' + ('' if 'names' in hosts[0][1] else
                         'Put equal hosts on consecutive rows; this changes their numbers in a placement. Or give every host a name: then the order does not matter. ')
                         + 'If hosts of the same model differ a little, give them the same numbers: the smallest of each size, and typical watts')
    config = change(document(name, [entry for _, entry in hosts], [entry for _, entry in vms]))
    try:
        return config, scenario.resolve_config(config)
    except scenario.ConfigError as error:
        text = with_nearest(error, config.get('hosts'))
        found = re.fullmatch(r'(vms|hosts)\[(\d+)\]\.(\w+) (.*)', text, re.DOTALL)
        if not found or found[1] in changed:
            raise scenario.ConfigError(text) from error
        kind, index, field, problem = found.groups()
        path, rows = (vms_path, vms) if kind == 'vms' else (hosts_path, hosts)
        raise CellError(f'{path} row {rows[int(index)][0]}, {field}', problem) from error


def parser():
    parser = argparse.ArgumentParser(prog='lattora inventory', description=__doc__, allow_abbrev=False,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    for kind in ('vms', 'hosts'):
        parser.add_argument('--'+kind, type=Path, required=True, metavar='CSV',
                            help=f'columns: {", ".join(REQUIRED[kind])}; optional: {", ".join(OPTIONAL[kind])}'
                                 + (f'. mips_per_pe must be a multiple of {scenario.EXACT_EVENT_DIVISOR}' if kind == 'vms' else ''))
    parser.add_argument('--name', help='scenario name (default: inventory)')
    return parser
