"""Revalidate retained runs without changing their scientific evidence.

Campaign validation checks every required block and the retained JAR identity.
This is not authentication of the producer. --replay repeats every search of scenario, dynamic and tuning runs, whatever their size.
"""
import io
import math
import os
from contextlib import redirect_stderr
from pathlib import Path
import re
import sys

import research_runner as shared
import stress_runner as stress
import scenario_runner as scenario
import dynamic_runner as dynamic
import dynamic_validator
import tuning_record
import tuning_runner
import tuning_validator
from lattora_context import CodedError, error_code
from stress_validator import load, require

ROOT = Path(__file__).resolve().parents[1]
PROFILES = (*shared.FROZEN_PROFILES,'stress','scenario','dynamic','tuning')


def campaign_selection_error(metadata):
    """Explain unsupported selections before inspecting any scientific evidence."""
    if metadata.get('status')=='checked' or metadata.get('action')=='check':
        return 'This is a setup check; no experiment was run. Select a completed experiment.'
    action=metadata.get('action')
    if action=='validate':
        return 'This is a validation report. Select the original experiment directory it checked.'
    if action and action!='profile':
        return f'This is a {shared.sanitize(action)} action; select a completed experiment.'
    if metadata.get('profile') not in PROFILES:
        return 'This directory has no supported experiment profile.'
    if metadata.get('status')!='complete' or type(metadata.get('exit_code')) is not int or metadata['exit_code']!=0 or metadata.get('validation')!='PASS':
        return 'The experiment is incomplete or unsuccessful. Select a completed experiment; partial evidence is available in Details.'
    return None


def _inside(root, value):
    require(isinstance(value, (str, Path)) and bool(str(value).strip()), 'Missing evidence path')
    path = Path(value)
    if not path.is_absolute(): path = root/path
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        raise CodedError('RUN_MOVED', f'Evidence path outside selected directory: {path}; moved campaigns with stale paths must be restored')
    require(resolved.exists(), f'Missing evidence: {path}')
    return resolved


def _safe_tree(root):
    # No following links to unrelated directories, giant external files or devices.
    def failed(error): raise error
    for parent, directories, files in os.walk(root, followlinks=False, onerror=failed):
        for name in directories+files:
            path = Path(parent)/name
            require(not path.is_symlink(), f'Unsupported evidence symlink: {path}')
            require(path.is_file() or path.is_dir(), f'Unsupported evidence file: {path}')


def _kind(run):
    data = load(run/'run.json')
    if 'scenario_schema_version' in data:
        require(type(data['scenario_schema_version']) is int and data['scenario_schema_version'] in (scenario.SCENARIO_SCHEMA_VERSION,scenario.SHARED_CPU_SCHEMA_VERSION,scenario.OVERLOAD_SCHEMA_VERSION)
                and data.get('experiment_kind')=='static_scenario' and data.get('profile')=='scenario'
                and not {'schema_version','stress_schema_version'} & data.keys(), 'Unsupported scenario schema')
        kind = 'scenario'
    elif 'dynamic_schema_version' in data:
        require(type(data['dynamic_schema_version']) is int and data['dynamic_schema_version']==dynamic_validator.SCHEMA_VERSION
                and data.get('experiment_kind')=='dynamic' and data.get('protocol')==dynamic_validator.PROTOCOL
                and not {'schema_version','stress_schema_version'} & data.keys(), 'Unsupported dynamic schema')
        kind = 'dynamic'
    elif 'schema_version' in data:
        require(not {'stress_schema_version','scenario_schema_version','experiment_kind','experiment_phase'} & data.keys(), 'Mixed experiment schemas')
        require(type(data['schema_version']) is int and data['schema_version']==2, 'Unsupported research schema')
        require(isinstance(data.get('profile'),str) and data['profile'] in shared.FROZEN_PROFILES, 'Unsupported frozen profile')
        kind = 'statistics'
    else:
        require(type(data.get('stress_schema_version')) is int and data['stress_schema_version']==1
                and data.get('experiment_kind')=='static_stress' and data.get('profile')=='stress'
                and 'scenario_schema_version' not in data, 'Unsupported stress schema')
        kind = 'stress'
    if data.get('state')!='COMPLETE' or data.get('error') is not None: raise CodedError('RUN_NOT_COMPLETE', 'Run is not complete')
    return kind


def _stress_config(data):
    require(isinstance(data,dict), 'Missing stress effective config')
    for field in (*stress.FIELDS,'seed','heap_mib'):
        require(type(data.get(field)) is int, f'Invalid stress {field}')
    duration=data.get('time_limit')
    require(duration is None or type(duration) is int or
            (type(duration) is float and math.isfinite(duration) and duration.is_integer()), 'Invalid stress deadline')
    arguments=[]
    for field in (*stress.FIELDS,'seed','heap_mib'):
        arguments += ['--'+field.replace('_','-'),str(data[field])]
    arguments += ['--time-limit','none' if duration is None else str(int(duration))]
    try:
        with redirect_stderr(io.StringIO()): config=stress.parse_args(arguments)
    except SystemExit as error: raise ValueError('Invalid recorded stress configuration') from error
    require(stress.effective(config)==data, 'Unexpected recorded stress settings')
    return config


