"""Finished and unfinished runs, read from their folders: which there are, what they do now and what they found.

Nothing here writes a file. A runner and its Java process hold the lock of the folder, and the system frees it when both have
ended. So a run without an end is `lost` if it was made on this computer and its runner is dead, also while Java goes on alone. Numbers come from cloudsim_results and dynamic_runner, never from a second
calculation.
"""
from argparse import Namespace
import ast
from collections import deque
import csv
from datetime import datetime, timezone
import fcntl
from itertools import groupby
import json
from operator import itemgetter
import os
from pathlib import Path
import platform
import re
import signal
import time

import algorithm_table
import cloudsim
from cloudsim_results import PROFILES, build_result_summary
import cpu_sharing
import dynamic_runner as dynamic
import lattora_context as context
from lattora_json import CODES, Failure, code_of, command, memory
import placement_file
import recorded_cloud
import report_stats
import research_runner as shared
import scenario_runner as scenario
import stress_runner as stress
import tuning_runner as tuning
import tuning_text

ENDED = {'complete': 'complete', 'failed': 'failed', 'timeout': 'time_limit', 'interrupted': 'cancelled'}
STATES = (*ENDED.values(), 'preparing', 'running', 'validating', 'lost', 'unknown')
WORKING = ('preparing', 'running', 'validating')
PARTS = ('console', 'engine', 'validation', 'build')
MAX_BYTES = 16 * 1024 ** 2
KINDS = {str: ('status', 'started_at', 'finished_at', 'host', 'validation', 'error', 'error_code', 'run_directory', 'build', 'config', 'config_file', 'request_file', 'config_sha256', 'trace_sha256', 'placement_sha256'),
         dict: ('resolved_config', 'effective_config', 'planned_work', 'execution', 'invocation', 'production', 'results'), list: ('arguments', 'changes', 'feasibility', 'populations', 'parts'), int: ('exit_code',)}
KIND = {name: kind for kind, names in KINDS.items() for name in names}       # What a runner writes into runner.json, for all that is read here.
SHOWN = 20
LOOK_RUNS, LOOK_SECONDS, LIKE_RUNS = 500, 1, 5       # Limits of the search for runs like a plan.
CAUTIONS = {'UNEQUAL_WORK': report_stats.REASONS['UNEQUAL_WORK'],
            'UNEQUAL_PROGRESS': report_stats.REASONS['UNEQUAL_PROGRESS'] + ' For one replication see work_done_difference_percent. In overall the '
                                'signs can cancel out, so see work_done_mean_absolute_difference_percent.',
            'PARTLY_EQUAL_WORK': 'The saving covers only the replications in which every VM ended the same way under both. The others have no saving.'}


# Finding runs

def folders(output_dir=None):
    """The folders that are searched: the given one, or the library and ./lattora-results."""
    if output_dir is not None:
        return [Path(output_dir).resolve()]
    library = context.get_context().results
    return list(dict.fromkeys(path.resolve() for path in (library, library/'stress', Path('lattora-results'))
                              if path.is_dir() or path == library))


def metadata(folder):
    """The runner.json of an experiment, or None for any other folder."""
    path = folder/'runner.json'
    try:
        if path.is_symlink() or context.regular(path).stat().st_size > MAX_BYTES:
            return None
        damaged = []
        data = json.loads(path.read_text(encoding='utf-8'), parse_constant=damaged.append)      # NaN and Infinity are no JSON.
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get('action') not in (None, 'profile') or not isinstance(data.get('profile'), str) or data['profile'] not in PROFILES or data.get('status') == 'checked':
        return None
    # Everybody who reads a run may rely on the kind of its parts. What has another one is left out, and the run counts as damaged.
    for name, value in [*data.items()]:
        if value is not None and name in KIND and (type(value) is not KIND[name] or name == 'arguments' and not all(isinstance(argument, str) for argument in value)):
            damaged.append(name)
            data[name] = 1 if name == 'exit_code' else None         # It has ended, so it is not lost.
    made = data.get('output_directory')
    return {**data, 'output_directory': str(folder), 'made_in': made if isinstance(made, str) else None, 'damaged': bool(damaged)}


def locked(folder, name='run.lock'):
    """Does a runner or its Java process hold the lock? None if there is no lock to look at. Only the runner itself holds `runner.lock`."""
    try:
        with context.regular(folder/name).open('rb') as file:
            fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except BlockingIOError:
        return True
    except OSError:
        return None


def read(folder):
    """The metadata of one run with its `state`, or None. `abandoned`: it is lost, but the process that its runner started still works.
    Everything is decided here, from one look at the locks, so that all parts of an answer agree."""
    data = metadata(folder)
    if data is None:
        return None
    if data.get('exit_code') is None:
        # In this order: a runner that ends normally frees run.lock first, so it never looks abandoned.
        dead, held = here(data) and locked(folder, 'runner.lock') is False, locked(folder)
        abandoned = bool(dead and held)
        if not held:
            data = metadata(folder) or data     # The runner may have finished between the two looks.
        if data.get('exit_code') is None:
            return {**data, 'state': 'lost' if abandoned or held is False and here(data) else working_state(data) if held else 'unknown', 'abandoned': abandoned}
    return {**data, 'state': ENDED.get(data.get('status'), 'failed')}


