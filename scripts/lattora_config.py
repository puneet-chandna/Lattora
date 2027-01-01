"""A configuration from options: change single values, build a new one from hosts and VMs, and list every key.

The readers in scenario_runner and dynamic_model decide what is right. Here are only the names, units and meanings of the keys;
the limits come from the constants of the readers, and every document goes through the reader again.
"""
import argparse
from collections import namedtuple
from contextlib import suppress
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import sys
import tempfile

from algorithm_table import GIVEN
import cpu_sharing
import dynamic_model as model
import dynamic_runner as dynamic
from lattora_json import Answer, CODES, Failure, add_json, command, failure, table
import lattora_terminal as terminal
import placement_file
import scenario_inventory
import scenario_runner as scenario

CONFIGURED = {'scenario': scenario, 'dynamic': dynamic}
Given = namedtuple('Given', 'source config_path data changes')      # `config_path` is None if there is no file.
# `low` and `high` limit each number; with `step` it must also be a multiple of that. `values`: the possible words, or a pattern.
# `required`: yes, no, or when.
Key = namedtuple('Key', 'path type unit low high step values required default meaning', defaults=(None,) * 9)
TEXT, WHOLE, LISTED, DRAWN = 'text', 'whole number', 'list of whole numbers', 'list or range of whole numbers'
DRAWN_KEYS = ('min', 'max')

UNITS = {'pes': 'cores', 'mips_per_pe': 'MIPS', 'ram_mib': 'MiB', 'bw_mbps': 'Mbit/s', 'storage_mib': 'MiB', 'idle_w': 'W', 'max_w': 'W', 'boot_w': 'W',
         'boot_ms': 'ms', 'migration_mib_per_s': 'MiB/s', 'length_seconds': 's', 'gap_ms': 'ms', 'run_ms': 'ms'}
HOST = {'count': 'number of equal hosts', 'pes': 'CPU cores of one host', 'mips_per_pe': 'speed of one core', 'ram_mib': 'memory', 'bw_mbps': 'network',
        'storage_mib': 'disk', 'idle_w': 'power of a host that is on and does nothing', 'max_w': 'power at full load, at least idle_w',
        'migration_mib_per_s': 'speed at which the memory of a moving VM is copied', 'boot_ms': 'time to switch on', 'boot_w': 'power while it switches on'}
VM = {'pes': 'CPU cores of one VM', 'mips_per_pe': 'speed that the VM needs of each core', 'ram_mib': 'memory', 'bw_mbps': 'network', 'storage_mib': 'disk',
      'length_seconds': 'how long the VM works', 'gap_ms': 'time from one arrival to the next', 'run_ms': 'time that the VM needs at full speed'}
NAME = 'name of the experiment; the VMs that are drawn depend on it'
UNUSED = 'do hosts without a VM switch off, or stay on and use idle_w?'
TOP = {'config_version': 'version of this format', 'master_seed': 'start of all random numbers'}


