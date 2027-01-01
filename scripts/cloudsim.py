#!/usr/bin/env python3
"""Run one experiment. A second program checks its result."""
import argparse
import lattora_context
import lattora_terminal
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import cloudsim_runtime

import research_runner as shared
import stress_runner as stress
import scenario_runner as scenario
import dynamic_runner as dynamic
import tuning_earlier
import tuning_runner as tuning
import tuning_text
import lattora_config
import statistics_validator

ROOT = Path(__file__).resolve().parents[1]
FROZEN_SETTINGS = {'smoke': (10, 4, 1, 'Micro'),
                   'explore': (20, 20, 5, 'Micro,Small'),
                   'research': (30, 40, 30, 'Micro,Small,Medium')}
STRESS_FLAGS = ('preset', *stress.FIELDS, 'seed', 'time_limit')
# Flags the scenario and dynamic profiles also accept: bundled configurations and the shared deadline.
SCENARIO_SHARED_FLAGS = ('preset', 'time_limit')
CONFIGURED = lattora_config.CONFIGURED
# A tuning run reads a scenario, so it has no presets and no schema of its own.
RUNNERS = {**CONFIGURED, tuning.PHASE: tuning}
SPACE = ' \t\f'


def _decode_property(text):
    result = []
    i = 0
    while i < len(text):
        char = text[i]; i += 1
        if char == '\\':
            if i == len(text): break
            char = text[i]; i += 1
            if char == 'u':
                digits = text[i:i+4]
                if len(digits) != 4 or not re.fullmatch('[0-9a-fA-F]{4}', digits):
                    raise ValueError('Malformed Unicode escape in config')
                char = chr(int(digits, 16)); i += 4
            else: char = {'t': '\t', 'n': '\n', 'r': '\r', 'f': '\f'}.get(char, char)
        result.append(char)
    return ''.join(result)


def _properties(text):
    """Properties.load(Reader) grammar; no INI interpolation or whitespace trimming."""
    logical = ''
    continuing = False
    lines = []
    natural_lines = re.split(r'\r\n|\r|\n', text)
    for index, natural in enumerate(natural_lines):
        part = natural.lstrip(SPACE)
        if not continuing and (not part or part[0] in '#!'): continue
        # Java restarts new-line/comment detection after a continuation of an
        # otherwise empty logical line. A dangling EOF backslash still forms
        # an empty property and is rejected by the frozen key allowlist.
        if continuing and not logical and (not part or part[0] in '#!'):
            if natural or index < len(natural_lines)-1:
                continuing = False
                continue
        logical += part
        slashes = len(logical) - len(logical.rstrip('\\'))
        if slashes % 2:
            logical = logical[:-1]; continuing = True
            continue
        lines.append(logical); logical = ''; continuing = False
    if continuing: lines.append(logical)
    result = {}
    for line in lines:
        escaped = False
        end = len(line)
        separator = False
        for i, char in enumerate(line):
            if not escaped and (char in SPACE or char in '=:'):
                end = i; separator = char in '=:'; break
            escaped = not escaped if char == '\\' else False
        start = end
        if separator: start += 1
        while start < len(line):
            if line[start] in SPACE: start += 1
            elif not separator and line[start] in '=:': separator = True; start += 1
            else: break
        key, value = _decode_property(line[:end]), _decode_property(line[start:])
        if key in result: raise ValueError(f'Duplicate property: {key}')
        result[key] = value
    return result


def frozen_config(path: Path | None) -> tuple[bytes | None, dict]:
    """The bytes of a properties file and the seed and log level in it, from one read. Without a file: None and the defaults."""
    data = None
    properties = {}
    if path is not None:
        if not path.is_file(): raise FileNotFoundError(f'Config must be an existing UTF-8 properties file: {path}')
        data = path.read_bytes()
        try: properties = _properties(data.decode('utf-8'))
        except UnicodeError as error: raise ValueError('Config must contain valid UTF-8') from error
    unknown = properties.keys() - {'master.seed', 'log.level'}
    if unknown: raise ValueError('Unknown property: ' + sorted(unknown)[0])
    value = properties.get('master.seed', '123456')
    if not re.fullmatch('[+-]?[0-9]+', value): raise ValueError('master.seed must be signed decimal')
    digits = value.lstrip('+-').lstrip('0') or '0'
    if len(digits) > 19: raise ValueError('master.seed must be a signed 64-bit integer')
    seed = int(('-' if value.startswith('-') else '') + digits)
    if not -(1 << 63) <= seed < (1 << 63): raise ValueError('master.seed must be a signed 64-bit integer')
    level = properties.get('log.level', 'INFO')
    if level not in ('INFO', 'DEBUG'): raise ValueError('log.level must be INFO or DEBUG')
    return data, {'master.seed': str(seed), 'log.level': level}


