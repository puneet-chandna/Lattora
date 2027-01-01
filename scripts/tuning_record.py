"""Is runner.json of a finished tuning run still what the run wrote, and does it say what its files say?

Every command reads runner.json first, but only plan.json, selection.json and result.json are made again by the checker. So nothing of runner.json is
shown before two looks at it. `record_sha256` is the hash of all of its other entries, so a single changed value is noticed, also a time that no
other file has. And everything that follows from the checked files is compared with them, whatever the hash says.

What no file can show is only in the hash: times and memory (they were measured), where the run was started and with which source, and what it says
about earlier runs.

No honest run may break a rule here, so the runner asks before it says that a run is complete. A later version of Lattora reads older runs too: the
sentences of `planned_work` and `production` must stay as they are.
"""
import argparse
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
HEAP_STEP = 32 * shared.MIB         # Java rounds its largest memory up to whole regions. This is the largest one that G1 chooses by itself.
MEASURED = 'wall_seconds', 'validation_wall_seconds', 'sampled_peak_rss_bytes'


def seal_of(metadata):
    return hashlib.sha256(json.dumps({key: value for key, value in metadata.items() if key != SEAL}, sort_keys=True).encode()).hexdigest()


def seal(metadata):
    """Add the hash to the record of an ended run. `research_runner.save_metadata` does it for everybody who writes one."""
    metadata[SEAL] = seal_of(metadata)


class Reader(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(f'The command in runner.json is not valid: {message}')


def given(arguments):
    """The options of the recorded command that are compared, read as the runner reads them: 04 is 4."""
    reader = Reader(allow_abbrev=False, add_help=False)
    reader.add_argument('--heap-mib', type=shared.heap_value)
    reader.add_argument('--workers', type=shared.worker_value)
    reader.add_argument('--populations', type=tuning.population_list)
    reader.add_argument('--skip-build', action='store_true')
    return reader.parse_known_args(arguments)[0]


def unchanged(directory, data):
    """Raise ValueError unless this record of an ended run, and the plan, the choice and the result of a complete one, are as the run wrote them."""
    require(data.get(SEAL) == seal_of(data), 'runner.json has changed since the end of the run')
    if data['status'] == 'complete':
        require(data.get('files') == {name: shared.sha256(directory/name) for name in tuning.FILES}, 'The plan, the choice or the result has changed')


def check(directory, data=None):
    """Raise ValueError unless runner.json is unchanged and follows from the other files of the run. `data`: what will be in it, if the run has not ended yet."""
    try:
        _check(Path(directory).resolve(), data)
    except (KeyError, TypeError, AttributeError, IndexError) as error:
        raise ValueError(f'runner.json is damaged: {type(error).__name__}: {error}') from error


def check_before_the_end(directory, metadata):
    """The same check for a run that is about to say that it is complete."""
    data = json.loads(json.dumps({**metadata, 'status': 'complete'}))
    seal(data)
    check(directory, data)


def _check(directory, data):
    data = load(directory/'runner.json') if data is None else data
    if Path(str(data.get('output_directory'))).resolve() != directory:
        raise shared.moved(data.get('output_directory'))
    require(data['status'] == 'complete', 'The run is not complete')
    unchanged(directory, data)
    plan, selection = load(directory/tuning.PLAN), load(directory/tuning.SELECTION)
    runs, resolved, arguments = [*plan['sets'][tuning.TUNING]['runs'], *selection['runs']], scenario.resolve_config(plan['config']), given(data['arguments'])
    digest, records = shared.sha256(directory/'tuning-request.json'), data['parts']
    require(len(records) == len(runs), 'runner.json has another number of runs than the plan and the choice')
    manifests = [load(only(directory/run['directory']/'artifacts')/'run.json') for run in runs]
    expected = {
        'profile': tuning.PHASE, 'config_sha256': digest, 'resolved_config': resolved, 'effective_config': scenario.effective(resolved, digest),
        'populations': [setting['population'] for setting in plan['settings']], 'planned_work': tuning.chosen_work(plan, selection), 'feasibility': [],
        'request_file': str(directory/'tuning-request.json'), 'artifact_sha256': shared.sha256(directory/f'{tuning.PHASE}.jar'),
        'artifact_revision': manifests[-1].get('git_revision'), 'artifact_dirty': manifests[-1].get('git_dirty'),
        'diagnostic': bool(data['source_dirty'] or data['skip_build'] or manifests[-1].get('git_dirty') is not False or manifests[-1].get('git_revision') != data['source_revision']),
        'skip_build': arguments.skip_build,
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
    heap = execution['shared_heap_mib'] * shared.MIB          # Java can also count one part of it as not usable.
    require(all(.8 * heap <= manifest.get('max_heap_bytes', 0) <= heap + HEAP_STEP for manifest in manifests), 'runner.json has another Java memory than the runs')
    require(arguments.heap_mib in (None, execution['shared_heap_mib']) and arguments.workers in (None, execution['requested_workers']),
            'runner.json has other settings than its command')
    require(arguments.populations == plan['populations'], 'The command in runner.json has other populations than the plan')
    for name in tuning_validator.EARLIER:
        tuning_validator.check_names(data, name)


def only(folder):
    found = list(folder.iterdir())
    require(len(found) == 1, f'{folder.parent.name} must have exactly one run')
    return found[0]