def _whole(path, low, high, meaning, required='yes', step=None, type=WHOLE, default=None):
    """A row for whole numbers. With `step`, the limits are the first and last value that fit it."""
    if step:
        low, high = -(-low // step) * step, high // step * step
    return Key(path, type, UNITS.get(path.rpartition('.')[2]), low, high, step, required=required, default=default, meaning=meaning)


def _optimizer(when):
    # One search spends population * (1 + 3 * iterations) evaluations, at most INT_MAX, and needs at least 2 and 1.
    return [Key('optimizer', 'object', required=when, meaning='effort of each search; an error if nothing searches'),
            _whole('optimizer.population', 2, scenario.INT_MAX // 4, 'candidates at the same time', when, 2),
            _whole('optimizer.iterations', 1, (scenario.INT_MAX // 2 - 1) // 3, 'rounds of the search', when)]


def _scenario_keys():
    limits = scenario.LIMITS
    host = {**scenario.HOST_BOUNDS, 'pes': (1, limits['MAX_HOST_PES']), 'max_w': (scenario.HOST_BOUNDS['idle_w'][0], scenario.HOST_BOUNDS['max_w'][1])}
    sizes = [(key, 1, limits['MAX_HOST_PES'] if key == 'pes' else scenario.INT_MAX, scenario.EXACT_EVENT_DIVISOR if key == 'mips_per_pe' else None) for key in scenario.DEMANDS]
    seconds, weighted = (limits['MIN_SECONDS'], limits['MAX_SECONDS']), 'if objective.kind is weighted'
    return [
        _whole('config_version', scenario.CONFIG_VERSION, scenario.CONFIG_VERSION, TOP['config_version']),
        Key('name', TEXT, values=scenario.CONFIG_NAME, required='yes', meaning=NAME),
        _whole('master_seed', scenario.LONG_MIN, scenario.LONG_MAX, TOP['master_seed']),
        _whole('replications', 1, limits['MAX_REPLICATIONS'], 'repetitions, each with its own random numbers'),
        Key('algorithms', 'list', values=scenario.ALGORITHMS, required='no', default=scenario.DEFAULT_ALGORITHMS, meaning='what is compared, each at most once'),
        Key('placement', 'object', required='if algorithms has Given, else an error', meaning='where your VMs run now, or any other placement that you made'),
        Key('placement.file', TEXT, required='if there is a placement',
            meaning='CSV file with the columns vm (the name of the VM) or vm_id, and host (the name of the host), or host_id if the hosts have no names, relative to the folder of the configuration'),
        Key('placement.cpu_overload', 'number', low=1.0, high=float(cpu_sharing.MAX_OVERLOAD), required='no',
            meaning='how many times its CPU the VMs of your placement may need from a host, at most 2 decimals; 1 allows no overload. An overloaded host is calculated, not simulated'),
        Key('objective', 'object', required='no', default={'kind': 'power'}, meaning='what the search makes small'),
        Key('objective.kind', TEXT, values=('power', 'utilization', 'weighted'), required='if there is an objective', meaning='power, highest CPU use of a host, or both'),
        Key('objective.weights', 'object', required=weighted, meaning='share of each in the score'),
        *(Key('objective.weights.' + key, 'number', low=0.0, high=1.0, required=weighted, meaning='share; both together are exactly 1') for key in scenario.WEIGHT_KEYS),
        Key('unused_hosts', TEXT, values=('off', 'idle'), required='no', default='off', meaning=UNUSED),
        *_optimizer('if algorithms has ' + ', '.join(scenario.SEARCH_ALGORITHMS)),
        Key('hosts', 'list of objects', required='yes', meaning=f'1 to {limits["MAX_HOST_CLASSES"]} kinds of hosts'),
        *(_whole('hosts[].' + key, *host[key], HOST[key]) for key in scenario.HOST_KEYS),
        Key('hosts[].names', 'list of texts', required='no', meaning='your own name for each of these hosts, if all hosts have one'),
        Key('overcommit', 'object', required='no', meaning='lets a host promise more CPU cores than it has; only useful if the VMs do not use all of their CPU'),
        Key('overcommit.cpu', 'number', low=1.0, high=float(cpu_sharing.MAX_OVERCOMMIT), required='if there is an overcommit',
            meaning=f'promised cores for each real core of a host, at most 2 decimals; 1 is no overcommit, and above {cpu_sharing.USUAL_OVERCOMMIT} you get a warning'),
        Key('vms', 'object or list of objects', required='yes', meaning='an object draws VMs at random; a list has your own VMs'),
        _whole('vms.count', 1, limits['MAX_VMS'], 'number of drawn VMs', 'if vms is an object'),
        *(_whole('vms.' + key, low, high, VM[key], 'if vms is an object', step, LISTED if step else DRAWN) for key, low, high, step in sizes),
        _whole('vms[].count', 1, limits['MAX_VMS'], 'number of equal VMs', 'no', default=1),
        Key('vms[].label', TEXT, values=scenario.VM_LABEL, required='no', meaning='your own name for the VM'),
        *(_whole('vms[].' + key, low, high, VM[key], 'if vms is a list', step) for key, low, high, step in sizes),
        _whole('vms[].length_seconds', *seconds, VM['length_seconds'], 'if vms is a list'),
        Key('workload', 'object', required='yes', meaning='what the VMs do'),
        _whole('workload.length_seconds', *seconds, VM['length_seconds'], 'if vms is an object, else an error', type=DRAWN),
        Key('workload.utilization', 'number', low=0.01, high=1.0, required='yes', meaning='part of its CPU that every VM uses all the time, at most 2 decimals; the speed that a core uses is rounded up to a multiple of 8'),
        Key('workload.release_seconds', 'number', 's', 0.0, 0.0, required='yes', meaning='all VMs start together')]


def _dynamic_keys():
    moves = 'if replanners has more than None, else an error'
    planning = {'replan_every_ms': ('ms', 'time between two plans'), 'max_moves_per_round': ('moves', 'most moves in one plan'),
                'move_price_j_per_gib': ('J/GiB', 'what a planner counts as the price of a move'),
                'migration_slowdown_percent': ('%', 'how much slower a VM works while it moves; only allowed if replanners has more than None')}
    speed = {'pes': (1, model.MAX_HOST_MIPS), 'mips_per_pe': (1, model.MAX_HOST_MIPS)}      # Their product has this limit, and a VM must fit on a host.
    return [
        _whole('config_version', 1, 1, TOP['config_version']),
        Key('name', TEXT, values=scenario.CONFIG_NAME, required='yes', meaning=NAME),
        _whole('master_seed', scenario.LONG_MIN, scenario.LONG_MAX, TOP['master_seed']),
        _whole('replications', 1, model.MAX_REPLICATIONS, 'repetitions, each with other drawn VMs; 1 with trace'),
        _whole('horizon_ms', 1, model.MAX_TIME_MS, 'simulated time')._replace(unit='ms'),
        Key('unused_hosts', TEXT, values=('off', 'idle'), required='yes', meaning=UNUSED),
        Key('arrival_rule', TEXT, values=model.ARRIVAL_RULES, required='yes', meaning='how a new VM gets its host'),
        _whole('max_wait_ms', 0, model.MAX_TIME_MS, 'a VM that finds no host for so long is rejected')._replace(unit='ms'),
        Key('replanners', 'list', values=model.REPLANNERS, required='yes', meaning='who plans moves; None (no moves) must be in the list'),
        *(_whole(key, *model.REPLAN_BOUNDS[key], meaning, 'no' if key == 'migration_slowdown_percent' else moves,
                 default=model.DEFAULT_SLOWDOWN if key == 'migration_slowdown_percent' else None)._replace(unit=unit) for key, (unit, meaning) in planning.items()),
        *_optimizer('if replanners has ' + ', '.join(model.SEARCHES)),
        Key('hosts', 'list of objects', required='yes', meaning=f'1 to {model.MAX_HOST_CLASSES} kinds of hosts'),
        *(_whole('hosts[].' + key, *bounds, HOST[key]) for key, bounds in {**model.HOST_BOUNDS, **speed}.items()),
        *(_whole('hosts[].' + key, *bounds, HOST[key], 'if unused_hosts is off, else an error') for key, bounds in model.BOOT_BOUNDS.items()),
        Key('trace', 'object', required='if there is no generate', meaning='your own VMs'),
        Key('trace.file', TEXT, required='if there is a trace', meaning='CSV file, relative to the folder of the configuration'),
        Key('generate', 'object', required='if there is no trace', meaning='VMs that are drawn at random'),
        _whole('generate.vms', 1, model.MAX_VMS, 'number of drawn VMs', 'if there is a generate'),
        *(_whole('generate.' + key, *bounds, VM[key], 'if there is a generate', type=DRAWN) for key, bounds in {**model.DRAWS, **speed}.items())]


KEYS = {'scenario': _scenario_keys(), 'dynamic': _dynamic_keys()}
RULES = {
    'scenario': [
        f'All hosts together: at most {scenario.LIMITS["MAX_HOSTS"]} hosts and {scenario.LIMITS["MAX_HOST_PES"]} cores. All VMs together: at most {scenario.LIMITS["MAX_VMS"]}.',
        'No VM may need more of one thing than the largest host has.',
        'With overcommit.cpu, the VMs on a host may have more cores together than the host. The CPU that they use (pes * mips_per_pe * workload.utilization) must still fit, and so must memory, network and disk.',
        f'A list of whole numbers has 1 to {scenario.LIMITS["MAX_DECLARED_VALUES"]} values that never go down; a range is {{"min": A, "max": B}}. Each VM gets a random value of it. mips_per_pe of a VM needs a list, because not every number of a range is a multiple of {scenario.EXACT_EVENT_DIVISOR}.',
        f'VMs times hosts, and all evaluations of a run, are at most {scenario.INT_MAX}. A search needs population * (1 + 3 * iterations) evaluations.'],
    'dynamic': [
        f'All hosts together: at most {model.MAX_HOSTS}. pes times mips_per_pe of a host is at most {model.MAX_HOST_MIPS}.',
        'Every VM must fit on an empty host, and must arrive before horizon_ms.',
        f'The list of VMs is a CSV file sorted by arrival, with whole numbers and exactly this header: {",".join(model.TRACE_FIELDS)}. vm_id counts from 0.',
        f'A list of whole numbers has 1 to {model.MAX_LISTED_VALUES} values; a range is {{"min": A, "max": B}}. Each VM gets a random value of it.',
        f'replan_every_ms gives at most {model.MAX_ROUNDS} plans before horizon_ms. All searches of a run need at most {scenario.INT_MAX} evaluations; '
        'one needs population * (1 + 3 * iterations).']}
EXAMPLES = {'scenario': 'known-answer-inventory', 'dynamic': 'day-hosts-off'}


# Change single values

def setting(text):
    if text.find('=') < 1:
        raise argparse.ArgumentTypeError(f'write PATH=VALUE, such as hosts.0.count=8, not "{text}"')
    return text


class WrongKey(scenario.ConfigError):
    """A path that does not exist. `field` is the place that exists, `allowed` what can follow there."""
    def __init__(self, message, field, allowed):
        super().__init__(message)
        self.field, self.allowed = field or None, allowed


def _below(profile, pattern):
    """The names that can follow a place in a document, such as `hosts[]`."""
    start = pattern + '.' if pattern else ''
    names = [key.path.removeprefix(start) for key in KEYS[profile] if key.path.startswith(start)]
    drawn = any(key.path == pattern and key.type == DRAWN for key in KEYS[profile])
    return DRAWN_KEYS if drawn else tuple(dict.fromkeys(re.split(r'[.[]', name)[0] for name in names))


def _value(text, kind, option):
    try:
        found = scenario.parse_value(text)
    except (scenario.ConfigError, RecursionError) as error:
        if text.lstrip().startswith(('{', '[')):        # No text of a configuration starts like that, so somebody wanted JSON.
            raise scenario.ConfigError(f'{option}: ' + ('nested too deeply' if isinstance(error, RecursionError) else f'{error}. Words inside a list or object need double quotes')) from error
        return text
    return text if kind == TEXT and found is not None and not isinstance(found, str) else found


def leaves(value, path=()):
    """The path of every single value in a document."""
    if isinstance(value, (dict, list)):
        return [leaf for key, entry in (value.items() if isinstance(value, dict) else enumerate(value)) for leaf in leaves(entry, (*path, key))]
    return [] if value is None else [path]


def put(document, profile, path, text, option, chosen):
    """Set one value of a document. Objects and lists that are missing on the way are added, and so is one new entry of a list.
    `chosen` has the paths of all values that somebody gave."""
    parts = re.sub(r'\[(\d+)\]', r'.\1', path).split('.')        # The error messages write hosts[0].count.
    here, pattern, place, where = document, '', '', ()
    for part, following in zip(parts, [*parts[1:], None]):
        if isinstance(here, list):
            if not re.fullmatch('[0-9]{1,6}', part) or int(part) > len(here):
                raise WrongKey(f'{option}: {place} is a list with {len(here)} entries, so a number from 0 to {len(here)} must follow, not "{part}"',
                               place, f'0 to {len(here)}')
            part = int(part)
            pattern, place = pattern + '[]', f'{place}[{part}]'
            if part == len(here):
                here.append(None)
        else:
            names = _below(profile, pattern) if isinstance(here, dict) else ()
            if profile == 'dynamic' and part == 'overcommit' and not pattern:
                raise scenario.ConfigError(model.NO_OVERCOMMIT)
            if profile == 'dynamic' and path == 'placement.cpu_overload':
                raise scenario.ConfigError(model.NO_OVERLOAD)
            if part not in names:
                known = ', '.join(names)
                raise WrongKey(f'{option}: {place or "the configuration"} has no key "{part}". ' + (f'Keys there: {known}' if known else 'It is a single value'),
                               place, known or None)
            pattern, place = (f'{start}.{part}' if start else part for start in (pattern, place))
            here.setdefault(part, None)
        kind = next((key.type for key in KEYS[profile] if key.path == pattern), '')
        where += (part,)
        if following is None:
            here[part] = _value(text, kind, option)
            forget(chosen, where)
            chosen.update(leaves(here[part], where))
        elif here[part] is None:
            here[part] = [] if 'list' in kind and (following.isdigit() or not _below(profile, pattern)) else {}
        here = here[part]


def forget(chosen, where):
    """What is below this place gets another value."""
    chosen.difference_update([path for path in chosen if path[:len(where)] == where])


def change(document, profile, changes, chosen=None):
    """Apply every PATH=VALUE of --set in order. The reader has not checked the result yet."""
    chosen = set() if chosen is None else chosen
    for text in changes:
        path, _, value = text.partition('=')
        put(document, profile, path, value, '--set ' + path, chosen)
    return document


def document_bytes(document):
    try:
        return scenario.request_bytes(document)
    except TypeError as error:      # A Decimal, which only a number with very many digits becomes.
        raise scenario.ConfigError('a number has too many digits for --set; write it with at most 17') from error


def given(profile, config, preset, changes, stdin):
    """The configuration of a run that comes from stdin or is changed with --set."""
    if preset is not None:      # Always with --set.
        source, path, data = 'preset:' + preset, None, None
    elif stdin is None:
        source, path, data = str(config), config.absolute(), scenario.read_request(config)
    elif stdin.strip():
        source, path, data = 'stdin', None, stdin
    else:
        raise scenario.ConfigError('stdin is empty, so there is no configuration. Did the command before the pipe fail?')
    if changes:
        try:
            document = scenario.parse_request(data) if data is not None else CONFIGURED[profile].preset_config(preset)
            source, data = source + ' (changed)', document_bytes(change(document, profile, changes))
        except RecursionError as error:
            raise scenario.ConfigError('invalid JSON: nested too deeply') from error
    return Given(source, path, data, list(changes))


def read_stdin(refuse):
    """The configuration of `--config -`. A person at a terminal gets an error instead of a program that waits."""
    if sys.stdin is None or sys.stdin.isatty():
        refuse('--config - reads the configuration from a pipe or a file: lattora config new ... --output - | lattora run ... --config -')
    return sys.stdin.buffer.read()


# lattora config, lattora inventory

def path_or_pipe(text):
    """A path, or - for stdin or stdout. A file with this name is ./-"""
    path = Path(text)
    return path.absolute() if path == Path('-') and text != '-' else path


def add_document_options(parser):
    parser.add_argument('--set', action='append', type=setting, default=[], dest='changes', metavar='PATH=VALUE',
                        help='change one value, such as hosts.0.count=8; the value is JSON or text; repeat for more')
    parser.add_argument('--output', type=path_or_pipe, required=True, metavar='FILE', help='new configuration file, or - for stdout')
    parser.add_argument('--replace', action='store_true', help='replace the file if it exists')
    add_json(parser)


def add_placement(parser, profile=''):
    parser.add_argument('--placement', type=Path, metavar='FILE.csv',
                        help=profile + 'where your VMs run now: a row for every VM with vm (its name) or vm_id, and host (its name), or host_id if the hosts have no names. The run compares it as the algorithm Given')


def use_placement(document, options, chosen):
    """--placement: name the file, and add Given to the algorithms."""
    if options.placement:
        names = document.get('algorithms') or list(scenario.DEFAULT_ALGORITHMS)
        if isinstance(names, list) and GIVEN not in names:
            document['algorithms'] = [*names, GIVEN]
        entry = document.get('placement')       # --set can have put placement.cpu_overload there.
        document['placement'] = {**(entry if isinstance(entry, dict) else {}), 'file': beside(options.placement, options.output)}
        chosen.add(('placement', 'file'))
    return document


def config(arguments, parse):
    parser = argparse.ArgumentParser(prog='lattora config', description='Show the keys of a configuration, or make one from options.', allow_abbrev=False)
    actions = parser.add_subparsers(dest='action', required=True, metavar='schema|new')
    text = 'List every key with its unit, limits, default and meaning, and show a small example.'
    schema_parser = actions.add_parser('schema', help='list every key', description=text, allow_abbrev=False)
    schema_parser.add_argument('profile', choices=CONFIGURED)
    add_json(schema_parser)
    text = ('Make a configuration from options. K is a key of a host or VM: see "lattora config schema". Sizes are whole numbers in MiB, Mbit/s, W and MIPS per core. '
            'In a scenario, mips_per_pe of a VM must be a multiple of 8. What you do not give comes from the preset, or is a default that the answer names.')
    new_parser = actions.add_parser('new', help='make a configuration', description=text, allow_abbrev=False,
        epilog='One pipe does a whole experiment: lattora config new scenario --host ... --vm ... --output - | lattora run --profile scenario --config -')
    new_parser.add_argument('profile', choices=CONFIGURED)
    new_parser.add_argument('--preset', choices=[name for module in CONFIGURED.values() for name in module.PRESETS], metavar='NAME', help='start from this preset')
    new_parser.add_argument('--host', action='append', default=[], metavar='K=V,...', help='one kind of host, count is 1 if left out; repeat for more')
    new_parser.add_argument('--vm', action='append', default=[], metavar='K=V,...', help='scenario: one kind of VM; repeat for more')
    new_parser.add_argument('--trace', type=Path, metavar='FILE.csv', help='dynamic: your list of VMs with their times')
    add_placement(new_parser, 'scenario: ')
    new_parser.add_argument('--name', help='name of the experiment (default: that of the preset, or my-experiment)')
    add_document_options(new_parser)
    options = parse(parser, arguments)
    if options.action == 'schema':
        return schema(options.profile)
    try:
        return new(options)
    except (scenario.ConfigError, OSError) as error:
        raise failure(error) from error


def sentence(key):
    """A key in words. Only what is not usual is said: usual is a whole number that must be there."""
    if key.values:
        allowed = 'text like ' + key.values if isinstance(key.values, str) else ('list of ' if key.type == 'list' else '') + ', '.join(key.values)
    elif key.low is None:
        allowed = key.type
    else:
        allowed = (key.type.removesuffix('whole numbers') if key.type in (LISTED, DRAWN) else '') + (f'{key.low}' if key.low == key.high else f'{key.low} to {key.high}') + (
            f' {key.unit}' if key.unit else '') + (f', multiple of {key.step}' if key.step else '')
    needed = {'yes': '', 'no': 'Optional.' if key.default is None else f'Default: {json.dumps(key.default)}.'}.get(key.required, f'Needed {key.required}.')
    return f'{allowed}. {key.meaning[0].upper()}{key.meaning[1:]}' + ('' if key.meaning.endswith('?') else '.') + (' ' + needed if needed else '')


def schema(profile):
    module, example = CONFIGURED[profile], EXAMPLES[profile]
    shown = module.preset_config(example)
    rows = [{'path': key.path, 'type': key.type, 'unit': key.unit, 'min': key.low, 'max': key.high, 'multiple_of': key.step, 'values': key.values,
             'required': key.required, 'default': key.default, 'meaning': key.meaning} for key in KEYS[profile]]
    text = '\n'.join([*table((key.path, sentence(key)) for key in KEYS[profile]), '',
                      'In --set, a number stands for []: hosts.0.count is the first kind of host. The value null removes a key.', *RULES[profile], '',
                      f'Example (preset {example}):', scenario.request_bytes(shown).decode().rstrip()])
    return Answer('config.schema', {'profile': profile, 'keys': rows, 'rules': RULES[profile], 'example': shown}, text,
                  next=[command('presets', '--profile', profile, '--json')])


def _entries(document, profile, kind, texts, option, chosen):
    """Replace the hosts or VMs by those of the options. Every option is one entry."""
    document[kind] = []
    forget(chosen, (kind,))
    for index, text in enumerate(texts):
        named = [part.partition('=') for part in text.split(',')]
        keys = [key.strip() for key, _, _ in named]
        if not all(equals and key for key, (_, equals, _) in zip(keys, named)) or len(set(keys)) < len(keys):
            raise Failure('USAGE', f'{option} {text}: write KEY=VALUE,KEY=VALUE with every key once.', fix=f'See "lattora config schema {profile}" for the keys.')
        for key, (_, _, value) in zip(keys, named):
            put(document, profile, f'{kind}.{index}.{key}', value, option, chosen)
        document[kind][index].setdefault('count', 1)


def _first(changes):
    """The top keys that --set names."""
    return {re.split(r'[.[=]', change)[0] for change in changes}


def _defaults(profile):
    """What a new configuration has if nobody says something else."""
    if profile == 'scenario':
        return {**scenario_inventory.document('my-experiment', None, None), 'unused_hosts': 'off'}
    return {key: value for key, value in {**dynamic.preset_config('day-hosts-off'), 'name': 'my-experiment', 'replications': 1, 'hosts': None}.items() if key != 'generate'}


def new(options):
    profile, own = options.profile, ('--vm', '--trace')[options.profile == 'dynamic']
    if options.vm and profile == 'dynamic' or options.trace and profile == 'scenario':
        raise Failure('USAGE', 'A dynamic experiment takes its VMs from --trace FILE.csv, or draws them.' if options.vm else 'A scenario takes its VMs from --vm or a preset.')
    if options.preset and options.preset not in CONFIGURED[profile].PRESETS:
        raise Failure('USAGE', f'{options.preset} is not a {profile} preset.', fix=f'Run "lattora presets --profile {profile}".')
    if options.placement and profile == 'dynamic':
        raise Failure('USAGE', 'A dynamic experiment has no --placement: its VMs come and go.')
    named = _first(options.changes)
    if not options.preset:
        absent = [option for option, found in (('--host', options.host or 'hosts' in named), (own, options.vm or options.trace or {'vms', 'trace', 'generate'} & named)) if not found]
        if absent:
            raise Failure('USAGE', 'Give ' + ' and '.join(absent) + ', or start from a --preset.')
    document = CONFIGURED[profile].preset_config(options.preset) if options.preset else _defaults(profile)
    chosen = set(leaves(document)) if options.preset else set()
    if options.host:
        _entries(document, profile, 'hosts', options.host, '--host', chosen)
    if options.vm:
        _entries(document, profile, 'vms', options.vm, '--vm', chosen)
        document['workload'].pop('length_seconds', None)
    if options.trace:
        document.pop('generate', None)
        document.update(trace={'file': beside(options.trace, options.output)}, replications=1)
        chosen.add(('trace', 'file'))
        chosen.discard(('replications',))
    if options.name is not None:
        document['name'] = options.name
        chosen.add(('name',))
    use_placement(change(document, profile, options.changes, chosen), options, chosen)
    if absent := missing(profile, document):
        raise WrongKey('This is missing: ' + ', '.join(absent), absent[0], None)
    if profile == 'dynamic' and dynamic.bundled_trace(options.preset, document):
        return with_vms(document, options, chosen)
    return finish(profile, document, options, chosen)


def with_vms(document, options, chosen):
    """A configuration from a preset with a list of VMs gets its own copy of this list. An update removes the folder of the app."""
    if options.output == Path('-'):
        document['trace'] = dynamic.copied_config('recorded-cloud')['trace']
        return finish('dynamic', document, options, chosen)
    path, data = options.output.parent/dynamic.RECORDED_PATH.name, dynamic.RECORDED_PATH.read_bytes()
    made = not os.path.lexists(path)
    if made:
        save(data, path, False, ())
    elif not path.is_file() or path.read_bytes() != data:
        raise Failure('USAGE', f'{path} is another file, so the list of VMs of the preset cannot be put there.', fix='Write the configuration into another folder.')
    try:
        answer = finish('dynamic', document, options, chosen)
    except BaseException:
        if made:
            path.unlink(missing_ok=True)
        raise
    return answer._replace(text=answer.text.replace('\nNext: ', f'\nIts VMs are in {path}.\nNext: ', 1))


def numbers(indexes):
    """0, 1, 2, 5 as 0-2,5"""
    groups = []
    for index in indexes:
        if groups and groups[-1][1] == index - 1:
            groups[-1][1] = index
        else:
            groups.append([index, index])
    return ','.join(str(first) if first == last else f'{first}-{last}' for first, last in groups)


def missing(profile, document):
    """Every key that must be there and is not, all at once. The reader stops at the first one."""
    vms, objective, found = document.get('vms'), document.get('objective'), []
    field, searches = ('algorithms', scenario.SEARCH_ALGORITHMS) if profile == 'scenario' else ('replanners', model.SEARCHES)
    names = document.get(field) or (scenario.DEFAULT_ALGORITHMS if profile == 'scenario' else ())
    names = names if isinstance(names, (list, tuple)) else ()
    needed = {'yes', *(name for name, true in (('if vms is an object', isinstance(vms, dict)), ('if vms is a list', isinstance(vms, list)),
                                             ('if unused_hosts is off', document.get('unused_hosts') == 'off'),
                                             ('if there is a generate', document.get('generate') is not None),
                                             ('if there is a trace', document.get('trace') is not None),
                                             ('if algorithms has Given', profile == 'scenario' and GIVEN in names),
                                             ('if there is a placement', document.get('placement') is not None),
                                             ('if there is an objective', objective is not None),
                                             ('if there is an overcommit', document.get('overcommit') is not None),
                                             ('if objective.kind is weighted', isinstance(objective, dict) and objective.get('kind') == 'weighted'),
                                             ('if replanners has more than None', profile == 'dynamic' and len(names) > 1),
                                             (f'if {field} has ' + ', '.join(searches), any(name in searches for name in names))) if true)}
    for key in KEYS[profile]:
        parent, _, name = key.path.rpartition('.')
        if key.required.removesuffix(', else an error') not in needed:
            continue
        here = document
        for part in filter(None, parent.removesuffix('[]').split('.')):
            here = here.get(part) if isinstance(here, dict) else None
        if parent.endswith('[]'):
            absent = [index for index, entry in enumerate(here if isinstance(here, list) else []) if isinstance(entry, dict) and entry.get(name) is None]
            if absent:
                found.append(f'{parent[:-2]}[{numbers(absent)}].{name}')
        elif isinstance(here, dict) and here.get(name) is None:
            found.append(key.path)
    return found


def not_given(profile, document, resolved, chosen):
    """The values that nobody gave, by their place: from the defaults here, or added by the reader."""
    found, single = {}, {}
    fixed = {key.path for key in KEYS[profile] if key.low is not None and key.low == key.high}
    if profile == 'scenario' and not scenario.cpu_of(resolved):
        fixed.add('workload.utilization')       # Full use is what everybody expects. With overcommit it is a choice that matters.
    for key, value in document.items():
        own = [path for path in leaves(value, (key,)) if '.'.join(map(str, path)) not in fixed]
        unknown = [path for path in own if not any(path[:length] in chosen for length in range(1, len(path) + 1))]
        if unknown and (len(unknown) == len(own) or isinstance(value, list) and not isinstance(value[0], dict)):
            found[key] = resolved[key]
        else:
            for path in unknown:
                single.setdefault((key, path[-1]) if isinstance(value, list) else path, []).append(path)
    if isinstance(document.get('vms'), list) and ('vms',) not in chosen:
        absent = [('vms', index, 'count') for index, entry in enumerate(document['vms']) if entry.get('count') is None]
        if absent:
            single['vms', 'count'] = sorted(single.get(('vms', 'count'), []) + absent)
    for path, places in single.items():
        if isinstance(document[path[0]], list):
            found[f'{path[0]}[{numbers([where[1] for where in places])}].{path[1]}'] = resolved[path[0]][places[0][1]][path[1]]
        else:
            value = document
            for part in path:
                value = value[part]
            found['.'.join(map(str, path))] = value
    for key in KEYS[profile]:
        if key.default is not None and document.get(key.path) is None and key.path in resolved:
            found[key.path] = key.default if key.type == 'object' else resolved[key.path]
    return found


def beside(path, output):
    """The path from the folder of the new configuration, or from this folder for stdout. An absolute path stays as it is."""
    if path.is_absolute() or output == Path('-'):
        return str(path)
    folder = os.path.relpath(os.path.realpath(path.parent), os.path.realpath(output.parent))
    return os.path.normpath(os.path.join(folder, path.name))


def finish(profile, document, options, chosen, inputs=(), check=True, named=True):
    """Check a new configuration and write it. `chosen` are the paths of the values that somebody gave, `named`: say which are not."""
    piped, data = options.output == Path('-'), document_bytes(document)
    if not options.output.parent.exists():
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(options.output))
    if piped and (options.json or options.replace):
        raise Failure('USAGE', '--output - writes the configuration itself, so it cannot be used with ' + ('--json.' if options.json else '--replace.'))
    crowd = None
    if profile == 'scenario':
        try:
            resolved = scenario.resolve_config(scenario.parse_request(data))
        except scenario.ConfigError as error:
            raise scenario.ConfigError(scenario_inventory.with_nearest(error, document.get('hosts'))) from error
        if 'placement' in resolved:
            folder = Path() if piped else options.output.parent
            crowd = placement_file.planned_overload(scenario.read_placement(resolved, folder), resolved, scenario.generated_spec(resolved, 0)['inputs'])
            inputs = [*inputs, folder/resolved['placement']['file']]
        vms, possible = scenario.vm_count(resolved), feasible(scenario.feasibilities(resolved), resolved, crowd) if check else None
    else:
        resolved, folder = model.resolve_request(data), Path() if piped else options.output.parent
        vms, possible = dynamic.check_traces(resolved, folder)[0], 'not_checked'
        if 'trace' in resolved:
            inputs = [folder/resolved['trace']['file']]
    cpu = scenario.cpu_of(resolved) if profile == 'scenario' else None
    warnings = [*cpu_sharing.warnings(cpu), *([crowd.text()] if crowd else [])]
    unknown = not_given(profile, document, resolved, chosen) if named or piped else {}
    note = 'Not given, so these values were used: ' + ', '.join(f'{key}={json.dumps(value)}' for key, value in unknown.items()) if unknown else ''
    if piped:
        write_out(data)
        for line in filter(None, (note, *('Warning: ' + text for text in warnings))):
            print(line, file=sys.stderr)
        return None
    save(data, options.output, options.replace, inputs)
    hosts, path = sum(host['count'] for host in resolved['hosts']), str(options.output)
    text = [f'Wrote {path}: {vms} VMs, {hosts} hosts.', *([note] if note else []), *([cpu_sharing.sentence(cpu)] if cpu else []),
            *(crowd.lines('add --json to see all') if crowd else []),
            f'{placement_file.why_too_small(crowd.small)}. "lattora run" will not start. ' + CODES['INFEASIBLE'].fix if crowd and crowd.small else
            'Next: ' + shlex.join(['lattora', 'run', '--profile', profile, '--config', path, '--dry-run'])]
    path = str(options.output.absolute())
    return Answer('config', {'file': path, 'profile': profile, 'name': resolved['name'], 'vms': vms, 'hosts': hosts, 'config_sha256': hashlib.sha256(data).hexdigest(),
                             'feasible': possible, 'not_given': unknown, **cpu_sharing.answer(cpu), **(crowd.facts() if crowd else {})}, '\n'.join(text), warnings, next=[command('run', '--profile', profile, '--config', path, '--dry-run', '--json')])


def write_out(data):
    """The configuration for a pipe. If nobody reads it, end like any other program that writes to a closed pipe, without a word."""
    print(data.decode(), end='', flush=True)
    if isinstance(terminal.undelivered(), BrokenPipeError):
        raise SystemExit(128 + signal.SIGPIPE)


def feasible(entries, resolved, crowd=None):
    """Can all VMs be placed? Proven impossible work is a Failure. `crowd`: the hosts that the placement of the user overloads."""
    kinds = [entry['kind'] for entry in entries]
    if 'INFEASIBLE_PROVED' in kinds:
        raise Failure('INFEASIBLE', scenario.infeasible_text(resolved, entries[kinds.index('INFEASIBLE_PROVED')], bool(crowd)), field='hosts',
                      fix=' '.join((scenario.infeasible_fix(CODES['INFEASIBLE'].fix, resolved), *([crowd.text()] if crowd else []))), more=crowd and crowd.facts(), lines=crowd.lines('add --json to see all') if crowd else ())
    return 'not_checked' if not kinds else 'unknown' if 'UNPROVED' in kinds else 'yes'


def save(data, output, replace, inputs):
    """Write a new file, or put it in the place of the old one at once. The old file is never half written."""
    if not (replace and output.is_file()):
        file = output.open('xb')
        try:
            with file:
                made = os.fstat(file.fileno())
                file.write(data)
        except BaseException:
            # Half a file would only block the next try. But meanwhile another command can have put a whole one in its place.
            with suppress(FileNotFoundError):
                if os.path.samestat(made, output.lstat()):
                    output.unlink()
            raise
        return
    if any(output.samefile(path) for path in inputs):
        raise Failure('USAGE', f'{output} is an input of this command, so it is not replaced.')
    target = output.resolve()       # A link stays a link.
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.' + target.name[:50], delete=False) as file:
        try:
            file.write(data)
            file.flush()
            shutil.copymode(target, file.name)
            os.replace(file.name, target)
        except BaseException:
            os.unlink(file.name)
            raise


def inventory(arguments, parse):
    parser = scenario_inventory.parser()
    add_placement(parser)
    add_document_options(parser)
    options = parse(parser, arguments)
    # Without --json it writes what it always wrote, also VMs that cannot fit. With it, that is an error as in `run --json`.
    chosen = {('vms',), ('hosts',), *([('name',)] if options.name else [])}       # A row of a list is one VM or host, so its count is no guess.
    document, _ = scenario_inventory.build(options.vms, options.hosts, options.name or 'inventory', lambda found: use_placement(change(found, 'scenario', options.changes, chosen), options, chosen),
                                           _first(options.changes))
    return finish('scenario', document, options, chosen, [options.vms, options.hosts], check=options.json, named=options.json)