def read_frozen_config(path: Path | None) -> dict:
    return frozen_config(path)[1]


def parse_args(argv: list[str], stdin: bytes | None = None) -> argparse.Namespace:
    """`stdin`: what `--config -` reads, if the caller has read it already."""
    parser = argparse.ArgumentParser(prog='lattora run' if Path(sys.argv[0]).name == 'lattora.py' else None, description=__doc__, allow_abbrev=False,
        epilog=('No arguments opens Lattora. Python, Java and the terminal UI are bundled; experiments work offline.' if lattora_context.get_context().bundled else 'No arguments opens Lattora. Linux or macOS (Apple Silicon), Python 3.11+ and full JDK 21 are required to run. Help and dry-run require no JDK.'))
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--profile', choices=(*shared.FROZEN_PROFILES, 'stress', 'scenario', 'dynamic', 'tuning'))
    for action in ('check', 'build', 'test', 'setup'): actions.add_argument('--'+action, action='store_true', help=argparse.SUPPRESS if lattora_context.get_context().bundled and action in ('build','test','setup') else None)
    actions.add_argument('--validate', type=stress.output_path, metavar='DIRECTORY')
    parser.add_argument('--replay', action='store_true', help='with --validate: repeat every search of a scenario, dynamic or tuning run, whatever its size')
    parser.add_argument('--plain', action='store_true', help='plain progress; automatic for nonterminal output')
    parser.add_argument('--dry-run', action='store_true', help='preview a profile without children or output creation')
    parser.add_argument('--json', action='store_true', help='with "lattora run": one JSON object on stdout, progress on stderr (beta: fields may still change)')
    parser.add_argument('--yes', action='store_true', help='with --json: start a big run (research, 10,000 or more VMs, much disk, or long tuning) that the user agreed to')
    parser.add_argument('--heap-mib', type=shared.heap_value, default=1024)
    parser.add_argument('--output-dir', type=stress.output_path, help='parent for unique retained outputs')
    parser.add_argument('--config', type=_config_path, help='scenario, dynamic and tuning: JSON configuration, or - for stdin; frozen profiles: properties file with master.seed and log.level')
    parser.add_argument('--set', action='append', type=lattora_config.setting, default=[], dest='changes', metavar='PATH=VALUE',
                        help='scenario, dynamic and tuning: change one value of --preset or --config, such as hosts.0.count=8; repeat for more; "lattora config schema PROFILE" lists the keys')
    parser.add_argument('--placement', type=Path, metavar='FILE.csv', help='scenario: read the placement (Given) from this file, not from placement.file of the configuration')
    parser.add_argument('--populations', type=tuning.population_list, metavar='N,N,N',
                        help='tuning: the populations to try, such as 4,10,20 (default: about five around optimizer.population). Each gets as many iterations as fit into the tries of the default')
    parser.add_argument('--skip-build', action='store_true', help=argparse.SUPPRESS if lattora_context.get_context().bundled else 'diagnostic profile run using the existing JAR')
    parser.add_argument('--force-build', action='store_true', help=argparse.SUPPRESS if lattora_context.get_context().bundled else 'force full build/tests instead of reusing a matching verified artifact')
    parser.add_argument('--workers', type=shared.worker_value, default='auto', help='independent case workers: auto or 1..32; bounded by CPU and shared heap')
    parser.add_argument('--preset', choices=(*stress.PRESETS, *scenario.PRESETS, *dynamic.PRESETS),
                        help='bundled settings: '+'; '.join(name+': '+', '.join(module.PRESETS) for name, module in (('stress', stress), *CONFIGURED.items())))
    for field in stress.FIELDS: parser.add_argument('--'+field, type=stress.positive)
    parser.add_argument('--seed', type=stress.seed_value)
    parser.add_argument('--time-limit', type=stress.parse_duration)
    arguments = list(argv)
    flags = [arg.split('=', 1)[0] for arg in arguments if arg.startswith('--')]
    once = [flag for flag in flags if flag != '--set']
    if len(once) != len(set(once)): parser.error('duplicate options are not supported')
    options = parser.parse_args(arguments)
    options.arguments = arguments
    options.action = 'profile' if options.profile else next((a for a in ('check', 'build', 'test', 'validate', 'setup') if getattr(options, a)), None)
    if arguments and options.action is None: parser.error('select an action: --profile, --check, --build, --test or --validate')
    if options.yes and not options.json: parser.error('--yes requires --json; without it a run starts at once')
    if options.json and options.action != 'profile': parser.error('--json requires --profile')
    if options.replay and options.action != 'validate': parser.error('--replay requires --validate')
    if options.action != 'profile':
        incompatible = {'--config', '--set', '--placement', '--populations', '--skip-build', '--force-build', '--workers', '--dry-run', *('--'+field.replace('_', '-') for field in STRESS_FLAGS)}
        if options.action == 'validate': incompatible.add('--heap-mib')
        if set(flags) & incompatible: parser.error('profile settings require an applicable --profile action')
    elif options.changes and options.profile not in RUNNERS:
        parser.error('--set requires --profile scenario, dynamic or tuning; '+('stress has its own options, such as --vms' if options.profile == 'stress' else 'the frozen profiles cannot be changed'))
    elif options.placement is not None and options.profile != 'scenario':
        parser.error('--placement requires --profile scenario')
    elif options.populations is not None and options.profile != 'tuning':
        parser.error('--populations requires --profile tuning')
    elif options.config == Path('-') and options.profile in shared.FROZEN_PROFILES:
        parser.error('--config - requires --profile scenario, dynamic or tuning')
    elif options.profile in RUNNERS:
        if any('--'+field.replace('_', '-') in flags for field in STRESS_FLAGS
               if field not in SCENARIO_SHARED_FLAGS):
            parser.error('stress settings require --profile stress; configured runs declare their dimensions in the configuration file')
        if options.profile == 'dynamic' and '--workers' in flags:
            parser.error('--workers has no effect on dynamic runs: their cases run one after another')
        if options.preset is not None and options.preset not in RUNNERS[options.profile].PRESETS:
            _wrong_preset(parser, options.preset)
        if options.config is not None and options.preset is not None:
            parser.error('--config and --preset are mutually exclusive')
        if options.config is None and options.preset is None:
            parser.error(f'the {options.profile} profile requires exactly one of --config or --preset')
        if options.config is not None and str(options.config) in stress.PRESETS and not options.config.exists():
            parser.error(f'--config {options.config} is a stress preset; use --preset with --profile stress')
    elif options.profile in shared.FROZEN_PROFILES:
        if any('--'+field.replace('_', '-') in flags for field in STRESS_FLAGS):
            parser.error('stress settings require --profile stress; frozen search settings are read-only')
        if options.config:
            options.config = options.config.resolve()
        try: options.frozen = frozen_config(options.config)
        except (OSError, ValueError) as error: parser.error(str(error))
    elif options.config is not None: parser.error('--config is incompatible with --profile stress')
    elif options.preset is not None and options.preset not in stress.PRESETS:
        _wrong_preset(parser, options.preset)
    if options.skip_build and options.force_build: parser.error('--force-build and --skip-build are incompatible')
    context = lattora_context.get_context(ROOT)
    if context.bundled and (options.action in ('build','test','setup') or options.skip_build or options.force_build):
        parser.error('Build/test/setup controls require a source checkout; use lattora doctor or lattora update.')
    default_output = context.results/'stress' if options.profile == 'stress' and not context.bundled else context.results
    options.output_dir = (options.output_dir or default_output).resolve()
    if options.profile and re.search('[\udc80-\udcff]', str(options.output_dir)):         # So Python writes the bytes that are not UTF-8.
        parser.error('The results folder has a name that is not valid UTF-8, and Java cannot open files there. Choose another folder with --output-dir.')
    if options.validate is not None: options.validate = options.validate.resolve()
    options.stdin = given = None
    if options.profile in RUNNERS and options.config == Path('-'):
        options.stdin = lattora_config.read_stdin(parser.error) if stdin is None else stdin
    if options.changes or options.stdin is not None:
        given = lambda: lattora_config.given('scenario' if options.profile == 'tuning' else options.profile, options.config, options.preset, options.changes, options.stdin)
    if options.profile == 'stress':
        # The existing parser owns defaults, integer bounds, matrix and heap guards.
        options.stress_options = stress.parse_args(runner_args(options))
        for field in (*STRESS_FLAGS, 'heap_mib'): setattr(options, field, getattr(options.stress_options, field))
    if options.profile == 'scenario':
        # The scenario parser owns the document, resolution and validation before any output exists.
        options.scenario_options = scenario.parse_args(runner_args(options), given)
    if options.profile == 'dynamic':
        # Reads the configuration and its trace, and checks both before any output exists.
        options.dynamic_options = dynamic.parse_args(runner_args(options), given)
    if options.profile == 'tuning':
        # Makes the plan before any output exists. The run draws the workloads if they are many.
        options.tuning_options = tuning.parse_args(runner_args(options), given)
    return options