def _scenario_config(metadata,request):
    """Re-resolve the recorded scenario request through the Python configuration model."""
    resolved=metadata.get('resolved_config')
    require(isinstance(resolved,dict), 'Missing scenario resolved configuration')
    try:
        check=scenario.resolve_config(scenario.load_config(request))
    except scenario.ConfigError as error:
        raise ValueError(f'Invalid recorded scenario configuration: {error}') from error
    require(check==resolved, 'Recorded resolved configuration differs from the Python resolution')
    effective=metadata.get('effective_config')
    require(isinstance(effective,dict) and effective==scenario.effective(resolved,metadata.get('config_sha256')),
            'Recorded effective configuration differs from the Python resolution')
    require(metadata.get('feasibility')==scenario.feasibilities(resolved),
            'Recorded feasibility differs from the Python classification')
    return resolved


def _dynamic_config(metadata,request):
    """Re-resolve the recorded dynamic request and compare it with the campaign's record."""
    try: resolved=dynamic.model.read_config(request)
    except scenario.ConfigError as error:
        raise ValueError(f'Invalid recorded dynamic configuration: {error}') from error
    require(dynamic_validator.same(resolved,metadata.get('resolved_config')), 'Recorded resolved configuration differs from the Python resolution')
    return resolved


def _tuning_parts(root,metadata,digest):
    """The parts that a tuning run says it has. Whether these are the right ones is for tuning_validator."""
    records=metadata.get('parts')
    require(isinstance(records,list) and records and all(isinstance(record,dict) and record.get('validation')=='PASS' for record in records), 'Incomplete tuning campaign')
    require(shared.sha256(_inside(root,'tuning-request.json'))==metadata.get('config_sha256'), 'The configuration of the user has changed')
    tuning_record.check(root)
    targets=[]
    for record in records:
        parent=_inside(root,_inside(root,record.get('directory'))/'artifacts')
        run=scenario.completed_run(parent,digest,scenario.resolve_config(scenario.load_config(parent.parent/'scenario-request.json')),record.get('config_sha256'))
        require(_inside(root,record.get('run_directory'))==run, 'Campaign run path mismatch')
        require(_kind(run)=='scenario', 'Wrong scenario experiment schema')
        targets.append((run,'scenario'))
    return targets


