"""Is runner.json of a finished tuning run still what the run wrote, and does it say what its files say?

Every command reads runner.json first, but only plan.json, selection.json and result.json are made again by the checker. So nothing of runner.json is
shown before two looks at it. `record_sha256` is the hash of all of its other entries, so a single changed value is noticed, also a time that no
other file has. And everything that follows from the checked files is compared with them, whatever the hash says.

What no file can show is only in the hash: times and memory (they were measured), where the run was started and with which source, and what it says
about earlier runs.
"""
import hashlib
import json
from pathlib import Path

from lattora_context import CodedError
import research_runner as shared
import scenario_runner as scenario
from stress_validator import load, require
import tuning_runner as tuning
import tuning_validator

SEAL = 'record_sha256'
MEASURED = 'wall_seconds', 'validation_wall_seconds', 'sampled_peak_rss_bytes'


def seal_of(metadata):
    return hashlib.sha256(json.dumps({key: value for key, value in metadata.items() if key != SEAL}, sort_keys=True).encode()).hexdigest()


def seal(metadata):
    """The last entry of a finished run."""
    metadata[SEAL] = seal_of(metadata)


def given(arguments, option):
    """The value of an option as the run has recorded it, or None."""
    return next((after if argument == option else argument.partition('=')[2] for argument, after in zip(arguments, [*arguments[1:], None]) if argument.partition('=')[0] == option), None)


def check(directory):
    """Raise ValueError unless runner.json is unchanged and follows from the other files of the run."""
    directory = Path(directory).resolve()
    data = load(directory/'runner.json')
    if Path(str(data.get('output_directory'))).resolve() != directory:
        raise CodedError('RUN_MOVED', f'This run was made in {shared.sanitize(data.get("output_directory"))} and then moved or copied.')
    require(data.get(SEAL) == seal_of(data), 'runner.json has changed since the end of the run')
    require(data.get('files') == {name: shared.sha256(directory/name) for name in tuning.FILES}, 'The plan, the choice or the result has changed')
    plan, selection = load(directory/tuning.PLAN), load(directory/tuning.SELECTION)
    runs, resolved, arguments = [*plan['sets'][tuning.TUNING]['runs'], *selection['runs']], scenario.resolve_config(plan['config']), data['arguments']
    digest, records = shared.sha256(directory/'tuning-request.json'), data['parts']
    require(len(records) == len(runs), 'runner.json has another number of runs than the plan and the choice')
    manifests = [load(only(directory/run['directory']/'artifacts')/'run.json') for run in runs]
    expected = {
        'profile': tuning.PHASE, 'config_sha256': digest, 'resolved_config': resolved, 'effective_config': scenario.effective(resolved, digest),
        'populations': [setting['population'] for setting in plan['settings']], 'planned_work': tuning.chosen_work(plan, selection), 'feasibility': [],
        'request_file': str(directory/'tuning-request.json'), 'time_limit_scope': tuning.TIME_LIMIT_SCOPE, 'artifact_sha256': shared.sha256(directory/f'{tuning.PHASE}.jar'),
        'artifact_revision': manifests[-1].get('git_revision'), 'artifact_dirty': manifests[-1].get('git_dirty'),
        'diagnostic': bool(data['source_dirty'] or data['skip_build'] or manifests[-1].get('git_dirty') is not False or manifests[-1].get('git_revision') != data['source_revision']),
        'skip_build': '--skip-build' in arguments,
        'production': {'phase': tuning.PHASE, 'validation': 'PASS', 'replay': tuning.replay_status(records)}}
    for name, value in expected.items():
        tuning_validator.agree(data.get(name), value, f'runner.json: {name}')
    for run, record in zip(runs, records):
        place = directory/run['directory']
        tuning_validator.agree({key: value for key, value in record.items() if key not in ('java_command', *MEASURED)}, {
            'phase': run['directory'].partition('/')[0], 'directory': run['directory'], 'cases': run['cases'], 'evaluations': run['evaluations'],
            'resolved_config': scenario.resolve_config(tuning.part_document(plan, run)), 'config_sha256': run['config_sha256'], 'validation': 'PASS',
            'run_directory': str(only(place/'artifacts')), 'replay': scenario.replay_status(place/'validation.log')}, f'runner.json: {run["directory"]}')
    execution, workers = data['execution'], data['execution']['workers']
    require(all(manifest.get('execution_workers') == workers for manifest in manifests), 'runner.json has another number of workers than the runs')
    heap = execution['shared_heap_mib'] * shared.MIB          # Java can count one part of it as not usable.
    require(all(.9 * heap <= manifest.get('max_heap_bytes', 0) <= heap for manifest in manifests), 'runner.json has another Java memory than the runs')
    require(given(arguments, '--heap-mib') in (None, str(execution['shared_heap_mib'])) and given(arguments, '--workers') in (None, str(execution['requested_workers'])),
            'runner.json has other settings than its command')
    require(given(arguments, '--populations') == (','.join(map(str, plan['populations'])) if plan['populations'] else None), 'The command in runner.json has other populations than the plan')
    for name in tuning_validator.EARLIER:
        tuning_validator.check_names(data, name)


def only(folder):
    found = list(folder.iterdir())
    require(len(found) == 1, f'{folder.parent.name} must have exactly one run')
    return found[0]