def _config_path(value):
    stress.output_path(value)
    return lattora_config.path_or_pipe(value)


def _wrong_preset(parser, name):
    owner = next(profile for profile, module in (('stress', stress), *CONFIGURED.items()) if name in module.PRESETS)
    parser.error(f'--preset {name} is a {owner} preset; use --profile {owner}')


def runner_args(options: argparse.Namespace) -> list[str]:
    arguments = ['--heap-mib', str(options.heap_mib), '--output-dir', str(options.output_dir)]
    if options.plain or not sys.stdout.isatty(): arguments.append('--plain')
    if options.skip_build: arguments.append('--skip-build')
    if options.force_build: arguments.append('--force-build')
    if options.profile != 'dynamic': arguments += ['--workers', str(options.workers)]
    if options.config is not None: arguments += ['--config', str(options.config)]
    if options.placement is not None: arguments += ['--placement', str(options.placement.absolute())]     # Never starts with --.
    if options.populations is not None: arguments += ['--populations', ','.join(map(str, options.populations))]
    if options.profile in RUNNERS and options.preset is not None:
        arguments += ['--preset', options.preset]
    if options.profile in RUNNERS and getattr(options, 'time_limit', None) is not None:
        arguments += ['--time-limit', 'none' if options.time_limit is None else str(int(options.time_limit))]
    if options.profile == 'stress':
        for field in STRESS_FLAGS:
            value = getattr(options, field)
            # None represents an explicit unlimited deadline, or an unset default.
            supplied = '--'+field.replace('_', '-') in [a.split('=', 1)[0] for a in options.arguments]
            if value is not None or (field == 'time_limit' and (supplied or hasattr(options, 'stress_options'))):
                value = 'none' if value is None else str(int(value)) if field == 'time_limit' else str(value)
                arguments += ['--'+field.replace('_', '-'), value]
    return arguments