@error_code('VALIDATION_FAILED')
def _inspect(directory):
    directory=Path(directory)
    require(directory.is_dir() and not directory.is_symlink(), 'Select a run or campaign directory, not a file or symlink')
    root=directory.resolve(); _safe_tree(root)
    has_run=(root/'run.json').exists(); has_runner=(root/'runner.json').exists()
    if not has_run and not has_runner and len(found:=list((root/'artifacts').glob('*/run.json')))==1:      # A part of a tuning run, for example tuning/N10T40.
        root=found[0].parent; has_run=True
    if has_run == has_runner: raise CodedError('RUN_NOT_FOUND', 'Select exactly one supported Java run or runner campaign')
    if has_run:
        require(set(root.rglob('run.json'))=={root/'run.json'}, 'Multiple unrelated runs in selected directory')
        return [(root,_kind(root))], None, None
    metadata=load(root/'runner.json')
    selection_error=campaign_selection_error(metadata)
    if selection_error:
        unfinished=metadata.get('action') in (None,'profile') and metadata.get('profile') in PROFILES and metadata.get('status')!='checked'
        raise CodedError('RUN_NOT_COMPLETE' if unfinished else 'NOT_SUPPORTED', selection_error)
    require(metadata.get('status')=='complete' and type(metadata.get('exit_code')) is int
            and metadata['exit_code']==0 and metadata.get('validation')=='PASS', 'Campaign is incomplete or unsuccessful')
    made=metadata.get('output_directory')
    if isinstance(made,str) and os.path.isabs(made) and Path(made).resolve()!=root: raise shared.moved(made)
    profile=metadata.get('profile')
    require(profile in PROFILES, 'Unsupported campaign profile')
    digest=metadata.get('artifact_sha256')
    require(isinstance(digest,str) and re.fullmatch('[0-9a-f]{64}',digest), 'Missing retained JAR hash')
    jar=_inside(root,profile+'.jar')
    require(shared.sha256(jar)==digest, 'Retained JAR hash mismatch')
    targets=[]
    if profile in shared.FROZEN_PROFILES:
        parent=_inside(root,profile)
        run=shared.completed_run(parent,digest,profile=profile,settings=metadata.get('settings'))
        require(_inside(root,metadata.get('run_directory'))==run, 'Campaign run path mismatch')
        require(_kind(run)=='statistics', 'Wrong frozen experiment schema')
        targets.append((run,'statistics'))
    elif profile in ('scenario','dynamic'):
        record=metadata.get('production')
        require(isinstance(record,dict) and record.get('phase')==profile and record.get('validation')=='PASS',
                f'Incomplete {profile} campaign block')
        require(metadata.get('calibration') is None, f'{profile.capitalize()} campaigns do not run calibration blocks')
        block=_inside(root,'production')
        require(_inside(root,record.get('directory'))==block, 'Campaign block path mismatch')
        parent=_inside(root,block/'artifacts')
        artifacts=[path for path in parent.iterdir()]
        require(len(artifacts)==1 and artifacts[0].is_dir() and not artifacts[0].is_symlink(),
                f'Expected exactly one new {profile} artifact')
        request=artifacts[0]/'config'/'requested.json'
        if profile=='scenario': run=scenario.completed_run(parent,digest,_scenario_config(metadata,request),metadata.get('config_sha256'),metadata.get('placement_sha256'))
        else: run=dynamic.completed_run(parent,digest,_dynamic_config(metadata,request),metadata.get('config_sha256'),metadata.get('trace_sha256'))
        require(_inside(root,record.get('run_directory'))==run, 'Campaign run path mismatch')
        require(_kind(run)==profile, f'Wrong {profile} experiment schema')
        targets.append((run,profile))
        require(_inside(root,metadata.get('run_directory'))==targets[-1][0], 'Production run path mismatch')
    elif profile=='tuning': targets=_tuning_parts(root,metadata,digest)
    else:
        config=_stress_config(metadata.get('effective_config'))
        pilots=stress.calibrations(config)
        records=metadata.get('calibration')
        require(isinstance(records,list) and len(records)==len(pilots), 'Missing or duplicate calibration blocks')
        blocks=[(c,'stress_calibration',f'calibration-{c.vms}',r) for c,r in zip(pilots,records)]
        blocks.append((config,'stress','production',metadata.get('production')))
        for config,phase,name,record in blocks:
            require(isinstance(record,dict) and record.get('phase')==phase and record.get('validation')=='PASS', 'Incomplete campaign block')
            require(record.get('effective_config')==stress.effective(config), 'Campaign block config mismatch')
            block=_inside(root,name)
            require(_inside(root,record.get('directory'))==block, 'Campaign block path mismatch')
            parent=_inside(root,block/'artifacts')
            run=stress.completed_run(parent,digest,config,phase)
            require(_inside(root,record.get('run_directory'))==run, 'Campaign run path mismatch')
            require(_kind(run)=='stress', 'Wrong stress experiment schema')
            targets.append((run,'stress'))
        require(_inside(root,metadata.get('run_directory'))==targets[-1][0], 'Production run path mismatch')
    # The user's trace can have any name.
    found={path for path in root.rglob('run.json') if not path.is_relative_to(root/shared.INPUT)}
    require(found=={p/'run.json' for p,_ in targets}, 'Multiple unrelated or unrecorded campaign runs')
    if profile=='tuning': targets.append((root,'tuning'))      # Last, because it is about all of them.
    return targets,jar,digest


def validation_targets(directory: Path) -> list[tuple[Path,str]]:
    """Route complete supported evidence; this alone does not validate its science."""
    return _inspect(directory)[0]


def validate_existing(directory: Path, control: shared.ProcessControl, log_root: Path, replay: bool = False) -> dict:
    root=Path(directory).resolve(); logs=Path(log_root).resolve()
    require(not logs.is_relative_to(root), 'Validation logs must be outside selected evidence')
    targets,jar,digest=_inspect(directory)
    if replay and not any(kind in ('scenario','dynamic') for _,kind in targets): raise CodedError('NOT_SUPPORTED', '--replay needs a scenario, dynamic or tuning run')
    limitations='Independent validators retain their documented evidence limits; this is not optimizer replay.'
    logs.mkdir(parents=True,exist_ok=True)
    parts=[]
    with error_code('VALIDATION_FAILED'):
        for index,(run,kind) in enumerate(targets,1):
            command=[sys.executable,'-B',str(ROOT/'scripts'/f'{kind}_validator.py'),str(run),*(['--without-parts'] if kind=='tuning' else ['--replay'] if replay else [])]
            log=logs/f'validation-{index}.log'
            code=control.run(command,log,'validation',cwd=ROOT)
            if code: raise shared.check_failure(f'Independent validation failed with exit {code}', code, log)
            if jar: require(shared.sha256(jar)==digest, 'Retained JAR changed during validation')
            if kind=='scenario': limitations=scenario.replay_status(log); parts.append({'replay':limitations})
            if kind=='tuning': limitations=tuning_runner.replay_status(parts)+'; '+scenario.replay_status(log,(tuning_validator.VALID_PREFIX,))
            if kind=='dynamic': limitations=scenario.replay_status(log,(dynamic_validator.VALID_PREFIX,))
        # Recheck completeness and binding after validators, without rewriting input.
        require(_inspect(directory)==(targets,jar,digest), 'Evidence changed during validation')
    return {'scope':'campaign' if jar else 'individual_run','kind':targets[-1][1],'validation':'PASS',
            'validated_runs':[str(path) for path,_ in targets],
            'artifact_binding':'retained JAR SHA-256 verified (identity, not authenticity)' if jar
                               else 'unavailable: individual run has no campaign-supplied retained JAR',
            'limitations':limitations}