def working_state(data):
    status = str(data.get('status'))
    return ('validating' if status.endswith('validation') else 'running' if status.startswith('calibration')
            or status in ('production', *tuning.SETS, *shared.FROZEN_PROFILES) else 'preparing')


def every(output_dir=None):
    """All runs, newest first."""
    found = (read(path) for parent in folders(output_dir) if parent.is_dir() for path in parent.iterdir() if os.path.isdir(path) and not path.is_symlink())
    return sorted((data for data in found if data), key=lambda data: str(data.get('started_at')), reverse=True)


def here(data):
    """Was the run made on this computer? Its locks and process IDs say nothing on another one."""
    return data.get('host', platform.node()) == platform.node()


def works(data):
    """Can the run still give a result?"""
    return data['state'] in WORKING


def child(data):
    """The process that the runner of an abandoned run started, or None if that is not sure. It leads its own process group, and the
    system gives its number to no other process while that group exists."""
    try:
        pid = int((Path(data['output_directory'])/'run.lock').read_text())
        os.killpg(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def follow(data, limit):
    """Look at a run until it ends, its runner is dead or `limit` seconds are over."""
    folder, end = Path(data['output_directory']), time.monotonic() + limit
    while works(data) and (left := end - time.monotonic()) > 0:
        time.sleep(min(left, .5))
        data = read(folder)
        if data is None:
            raise Failure('RUN_NOT_FOUND', f'The folder {folder} is gone.')
    return data


def around(path):
    """The run that a folder is or belongs to, or None."""
    return next((data for folder in (path.resolve(), *path.resolve().parents) if (data := read(folder))), None)


def find(name, output_dir=None):
    """One run by its folder name, the last part of that name, `latest` or a path. A name is searched in `output_dir` first, if it is given."""
    path = Path(name)
    given = around(path) if os.path.isdir(path) else None      # Path.is_dir fails for a very long name before Python 3.14.
    if given and (output_dir is None or '/' in name):
        return given
    searched = folders(output_dir)
    if name == 'latest':
        found = every(output_dir)[:1]
    else:
        found = [data for parent in searched if parent.is_dir() for path in parent.iterdir()
                 if name in (path.name, path.name.rpartition('-')[2]) and (data := read(path))]
    if len(found) == 1:
        return found[0]
    if given:
        return given
    if found:
        raise Failure('RUN_AMBIGUOUS', 'These runs have this name: ' + ', '.join(data['output_directory'] for data in found))
    raise Failure('RUN_NOT_FOUND', f'There is no run at {name}.' if '/' in name else f'No run "{name}" in ' + ' or '.join(map(str, searched)) + '.', value=name)


# What a run is and does

def number(value):
    """Enough digits to calculate with; the CSV files have all of them."""
    return float(f'{value:.9g}') if isinstance(value, float) else value


def seconds(data):
    """From the start to the end, or until now while the run works."""
    try:
        start = datetime.fromisoformat(data['started_at'])
        end = datetime.fromisoformat(data['finished_at']) if data.get('finished_at') else datetime.now(timezone.utc) if data['state'] in WORKING else None
        took = end and round((end - start).total_seconds(), 1)
        return took if took is None or took >= 0 else None          # Somebody has set the clock back.
    except (KeyError, TypeError, ValueError):
        return None


def stress_name(preset, vms, hosts):
    """A stress run always has a preset, also if it has another size."""
    return preset if not vms or stress.PRESETS.get(preset) == (vms, hosts) else f'{vms} VMs, {hosts} hosts'


def name_of(data):
    arguments = data.get('arguments') or []
    preset = arguments[arguments.index('--preset') + 1] if '--preset' in arguments[:-1] and not data.get('changes') else None
    if data['profile'] == 'stress':
        size = data.get('effective_config') or {}
        return stress_name(preset, size.get('vms'), size.get('hosts'))
    return preset or (data.get('resolved_config') or {}).get('name')


def algorithms(data):
    resolved = data.get('resolved_config') or {}
    return resolved.get('replanners') or resolved.get('algorithms') or list(scenario.DEFAULT_ALGORITHMS)


def row(data):
    """One run in a list."""
    folder = Path(data['output_directory'])
    return {'id': folder.name, 'profile': data['profile'], 'name': name_of(data), 'state': data['state'], 'validation': data.get('validation'),
            'started_at': data.get('started_at'), 'algorithms': algorithms(data), 'directory': str(folder)}


def progress(data):
    """What a working run does now, read by the same functions as the progress lines of `lattora run`."""
    folder, status, profile = Path(data['output_directory']), str(data.get('status')), data['profile']
    now = {}
    stage = status.removesuffix('-validation')
    if profile == 'tuning':
        now = tuning.progress(folder, data)
    elif data['state'] == 'running' or stage == 'production':
        if profile == 'dynamic':
            now = dynamic.progress(folder/stage/'artifacts', data['planned_work'], None)
        elif profile == 'scenario':
            now = scenario.progress(folder/stage/'artifacts', data['resolved_config'], None)
        elif profile == 'stress':
            config = Namespace(**data['effective_config'])
            if stage != 'production':       # A calibration is a small run with four cases.
                config.replications = 1
            now = stress.progress(folder/stage/'artifacts', config, None, stress.estimate(config, []))
        else:
            now = shared.read_progress(folder/profile, profile=profile)
    signs = [path.stat().st_mtime for path in (folder/'runner.json', folder/'console.log') if path.is_file()]
    return {'stage': status, 'done': now.get('done'), 'total': now.get('total'), 'detail': now.get('detail'),
            'elapsed_s': seconds(data), 'last_sign_of_life_s': round(max(0, time.time() - max(signs)), 1)}


def workload(data):
    """The size of the experiment."""
    plan, config = data.get('planned_work') or {}, data.get('effective_config') or {}
    resolved = data.get('resolved_config') or {}
    if data['profile'] == 'stress':
        return {'vms': config['vms'], 'hosts': config['hosts'], 'replications': config['replications'], 'master_seed': config['seed']}
    if resolved:
        return {'vms': plan['vms'] if data['profile'] == 'dynamic' else scenario.vm_count(resolved), 'hosts': sum(host['count'] for host in resolved['hosts']),
                'replications': resolved['replications'], 'master_seed': resolved['master_seed'], 'unused_hosts': resolved['unused_hosts']}
    config = (data.get('invocation') or {}).get('effective_config') or {}
    return {'scenarios': str(config.get('scenarios', '')).split(','), 'replications': int(config.get('replications', 0)),
            'master_seed': int(config.get('master.seed', 0)), 'evaluations_per_search': int(config.get('evaluation.budget', 0))}


def repeat(data):
    """(the command that runs the same experiment again, None) or (None, why there is none)."""
    try:
        return again(data)
    except (AttributeError, LookupError, OSError, RecursionError, StopIteration, TypeError, ValueError):
        return None, 'A part of its record is missing or damaged.'


def again(data):
    kept = []
    arguments = iter(data.get('arguments') or [])
    for argument in arguments:
        if argument == '--config' or argument == '--preset' and data['profile'] in cloudsim.RUNNERS:
            same, why = same_input(data, argument, next(arguments))
            if why:
                return None, why
            kept += same
        elif argument == '--placement':     # The copy that the run kept is there already.
            next(arguments)
        elif argument != '--plain':
            kept.append(argument)
    return command('run', '--profile', data['profile'], *kept, '--json'), None


def likeness(data):
    """What two runs must have in common to need about the same time."""
    settings, names = data.get('effective_config'), (*stress.FIELDS, 'seed') if data['profile'] == 'stress' else ()
    if data['profile'] in shared.FROZEN_PROFILES:
        settings, names = (data.get('invocation') or {}).get('effective_config'), ('master.seed', 'log.level')
    execution = data.get('execution') or {}
    return (data['profile'], execution.get('workers'), execution.get('shared_heap_mib'), data.get('config_sha256'), data.get('trace_sha256'), data.get('placement_sha256'),
            data.get('populations'), [(settings or {}).get(name) for name in names])


def earlier(plan, output_dir):
    """The seconds of the newest finished runs on this computer that are like this plan. It looks at a limited number of runs, for a
    limited time that also counts the listing of the folders, so that a large library costs nothing. A run that also had to build Lattora says nothing about the next one."""
    found, end, digest = [], time.monotonic() + LOOK_SECONDS, plan['config_sha256']
    places = dict.fromkeys((*folders(), *folders(output_dir)))
    names = []
    for parent in filter(os.path.isdir, places):
        try:
            with os.scandir(parent) as entries:
                for entry in entries:
                    if time.monotonic() > end:
                        return found
                    if entry.name.startswith(plan['profile'] + '-'):
                        names.append(entry.path)
        except OSError:     # Somebody else's folder. The estimate is not worth a failed plan.
            continue
    for folder in map(Path, sorted(names, key=os.path.basename, reverse=True)[:LOOK_RUNS]):
        if len(found) == LIKE_RUNS or time.monotonic() > end:
            break
        try:
            with context.regular(folder/'runner.json').open('rb') as file:
                if digest and digest.encode() not in file.read(MAX_BYTES):       # Faster than to read all of it as JSON.
                    continue
        except OSError:
            continue
        data = read(folder)
        if data and data['state'] == 'complete' and here(data) and data.get('build') != 'VERIFIED' and likeness(data) == likeness(plan) and (took := seconds(data)):
            found.append(took)
    return found


def same_input(data, option, value):
    """([option, value, ...] that gives the recorded input, None) or (None, why there is none)."""
    if data['profile'] in shared.FROZEN_PROFILES:
        recorded = (data.get('invocation') or {}).get('effective_config') or {}
        for path in filter(None, (value, data.get('request_file'))):
            try:
                found = cloudsim.read_frozen_config(Path(path))
            except (OSError, ValueError):
                continue
            if all(recorded.get(key) == found[key] for key in found):
                return [option, path], None
        return None, f'{value} is gone or has changed. The run used ' + ' and '.join(f'{key}={recorded.get(key)}' for key in ('master.seed', 'log.level')) + '.'

    def same(path, digest):
        try:
            return path.is_file() and shared.sha256(path) == digest
        except OSError:
            return False
    presets = cloudsim.RUNNERS[data['profile']]
    if option == '--preset' and value in presets.PRESETS and scenario.request_digest(presets.preset_config(value)) == data.get('config_sha256') and (
            'trace' not in presets.PRESETS[value] or shared.sha256(dynamic.RECORDED_PATH) == data.get('trace_sha256')):
        return [option, value], None
    resolved, run = data.get('resolved_config') or {}, data.get('run_directory')
    file, digest = (resolved.get('trace') or {}).get('file'), data.get('trace_sha256')
    placement = []
    if 'placement' in resolved:
        # Always the copy that was checked: the user's own file can change at any time. If the engine made none, there is the one that it got.
        request = data.get('request_file')
        for path in filter(None, (run and Path(run)/'config/placement.csv', request and Path(request).with_name(Path(resolved['placement']['file']).name))):
            try:
                if placement_file.kept_digest(path) == data.get('placement_sha256'):
                    placement = ['--placement', str(path)]
                    break
            except OSError:
                continue
        else:
            return None, 'The copy of the placement that the run kept is gone or has changed.'
    # First the user's own file. In older versions that is `request_file`, now it is the copy that the engine got.
    # What the engine keeps cannot be used with a trace, because that file is in another folder.
    for path in map(Path, filter(None, (data.get('config_file'), data.get('request_file') or value, run and not file and Path(run)/'config/requested.json'))):
        if same(path, data.get('config_sha256')) and (not file or same(path.parent/file, digest)):
            return ['--config', str(path), *placement], None
    return None, 'The configuration or its list of VMs is gone or has changed.' + (f' The run kept what it used in {run}/config and {run}/traces.' if run and file else '')


# What a run found

def replayed(profile, text):
    """Did the check repeat every search? `text` is what the validator said. `none`: the checks of other profiles never search again."""
    if profile not in ('scenario', 'dynamic', 'tuning') or not text:
        return 'none'
    open_rounds = re.search(r'(\d+) only checked', text)
    return 'full' if text.startswith(('REPLAYED', 'CHECKED: this run contains no search')) or (
        text.startswith('REPEATED') and not (open_rounds and int(open_rounds[1])) and 'following some recorded plans' not in text) else 'partial'


def cpu_of(data, resolved=None):
    """How the VMs of a scenario run share the CPU. `resolved`: its checked configuration. Without it, a finished run is asked for the one that its
    engine recorded, because the one in runner.json has no hash."""
    if data.get('profile') not in ('scenario', 'tuning'):
        return None
    if resolved is None:
        resolved = recorded_config(data) if data['profile'] == 'scenario' and data.get('state') == 'complete' and data.get('run_directory') else data.get('resolved_config')
    return scenario.cpu_of(resolved or {})


def claims(data, pairs=(), overall=(), unplaced=False, resolved=None, crowded=False):
    """What may be said about a run. It travels with the numbers. `unplaced`: an algorithm found no placement for some workload.
    `crowded`: what `placement_file.called` says if Given has no numbers."""
    if data['state'] != 'complete' or data.get('validation') != 'PASS':
        return {'kind': 'none', 'validation': data.get('validation'), 'replay': 'none', 'say': ['This run is not valid evidence.'],
                'do_not_say': ['Any number of this run as a result']}
    diagnostic, replay = bool(data.get('diagnostic')), replayed(data['profile'], (data.get('production') or {}).get('replay'))
    research = data['profile'] == 'research' and not diagnostic
    say = ['In this simulation, for these VMs, hosts and settings']
    forbidden = ['This saves energy in a real datacenter']
    if diagnostic:
        say.append('With every number: this is only a diagnostic run (--skip-build or changed source)')
        if data['profile'] == 'research':
            forbidden.append('Its CLAIM and NO_CLAIM decisions, because the run is only diagnostic')
    if research:
        say.append('The recorded decisions: CLAIM or NO_CLAIM')
        forbidden.append('Any claim or test beyond the recorded decisions')
    elif data['profile'] == 'tuning':
        say.append('The recommendation and the decision of each comparison: LOWER or HIGHER with its interval, NO_CLAIM as "not reliably better"')
        forbidden += ['This is the best possible setting, or it is best for other workloads', 'NO_CLAIM means that both are equal',
                      'A number of the choice (candidates) as a result: the choice was made with these numbers, so they look too good']
        if data.get('tested_before'):
            say.append('With the recommendation: another tuning run has tested on the same workloads before, so the test is not new')
        if data.get('not_checked'):
            say.append('With the recommendation: ' + ' '.join(tuning_text.not_known(data['not_checked'])))
        if data.get('same_experiment_as'):
            say.append(f'This is the same experiment as {data["same_experiment_as"][0]}: the same plan and the same engine')
            forbidden.append('Two runs agree, so it is surer: a repeated experiment is no second proof')
    else:
        forbidden.append('One algorithm is better in general, or a difference is significant')
    if replay != 'full':
        say.append('The rows were checked; not every search was repeated')
        forbidden.append('Every search was repeated')
    if unplaced:
        say.append('How many workloads each algorithm could not place')
        forbidden.append('A difference between the means of algorithms that did not place the same workloads')
    if algorithm_table.GIVEN in ((resolved or data.get('resolved_config') or {}).get('algorithms') or ()):
        forbidden.append('Given is faster or needs less effort than an algorithm: it was made before the run, and nobody measured how')
    if crowded:
        say.append('Which hosts Given overloads and by how much. What the VMs get and how much longer their work takes only with: if all VMs of a host slow down equally' if crowded == 'overloaded' else
                   'Which hosts are at their limit with Given only through the rounding, and what their VMs really need')
        forbidden.append('Watts, energy or a saving of Given, or that it is better or worse in them: ' + ('an overloaded host would look cheaper than it is' if crowded == 'overloaded' else 'it was not simulated'))
    if cpu := cpu_of(data, resolved):
        say.append(f'With every watt and joule: {cpu_sharing.sentence(cpu)}')
        forbidden.append('Real VMs stay as fast with this placement: nobody simulated how they wait for a core')
    if any(pair['saving_kj'] is None for pair in pairs):
        say.append('Where saving_kj is null the work differs, so there is no saving')
    say += [f'The overall saving of {pair["algorithm"]} only with: in {pair["replications_with_same_outcome"]} of {pair["replications"]} replications'
            for pair in overall if 'PARTLY_EQUAL_WORK' in pair['cautions']]
    if any('UNEQUAL_PROGRESS' in pair['cautions'] for pair in (*pairs, *overall)):
        say.append('With UNEQUAL_PROGRESS: name the saving only together with work_done_difference_percent, in overall with '
                   'work_done_mean_absolute_difference_percent')
    return {'kind': 'research' if research else 'tuning' if data['profile'] == 'tuning' else 'descriptive', 'validation': 'PASS', 'replay': replay, 'say': say, 'do_not_say': forbidden}


def damaged(data, error=None):
    """The Failure of a run whose record cannot be read as Lattora wrote it. Nothing of it is shown as a result."""
    return Failure('VALIDATION_FAILED', 'A part of its record is missing or damaged' + (f' ({type(error).__name__}: {shared.sanitize(error)[:200]})' if error else ' in runner.json') + '.', run=Path(data['output_directory']).name)


def moved(data):
    """The Failure of a finished run that is no longer where it was made, or None. Its record names the files of its parts, and they are not here."""
    folder, parts = Path(data['output_directory']), data.get('parts') or ()
    inner = data.get('run_directory') or (data['profile'] == 'tuning' and parts and isinstance(parts[0], dict) and parts[0].get('run_directory')) or folder
    if Path(inner).resolve().is_relative_to(folder.resolve()):
        return None
    return Failure('RUN_MOVED', str(shared.moved(data.get('made_in') or inner)), run=folder.name)


def result(data, shown=SHOWN):
    """Everything about one run, with so many comparisons. A finished run without checked numbers is a Failure, never a result."""
    run = {**row(data), 'exit_code': data.get('exit_code'), 'elapsed_s': seconds(data)}
    del run['algorithms']
    found = {'run': run, 'workload': workload(data)}
    if data['state'] != 'complete':
        found['workload'].update(cpu_sharing.facts(cpu_of(data)))
        return {**found, 'claims': claims(data)}
    if data.get('damaged'):
        raise damaged(data)
    if failure := moved(data):
        raise failure
    summary = build_result_summary(data)
    if summary['error'] or not summary['algorithms']:
        raise Failure('VALIDATION_FAILED', summary['error'] or 'The run has no checked result.', run=run['id'])
    if data['profile'] == 'dynamic':
        return {**found, **dynamic_result(data, shown)}
    if data['profile'] == 'tuning':
        return {**found, **tuning_result(data, summary)}
    found['workload'].update(cpu_sharing.facts(cpu_of(data)))
    found.update(cpu_sharing.answer(cpu_of(data)))
    cases = found['workload']['replications'] if data['profile'] in ('scenario', 'stress') else None
    crowded = [algorithm_table.GIVEN] if 'overloaded_hosts' in summary.get('your_placement', {}) else []
    found['algorithms'] = [{'name': entry['algorithm'], 'workload': entry['scenario'], 'cases': entry['cases'],
                            'without_placement': cases - entry['cases'] if cases and entry['algorithm'] not in crowded else 0, **({'overloaded_cases': cases} if entry['algorithm'] in crowded else {}),
                            'energy_kj_mean': number(entry['energy_j'] and entry['energy_j'] / 1000),
                            'sla_percent': number(entry['sla'] and 100 * entry['sla']), 'time_ms_mean': number(entry['runtime_ms'])}
                           for entry in summary['algorithms']]
    if data['profile'] == 'research':
        found['decisions'] = decisions(data)
    if data['profile'] == 'scenario':
        used = hosts_in_use(data)
        for entry in found['algorithms']:
            entry['hosts_in_use'] = used.get(entry['name'])
        if 'your_placement' in summary:
            found['your_placement'] = summary['your_placement']
    return {**found, 'notes': summary['notes'], 'claims': claims(data, unplaced=any(entry['without_placement'] for entry in found['algorithms']), crowded=crowded and placement_file.called(summary['your_placement']))}


def diagnostic_warnings(data, resolved=None):
    """What limits the worth of every number of this run."""
    return [*(['Made with --skip-build or from changed source: not clean evidence.'] if data.get('diagnostic') else []),
            *cpu_sharing.warnings(cpu_of(data, resolved))]


def unchanged(data, *names):
    """Compare files of a run with the hashes that it recorded. Only regular files are opened: a pipe would block."""
    run = Path(data['run_directory'])
    hashes = json.loads((run/'run.json').read_text(encoding='utf-8'))['files']
    for name in names:
        if not (run/name).is_file() or shared.sha256(run/name) != hashes.get(name):
            raise Failure('VALIDATION_FAILED', 'Result evidence is missing or changed: ' + name, run=Path(data['output_directory']).name)


def recorded_config(data):
    """The resolved configuration that the engine wrote. The one in runner.json has no hash."""
    unchanged(data, 'config/resolved.json')
    return json.loads((Path(data['run_directory'])/'config/resolved.json').read_text(encoding='utf-8'))


def scenario_cases(data, status='RUN_OK'):
    """The rows of the cases of a scenario run that have a placement, in the order of the run. `OVERLOADED`: that of the user, on hosts with too little CPU."""
    unchanged(data, 'raw/cases.csv')
    with (Path(data['run_directory'])/'raw/cases.csv').open(encoding='utf-8', newline='') as file:
        return [case for case in csv.DictReader(file) if case['status'] == status]


def placement_options(data):
    """The options with which `lattora placement` can show something of this finished run, or None. If the VMs are drawn, it shows
    replication 0, so a run that placed nothing there needs another one."""
    placed = {int(case['replication']) for case in scenario_cases(data)} if data['profile'] == 'scenario' else ()
    if not placed:
        return [] if data['profile'] == 'scenario' and scenario_cases(data, 'OVERLOADED') else None
    return [] if 0 in placed or scenario.is_listed(recorded_config(data)) else ['--replication', min(placed)]


def placements(run):
    """((replication, algorithm), the host of each VM in the order of their ids) for every case of a scenario run that has a placement."""
    with (run/'raw/placements.csv').open(encoding='utf-8', newline='') as file:
        for (replication, algorithm), rows in groupby(csv.DictReader(file), itemgetter('replication', 'algorithm')):
            yield (int(replication), algorithm), [int(row['host_id']) for row in rows]


def hosts_in_use(data):
    """{algorithm: the fewest and the most hosts with a VM in its replications}, without algorithms that placed nothing."""
    unchanged(data, 'raw/placements.csv')
    found = {}
    for (_, algorithm), hosts in placements(Path(data['run_directory'])):
        found.setdefault(algorithm, []).append(len(set(hosts)))
    return {algorithm: {'min': min(counts), 'max': max(counts)} for algorithm, counts in found.items()}


def decisions(data):
    """The recorded decisions of the frozen analysis; build_result_summary has just checked them."""
    with (Path(data['run_directory'])/'analysis/pairwise_primary.csv').open(encoding='utf-8', newline='') as file:
        return [{'scenario': line['scenario'], 'baseline': line['baseline'], 'claim': line['claim'], 'decision': line['decision'],
                 'p_holm': number(float(line['p_holm']))} for line in csv.DictReader(file)]


def dynamic_result(data, shown):
    run = Path(data['run_directory'])
    unchanged(data, 'raw/vms.csv', 'raw/moves.csv')
    most = dynamic.most_hosts(run, data['resolved_config']['horizon_ms'])
    with (run/'raw/cases.csv').open(encoding='utf-8', newline='') as file:
        total, each = dynamic.comparison_facts(list(csv.DictReader(file)), dynamic.vm_outcomes(run/'raw/vms.csv'))
    rows = []
    for entry in data['results']['totals']:
        vms = entry['finished'] + entry['rejected'] + entry['unfinished']
        rows.append({'name': entry['replanner'], 'energy_kj_total': number(entry['energy_mj'] / 1e6),
                     **{key: entry[key] for key in ('finished', 'rejected', 'unfinished')},
                     'sla_percent': {'min': number(100 * entry['violations'] / vms), 'max': number(100 * (entry['violations'] + entry['undecided']) / vms)},
                     'moves': entry['moves_done'], 'boots': entry['boots'], 'most_hosts_in_use': most[entry['replanner']]})
    for pair in total:
        savings = [entry['saving_kj'] for entry in each if entry['algorithm'] == pair['algorithm'] and entry['saving_kj'] is not None]
        pair.update(replications_with_less_energy=sum(saving > 0 for saving in savings), replications_with_more_energy=sum(saving < 0 for saving in savings))
    total, shown = ([{key: number(value) for key, value in pair.items()} for pair in pairs] for pairs in (total, each[:shown]))
    named = {name for pair in (*total, *each) for name in pair['cautions']}
    return {'algorithms': rows, 'totals_are_over_replications': data['resolved_config']['replications'], 'overall': total, 'comparisons': shown,
            'comparisons_total': len(each), 'cautions': {name: text for name, text in CAUTIONS.items() if name in named}, **real_vms(data, total, most), 'claims': claims(data, each, total)}


def real_vms(data, total, most):
    """The answer of a run with the VMs of `recorded-cloud`. Every other run has none."""
    if data['resolved_config']['replications'] != 1 or 'trace' not in data['resolved_config']:
        return {}
    unchanged(data, 'raw/cases.csv', 'raw/hosts.csv', 'traces/replication-0.csv')
    found = recorded_cloud.facts(data['run_directory'], data['resolved_config'], total, most)
    return {'recorded_cloud': recorded_cloud.told(found)} if found else {}


def tuning_result(data, summary):
    """The answer of a tuning run, and the numbers behind it."""
    plan, selection, tested, answer = (summary['tuning'][name] for name in ('plan', 'selection', 'result', 'answer'))
    rounded = lambda row: {key: number(value) for key, value in row.items() if key != 'caution'}
    return {'answer': answer, 'use': tested['use'], 'comparisons': [rounded(row) for row in tested['comparisons']], 'methods': [rounded(row) for row in tested['methods']],
            'choice': {'settings': [{**row, 'candidates': [rounded(entry) for entry in row['candidates']]} for row in selection['settings']],
                       'best_tuned': selection['best_tuned']['algorithm'], 'best_rule': selection['best_rule']['algorithm']},
            'evaluations': tested['evaluations'], 'parts': [{'directory': part['directory'], 'cases': part['cases'], 'run_directory': part['run_directory']} for part in data['parts']],
            **cpu_sharing.answer(cpu_of(data)), 'notes': summary['notes'], 'claims': claims(data)}


def files(data):
    """Where to read more. Tables are relative to the run directory."""
    folder, run = Path(data['output_directory']), data.get('run_directory')
    tables = sorted(path.relative_to(run).as_posix() for path in Path(run).rglob('*.csv')) if run and Path(run).is_dir() else []
    written = {name.partition('.')[0]: str(folder/name) for name in tuning.FILES if (folder/name).is_file()} if data['profile'] == 'tuning' else {}
    return {'log': str(folder/'console.log'), 'run_directory': run, 'tables': tables[:SHOWN], **written}


# Why a run failed

def problem(data):
    """The Failure of a run that ended badly or never ended; None for a complete run."""
    try:
        return reason(data)
    except (ArithmeticError, AttributeError, LookupError, RecursionError, TypeError, ValueError) as error:
        return damaged(data, error)


def reason(data):
    state, text = data['state'], str(data.get('error') or '')
    folder = data.get('output_directory') if data.get('profile') else None      # A run that could not start has none, and a check is no run.
    name = folder and Path(folder).name
    if state == 'complete':
        return None
    if data.get('abandoned'):
        pid = child(data)
        return Failure('RUN_LOST', f'The runner died during "{data.get("status")}", but {f"process {pid}" if pid else "a process"} that it started '
                       'still works. This run can never give a result.', run=name,
                       fix='Wait until that process has ended' + (f', or end it: if "ps -ww -o command= -p {pid}" names this run, use "kill {pid}"' if pid else '')
                       + '. ' + CODES['RUN_LOST'].fix)
    if state in WORKING or state == 'unknown':
        return Failure('RUN_NOT_COMPLETE', 'The run still works.' if state in WORKING else
                       'The run has no end. An older version or another computer made it, so this computer cannot tell if it still works.',
                       fix=None if state in WORKING else 'Look on the computer that made it, or start the experiment again with the command of "lattora results show RUN".',
                       run=name)
    if state == 'lost':
        full = shared.disk_is_full(folder)
        return Failure('RUN_LOST', f'The runner ended during "{data.get("status")}" and could not record why. '
                       + ('The disk is full now, so that is probably the reason.' if full else 'It was killed, or the disk was full.'), run=name,
                       fix='Free some space first. ' + CODES['RUN_LOST'].fix if full else None)
    if state == 'time_limit':
        return Failure('TIME_LIMIT', text, run=name)
    if state == 'cancelled':
        number = data['exit_code'] - 128
        return Failure('CANCELLED', 'The run was stopped by ' + ('"lattora cancel" or Ctrl+C.' if number == signal.SIGINT else f'the signal {signal.Signals(number).name}.'),
                       run=name, exit=data['exit_code'])
    if not text and name and (data.get('damaged') or data.get('status') not in ENDED):
        return damaged(data)
    code, more = data.get('error_code'), {}
    if code not in CODES:       # An older version records no code, and a newer one may have others.
        code = code_of(text)
    elif code == 'ENGINE_FAILED' and code_of(text) == 'DISK_LOW':
        code = 'DISK_LOW'       # The engine noticed the full disk before the runner recorded it.
    if code == 'INFEASIBLE':
        proof = next((entry for entry in data.get('feasibility') or [] if entry['kind'] == 'INFEASIBLE_PROVED'), None)
        resolved = data['profile'] == 'scenario' and data.get('resolved_config')
        more = {'field': 'hosts', 'fix': ' '.join(filter(None, (scenario.infeasible_fix(CODES[code].fix, resolved), data.get('your_placement'))))}
        if proof:
            said = scenario.infeasible_text(resolved, proof) if resolved else ''
            text = said if placement_file.ROUNDED in said else proof['reason']
    if code == 'MEMORY_LOW':
        more = memory(text)
    if code == 'ENGINE_FAILED' and re.search(r'OutOfMemoryError|failed with exit 3\b', text):       # Java ends with 3 only then.
        single = (data.get('execution') or {}).get('workers', 1) == 1       # More workers share the memory, and more memory gives more workers.
        more = {'fix': f'Java needed more memory than it may use. Use a larger --heap-mib{"" if single else " together with --workers 1"}, or a smaller run.'}
    return Failure(code, text.partition('; retained: ')[0], run=name, exit=data['exit_code'], **more)


def short(line):
    """A progress line without the data that a program printed into it: "[stage] {'detail': 'text', ...}" is "[stage] text"."""
    stage, _, facts = line.partition('] ')
    try:
        return f'{stage}] {ast.literal_eval(facts)["detail"]}' if facts.startswith('{') else line
    except (KeyError, SyntaxError, TypeError, ValueError):
        return line


def logs(data, part):
    """The logs of one part of a run, oldest first: a stress run has one for each calibration, too."""
    names = {'console': ['console.log'], 'engine': ['java.log', data['profile'] + '.log'], 'validation': ['validation.log'],
             'build': ['python-tests.log', 'build.log', 'maven-version.log']}[part]
    folder = Path(data['output_directory'])
    found = [path for name in names for path in folder.rglob(name) if path.is_file() and not path.is_relative_to(folder/shared.INPUT)]
    return sorted(found, key=lambda path: path.stat().st_mtime)


def last_lines(path, limit):
    """(the last useful lines, how many there are). Repeated progress lines count once."""
    useful, last, total = deque(maxlen=limit), None, 0
    with path.open(encoding='utf-8', errors='replace') as file:
        for line in filter(str.strip, file):
            shape = re.sub(r'\d+', '', line)
            if shape == last:
                useful.pop()
            else:
                total += 1
            useful.append(line)
            last = shape
    return [shared.sanitize(short(line.rstrip()))[:300] for line in useful], total


def log(data, code=None, limit=SHOWN, part=None):
    """(part, file, its last useful lines, how many there are): the given part, or that of the step that failed or works now."""
    has_text = lambda path: path.stat().st_size > 0
    if part:
        path = next(filter(has_text, reversed(logs(data, part))), None)
        return (part, str(path), *last_lines(path, limit)) if path else (part, None, [], 0)
    part = {'VALIDATION_FAILED': 'validation', 'BUILD_FAILED': 'build', 'ENGINE_FAILED': 'engine', 'INFEASIBLE': 'engine'}.get(code) or (
        'build' if data['state'] in WORKING and data.get('status') == 'build' else {'running': 'engine', 'validating': 'validation'}.get(data['state'], 'console'))
    found = logs(data, part)
    if data['state'] in WORKING:        # Text of an earlier step says nothing about this one.
        found = found[-1:]
    return log(data, limit=limit, part=part if any(map(has_text, found)) else 'console')