def _effective(options):
    if options.profile in ('scenario', 'tuning'):
        details = getattr(options, options.profile+'_options')
        result = scenario.effective(details.resolved, details.config_sha256)
    elif options.profile == 'dynamic':
        result = dynamic.effective(options.dynamic_options.resolved, options.dynamic_options.config_sha256)
    elif options.profile == 'stress':
        result = stress.effective(options.stress_options)
    elif options.profile:
        result = _properties(lattora_context.get_context(ROOT).protocol.read_text(encoding='utf-8'))
        population, iterations, replications, scenarios = FROZEN_SETTINGS[options.profile]
        result.update(options.frozen[1], profile=options.profile,
                      population=str(population), iterations=str(iterations), replications=str(replications),
                      scenarios=scenarios, **{'evaluation.budget': str(population+3*population*iterations),
                                             'expected.cases': str(shared.profile_total(options.profile))})
    else: result = {}
    result.update(heap_mib=options.heap_mib, output_dir=str(options.output_dir), skip_build=options.skip_build, force_build=options.force_build,
                  config=str(options.config) if options.config else None)
    return result


def preview(options: argparse.Namespace) -> dict:
    if options.action != 'profile': raise ValueError('Preview requires --profile')
    effective = _effective(options)
    execution = shared.execution_settings(1 if options.profile == 'dynamic' else options.workers, options.heap_mib)
    memory = (stress.memory_preview(options.stress_options) if options.profile == 'stress'
              else scenario.memory_preview() if options.profile in RUNNERS
              else stress.memory_preview(argparse.Namespace(preset='small', vms=100, hosts=20)))
    java = Path(os.environ['JAVA_HOME'])/'bin/java' if os.environ.get('JAVA_HOME') else Path('java')
    retained = Path('<RETAINED>')
    if options.profile == 'scenario':
        arguments_ = options.scenario_options
        plan = dict(scenario.planned_work(arguments_.resolved))
        commands = [scenario.java_command(java, Path('<CONFIG>'), retained/'scenario.jar',
                                          retained/'production'/'artifacts', execution['workers'],
                                          heap_mib=options.heap_mib, placement=arguments_.placement and Path('<PLACEMENT>'))]
        effective['config'] = arguments_.source
    elif options.profile == 'dynamic':
        plan = options.dynamic_options.planned_work
        commands = [dynamic.java_command(java, not options.changes and options.dynamic_options.config_path or Path('<CONFIG>'), retained/'dynamic.jar',
                                         retained/'production'/'artifacts', heap_mib=options.heap_mib)]
        effective['config'] = options.dynamic_options.source
    elif options.profile == 'tuning':
        plan = options.tuning_options.planned_work
        commands = tuning.commands(options.tuning_options.plan, java, retained, options.heap_mib, execution['workers'])
        effective['config'] = options.tuning_options.source
        for name in ('expected.cases', 'expected.evaluations'):         # Of one run with these values. The plan has those of all.
            effective.pop(name, None)
        effective['profile'] = 'tuning'
    elif options.profile == 'stress':
        plan = stress.planned_work(options.stress_options)
        blocks = [(p, 'stress_calibration', f'calibration-{p.vms}') for p in stress.calibrations(options.stress_options)]
        blocks.append((options.stress_options, 'stress', 'production'))
        commands = [stress.java_command(java, config, retained/'stress.jar', retained/name/'artifacts', phase,
                                        workers=1 if phase=='stress_calibration' else execution['workers'])
                    for config, phase, name in blocks]
    else:
        cases = statistics_validator.matrix(options.profile)
        # A search uses its whole budget. A simple rule has no population and tries one placement.
        plan = {'expected_cases': len(cases), 'expected_evaluations': sum(1 if n is None else n+3*n*t for *_, n, t in cases),
                'main_cases': 360 if options.profile == 'research' else shared.profile_total(options.profile),
                'sensitivity_cases': 90 if options.profile == 'research' else 0}
        commands = [shared.java_command(java, options.heap_mib, retained/(options.profile+'.jar'),
                                        retained, options.config, profile=options.profile,workers=execution['workers'])]
    launch = [('lattora' if lattora_context.get_context(ROOT).bundled else str(ROOT/'lattora.sh')), '--profile', options.profile, *runner_args(options),
              *(argument for change in options.changes for argument in ('--set', change))]
    warnings = [value for value in (memory.get('warning'), memory.get('policy_note')) if value]
    if memory['usable_memory_bytes'] is None: warnings.append('Usable memory is unknown; launch requires independent verified headroom.')
    if options.skip_build: warnings.append('Diagnostic --skip-build: existing packaged JAR may differ from current source protocol values.')
    if options.profile == 'scenario': warnings += [*scenario.cpu_warnings(options.scenario_options.resolved), *scenario.overload_note(options.scenario_options)]
    if options.profile == 'tuning': warnings += [*scenario.cpu_warnings(options.tuning_options.resolved), *tuning_earlier.warnings(options.tuning_options)]
    if not lattora_context.writable(options.output_dir):
        warnings.append(f'Results cannot be written to {options.output_dir} from here; choose another folder, such as --output-dir ./lattora-results.')
    payload = {'action': options.action, 'profile': options.profile, 'effective_config': effective,
            'planned_work': plan, 'execution': execution, 'memory_evidence': memory, 'warnings': warnings,
            'commands': {'launcher': launch, 'launcher_shell': shlex.join(launch), 'java': commands,
                         'java_shell': [shlex.join(command) for command in commands],
                         'java_scope': 'Templates: unique retained output directory is assigned at execution.'},
            'time_limit_scope': 'calibration + production + all validation; excludes build/tests' if options.profile == 'stress'
                                else tuning.TIME_LIMIT_SCOPE if options.profile == 'tuning'
                                else 'production + validation; excludes build/tests' if options.profile in CONFIGURED else None}
    if options.profile == 'scenario':
        payload['resolved_config'] = options.scenario_options.resolved
        payload['feasibility'] = scenario.feasibilities(options.scenario_options.resolved)
    if options.profile == 'tuning': payload.update(resolved_config=options.tuning_options.resolved, feasibility=options.tuning_options.seen['proof'] and [options.tuning_options.seen['proof']] or [],
                                                     summary=tuning_text.plan_line(plan) + '.')
    if options.profile == 'dynamic': payload['resolved_config'] = options.dynamic_options.resolved
    return payload


def execute(options: argparse.Namespace, *, dashboard=None, on_complete=None, invocation=None) -> int:
    if options.action == 'setup': return cloudsim_runtime.setup()
    original = deepcopy(invocation) if invocation is not None else {'arguments': list(options.arguments)}
    if isinstance(original, dict): original['effective_config'] = _effective(options)
    if options.action == 'profile':
        if options.dry_run:
            print(json.dumps(preview(options), indent=2)); return 0
        if not lattora_context.writable(options.output_dir): raise lattora_context.ReadOnlyFolder(options.output_dir)
        runner = stress if options.profile == 'stress' else RUNNERS.get(options.profile, shared)
        keywords = {'dashboard': dashboard, 'on_complete': on_complete, 'invocation': original}
        # What was checked is handed over, so that no input is read a second time.
        if runner is shared: keywords.update(profile=options.profile, frozen=options.frozen)
        elif runner is not stress: keywords['options'] = getattr(options, options.profile+'_options')
        return runner.main(runner_args(options), **keywords)
    return _maintenance(options, dashboard, on_complete, original)


def _maintenance(options, dashboard, on_complete, invocation):
    output_parent = options.output_dir
    if options.action == 'validate' and output_parent.is_relative_to(options.validate): output_parent = options.validate.parent
    # A check has no results, so it leaves a folder only where somebody asked for one.
    possible = lattora_context.writable(output_parent)
    retained = possible and (options.action != 'check' or any(arg.split('=',1)[0]=='--output-dir' for arg in options.arguments))
    if not possible and options.action != 'check': raise lattora_context.ReadOnlyFolder(output_parent, evidence=options.validate)
    supplied = dashboard is not None
    dashboard = dashboard if supplied else shared.Dashboard(plain=options.plain, heap_mib=options.heap_mib, title=options.action.upper(), total=1)
    control = shared.ProcessControl(dashboard, ROOT)
    metadata = {'started_at': shared.stamp(), 'status': 'preflight', 'action': options.action,
                'arguments': list(options.arguments), 'invocation': invocation, 'validation': 'NOT_RUN',
                'tests': 'NOT_RUN', 'commands': [], 'exit_code': None}
    outer = console = None
    code = 1
    control.install()
    try:
        if output_parent != options.output_dir and any(arg.split('=',1)[0]=='--output-dir' for arg in options.arguments):
            raise ValueError('Validation output directory must be outside selected evidence')
        if retained:
            output_parent.mkdir(parents=True, exist_ok=True)
            outer = Path(tempfile.mkdtemp(prefix=options.action+'-', dir=output_parent))
            control.root = outer
            console = (outer/'console.log').open('a'); dashboard.console = console
            metadata['output_directory'] = str(outer)
            shared.save_metadata(outer, metadata)
        if options.action == 'validate':
            try: from run_validation import validate_existing
            except ImportError as error: raise ValueError('Standalone validation backend is not yet available') from error
            metadata['status'] = 'validation'; shared.save_metadata(outer, metadata)
            control.reserved = outer
            try: shared.reserve(outer, metadata)            # Without room for the last status, a full disk would hide why the check ended.
            except OSError: shared.release_reserve(outer)   # Little room is left. The check needs less than that.
            lattora_context.get_context(ROOT).verify()
            result = validate_existing(options.validate, control, outer, options.replay)
            metadata['validation_result'] = result
            metadata.update(status='complete', validation='PASS'); code = 0
            control.render('complete', {'detail': f'VALIDATED: {options.validate}; logs: {outer}',
                                       'extra_lines': [result['scope'],result['artifact_binding'],result['limitations']]}, force=True)
        else:
            java, available = shared.check_environment(control, options.heap_mib)
            metadata.update(java=str(java), usable_memory_bytes=available)
            if options.action == 'check':
                metadata['status'] = 'checked'; code = 0
                progress = {'detail': f'PASS: Java 21; {available//shared.MIB} MiB usable memory. No experiment executed.'}
                if not possible:
                    progress['extra_lines'] = [f'Results cannot be written to {output_parent} from here: '
                                               'add --output-dir ./lattora-results to a run in a folder that can be written.']
                control.render('checked', progress, force=True)
            else:
                if options.action == 'test':
                    code = control.run(['git', 'status', '--porcelain'], outer/'source-status.log', 'provenance', cwd=ROOT,
                                       timeout=10, stderr_log=outer/'source-status.stderr.log')
                    if code: raise ValueError(f'Git provenance failed with exit {code}')
                    status = (outer/'source-status.log').read_text()
                    metadata.update(source_status=status, source_dirty=bool(status))
                    shared.cloudsim_build.ensure_verified_build(ROOT, control, metadata, outer, force=True)
                    code = 0
                else:
                    with shared.cloudsim_build.build_lock(ROOT, control):
                        command = shared.maven_command('-Dmaven.test.skip=true', 'clean', 'package',root=ROOT)
                        metadata.update(status=options.action)
                        metadata['commands'].append(command); shared.save_metadata(outer, metadata)
                        code = control.run(command, outer/'build.log', options.action, cwd=ROOT)
                        if code: raise ValueError(f'Build failed with exit {code}; log: {outer/"build.log"}')
                metadata.update(status='complete', tests='PASS' if options.action == 'test' else 'NOT_RUN')
                detail = 'BUILD COMPLETE; tests NOT RUN' if options.action == 'build' else 'TESTS PASSED'
                control.render('complete', {'detail': detail+f'; logs: {outer}'}, force=True)
    except shared.Interrupted as error:
        code = 128+error.signum; metadata.update(status='interrupted', error=f'Interrupted by signal {error.signum}')
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        code = getattr(error, 'exit_code', 0) or getattr(control, 'last_exit_code', 0) or code or 1
        shared.failed(metadata, error)
    finally:
        if metadata['status'] in ('failed', 'interrupted'):
            try: control.render(metadata['status'], {'detail': metadata['error']}, force=True)
            except shared.PresentationError: pass
        code = shared.finish(control, metadata, code, outer, console, on_complete)
        if outer and not supplied: print(f'Retained logs: {shared.sanitize(outer)}')
    return code


def theme():
    try: return str(lattora_context.load_json(lattora_context.get_context().config).get('theme'))
    except (OSError, ValueError, AttributeError): return ''


def main(argv=None, options=None) -> int:
    options = options or parse_args(list(argv if argv is not None else sys.argv[1:]))
    if options.action is None:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            print('ERROR: terminal stdin/stdout required; select --profile smoke|explore|research|stress|scenario|dynamic|tuning, --check, --build, --test or --validate DIRECTORY.', file=sys.stderr)
            return 2
        if not cloudsim_runtime.ensure_ui(): return 2
        import lattora_splash as splash
        lattora_terminal.keep_app()
        with splash.guarded():
            splash.show(theme())
            try:
                from lattora_workbench import run
                return run()
            except ImportError as error:
                splash.hide()
                print('ERROR: interactive terminal application unavailable: '+shared.sanitize(error), file=sys.stderr)
                return 2
            except BaseException:
                splash.hide()
                raise
    if options.action == 'profile' and sys.stdout.isatty() and not options.plain and not options.dry_run and os.environ.get('TERM','dumb') not in ('','dumb'):
        try: import lattora_shell
        except ImportError: pass        # A checkout without the packages of the app gets the simple lines.
        else: return lattora_shell.run(options)
    return execute(options)


if __name__ == '__main__':
    try: sys.exit(main())
    except lattora_context.ReadOnlyFolder as error: sys.exit('ERROR: '+shared.sanitize(error))
