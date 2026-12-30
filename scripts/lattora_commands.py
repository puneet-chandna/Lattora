"""The commands that answer with one object, as text or as JSON: run --json, results, status, explain, presets and others.

Reading commands write nothing, so they work in a read-only sandbox.
"""
import argparse
from contextlib import redirect_stdout
import difflib
import os
from pathlib import Path
import shutil
import sys
import time

import cloudsim
import dynamic_runner as dynamic
import lattora_agent as skill
import lattora_context as context
from lattora_json import CODES, Answer, Failure, clip, command, parsed, show
import lattora_runs as runs
import placement_comparison
import research_runner as shared
import run_report
import scenario_runner as scenario
import stress_runner as stress

BIG_VMS = 10000
BIG_DISK_MIB = 1024
JSON_HELP = 'one JSON object on stdout, messages on stderr (beta: fields may still change)'
PURPOSES = {
    'micro': '50 VMs on 10 hosts', 'tiny': '100 VMs on 20 hosts', 'small': '500 VMs on 100 hosts', 'medium': '2,000 VMs on 400 hosts',
    'large': '10,000 VMs on 2,000 hosts', 'xlarge': '20,000 VMs on 4,000 hosts, never verified',
    'known-answer-feasible': 'The smallest example: 2 VMs that fit', 'known-answer-tight': 'VMs that fill every host exactly',
    'known-answer-tradeoff': 'Power against the highest CPU use', 'known-answer-infeasible': 'VMs that cannot fit: shows the INFEASIBLE error',
    'known-answer-inventory': 'A list of single VMs instead of drawn ones', 'heterogeneous-hosts': 'Different kinds of hosts',
    'resource-pressure': '36 VMs that fit only just', 'order-sensitive': 'The order of the VMs decides if a simple rule finds a placement',
    'provable-optimum': 'Every algorithm on 10 small workloads; "compare" shows the distance to the optimum',
    'day-hosts-off': 'One day, 12 hosts, empty hosts switch off: does moving VMs save energy?',
    'day-planners': 'The same day with every planner', 'day-hosts-idle': 'The same day, but empty hosts stay on',
    'slow-moves': 'Short VMs with much memory and a slow network for moves'}


class Progress:
    """Progress for `run --json`: a line on stderr for each new stage, then at most one every 10 seconds."""
    console = warning = None

    def __init__(self, names_run):
        self.stage, self.time, self.named = None, 0, not names_run

    def poll(self, control):
        if self.console and not self.named:
            self.named = True
            self.say('Run ' + Path(self.console.name).parent.name + ' started.')

    def render(self, stage, progress=None, pid=None, force=False):
        if stage == self.stage and time.monotonic() - self.time < 10:
            return
        self.stage, self.time, progress = stage, time.monotonic(), progress or {}
        cases = f'{progress["done"]}/{progress["total"]} cases' if progress.get('total') and progress.get('done') is not None else ''
        self.say(f'[{stage}] ' + (cases or clip(progress.get('detail', ''))[:200]))

    def say(self, text):
        print(text, file=sys.stderr, flush=True)

    def set_log(self, path):
        pass

    def close(self):
        pass


def execute(options):
    """Run one experiment or check with progress on stderr; return its metadata."""
    ended = []
    with redirect_stdout(sys.stderr):
        cloudsim.execute(options, dashboard=Progress(options.action == 'profile'), on_complete=ended.append)
    if not ended:
        raise RuntimeError('The runner ended without a result')
    return ended[0]


# run

def run(arguments):
    options = parsed(cloudsim.parse_args, arguments)
    if options.action != 'profile':
        raise Failure('USAGE', '--json needs a run: use lattora run --profile PROFILE --json')
    plan, reasons = planned(options)
    if options.dry_run:
        again = [argument for argument in arguments if argument not in ('--dry-run', '--yes')]
        following = command('run', *again) if context.writable(options.output_dir) else context.ReadOnlyFolder(options.output_dir).command(['run', *again])
        return Answer('run.plan', plan['data'], '', plan['warnings'], [following] if following else [])
    if not context.writable(options.output_dir):
        raise context.ReadOnlyFolder(options.output_dir)
    needs = plan['data']['needs']
    if needs['disk_mib'] > needs['disk_free_mib']:
        raise Failure('DISK_LOW', f'The run needs about {needs["disk_mib"]:,} MiB of disk, but {needs["disk_free_mib"]:,} MiB is free.',
                      value=needs['disk_free_mib'], allowed=f'{needs["disk_mib"]} MiB or more')
    if reasons and not options.yes:
        raise Failure('CONFIRMATION_NEEDED', 'This is a big run: ' + '; '.join(reasons) + '.',
                      fix='Ask the user first. After a yes, run: ' + command('run', *arguments, '--yes'))
    data = execute(options)
    data = {**data, 'state': runs.ENDED.get(data['status'], 'failed')}
    problem = runs.problem(data)
    if problem:
        raise Failure(problem.code, problem.message, fix=problem.fix, run=problem.run, exit=problem.exit,
                      next=[command('explain', problem.run, *where(options), '--json')] if problem.run else [], **problem.details)
    return result_answer('run.result', data, runs.result(data))


def where(options):
    """--output-dir for the next command, if this one had it."""
    return ['--output-dir', options.output_dir] if any(argument.split('=')[0] == '--output-dir' for argument in options.arguments) else []


def planned(options):
    """({data, warnings} of a run that has not started, the reasons why it needs care). Proven impossible work is a Failure."""
    preview = cloudsim.preview(options)
    kinds = [entry['kind'] for entry in preview.get('feasibility', ())]
    if 'INFEASIBLE_PROVED' in kinds:
        entry = preview['feasibility'][kinds.index('INFEASIBLE_PROVED')]
        raise Failure('INFEASIBLE', 'No placement can exist: ' + entry['reason'], field='hosts')
    work = planned_work(options, preview)
    free = preview['memory_evidence']['usable_memory_bytes']
    folder = options.output_dir
    while not folder.exists():
        folder = folder.parent
    needs = {'memory_mib': max(3072, options.heap_mib + 1024), 'memory_free_mib': free and free // shared.MIB,
             'disk_mib': work.pop('disk_mib'), 'disk_free_mib': shutil.disk_usage(folder).free // shared.MIB}
    warnings = list(preview['warnings'])
    if free is not None and needs['memory_free_mib'] < needs['memory_mib']:
        warnings.append(f'Only {needs["memory_free_mib"]} MiB of memory is free, but {needs["memory_mib"]} MiB is needed. The run would stop with MEMORY_LOW.')
    if needs['disk_free_mib'] < needs['disk_mib']:
        warnings.append(f'Only {needs["disk_free_mib"]:,} MiB of disk is free, but about {needs["disk_mib"]:,} MiB is needed. The run would stop with DISK_LOW.')
    reasons = []
    if options.profile == 'research':
        reasons.append(f'research has {work["cases"]} cases')
    if (work['vms'] or 0) >= BIG_VMS:
        reasons.append(f'it has {work["vms"]:,} VMs')
    if needs['disk_mib'] > min(BIG_DISK_MIB, needs['disk_free_mib'] / 2):
        reasons.append(f'it needs about {needs["disk_mib"]:,} MiB of disk, and {needs["disk_free_mib"]:,} MiB is free')
    resolved = preview.get('resolved_config') or {}
    data = {'profile': options.profile, 'name': options.preset or resolved.get('name'), 'source': preview['effective_config'].get('config') or 'options',
            'work': work, 'feasible': 'not_checked' if not kinds else 'unknown' if 'UNPROVED' in kinds else 'yes', 'needs': needs,
            'needs_care': bool(reasons), 'needs_care_because': reasons, 'output_dir': str(options.output_dir)}
    return {'data': data, 'warnings': warnings}, reasons


def planned_work(options, preview):
    """Cases, VMs, hosts and searches of a run, and roughly how much disk its rows need."""
    plan, resolved, rounds = preview['planned_work'], preview.get('resolved_config') or {}, 0
    if options.profile == 'stress':
        cases, evaluations = (plan['combined_totals'][key] for key in ('expected_cases', 'expected_evaluations'))
        vms, hosts = options.vms, options.hosts
    elif options.profile == 'scenario':
        cases, evaluations = plan['expected_cases'], plan['expected_evaluations']
        vms, hosts = scenario.vm_count(resolved), sum(host['count'] for host in resolved['hosts'])
    elif options.profile == 'dynamic':
        cases, evaluations, vms, hosts = (plan[key] for key in ('expected_cases', 'max_search_evaluations', 'vms', 'hosts'))
        rounds = max(plan['planning_rounds'].values())
    else:
        cases, evaluations, vms, hosts = plan['expected_cases'], plan['expected_evaluations'], None, None
    # Measured: under 200 bytes for each evaluation or move and under 100 for each VM of a case. Dynamic runs keep no evaluations.
    lines = rounds * cases * (1 + resolved.get('max_moves_per_round', 0)) if options.profile == 'dynamic' else evaluations
    work = {'cases': cases, 'vms': vms, 'hosts': hosts, 'evaluations': evaluations, 'disk_mib': 10 + (200 * lines + 100 * cases * (vms or 100)) // shared.MIB}
    return {**work, 'planning_rounds': rounds} if options.profile == 'dynamic' else work


# results, status, explain

def result_answer(kind, data, found, text=''):
    directory, following = data['output_directory'], []
    if data['state'] == 'complete':
        following = [command(name, directory, '--json') for name in {'scenario': ('compare', 'report'), 'dynamic': ('report',)}.get(data['profile'], ())]
    elif data['state'] in runs.WORKING:
        following = [command('status', directory, '--json')]
    else:
        following = [command('explain', directory, '--json')]
    warnings = ['Made with --skip-build or from changed source: not clean evidence.'] if data.get('diagnostic') else []
    return Answer(kind, found, text, warnings, following)


def reader(name, description, run=None):
    parser = argparse.ArgumentParser(prog='lattora ' + name, description=description, allow_abbrev=False)
    if run:
        parser.add_argument('run', **{'metavar': 'RUN', **run})
    parser.add_argument('--output-dir', help='search only this folder (default: the results library and ./lattora-results)')
    add_json(parser)
    return parser


def add_json(parser):
    parser.add_argument('--json', action='store_true', help=JSON_HELP)


NAMES = 'folder name, its last part, "latest" or a path'


def results(arguments, parse):
    if arguments and arguments[0] == 'show':
        options = parse(reader('results show', 'Show one run: its numbers, what may be said about it, and its files.', {'help': NAMES}), arguments[1:])
        data = runs.find(options.run, options.output_dir)
        again, why = runs.repeat(data)
        found = {**runs.result(data), 'repeat': again, 'no_repeat_because': why, 'files': runs.files(data)}
        problem = runs.problem(data)
        if problem:
            found['error'] = problem.facts()
        return result_answer('results.show', data, found, show_text(data, found))
    parser = reader('results', 'List the runs, newest first. "lattora results show RUN" shows one of them.')
    parser.add_argument('--limit', type=stress.positive, default=10, help='how many (default: 10)')
    parser.add_argument('--profile', choices=runs.PROFILES)
    parser.add_argument('--state', choices=runs.STATES)
    parser.add_argument('--name', help='name of the configuration or preset')
    options = parse(parser, arguments)
    found = [row for row in map(runs.row, runs.every(options.output_dir))
             if all(getattr(options, key) in (None, row[key]) for key in ('profile', 'state', 'name'))]
    shown = found[:options.limit]
    searched = [str(folder) for folder in runs.folders(options.output_dir)]
    text = '\n'.join([*table([('RUN', 'NAME', 'STATE', 'CHECK'), *((row['id'], row['name'] or '-', row['state'], row['validation'] or '-') for row in shown)]),
                      f'{len(shown)} of {len(found)} runs in ' + ' and '.join(searched)])
    return Answer('results.list', {'results': shown, 'shown': len(shown), 'total': len(found), 'searched': searched}, text,
                  next=[command('results', 'show', shown[0]['directory'], '--json')] if shown else [])


def table(rows):
    widths = [max(len(str(cell)) for cell in column) for column in zip(*rows)]
    return ['  '.join(str(cell).ljust(width) for cell, width in zip(row, widths)).rstrip() for row in rows]


def show_text(data, found):
    run = found['run']
    lines = [f'{run["id"]}: {run["state"]}, check: {run["validation"]}', 'Name: ' + (run['name'] or '-'),
             'Size: ' + ', '.join(f'{key.replace("_", " ")} {value}' for key, value in found['workload'].items())]
    if data['state'] != 'complete':
        if 'error' in found:
            lines += [f'{found["error"]["code"]}: {found["error"]["message"]}', found['error']['fix']]
    elif data['profile'] == 'dynamic':
        lines += ['', dynamic.table(data['results']).rstrip()]
    else:
        cell = lambda value, digits: '-' if value is None else f'{value:,.{digits}f}'
        lines += ['', *table([('Algorithm', 'Workload', 'Cases', 'Mean energy kJ', 'SLA %', 'Mean time ms'), *(
            (row['name'], row['workload'], row['cases'], cell(row['energy_kj_mean'], 2), cell(row['sla_percent'], 2), cell(row['time_ms_mean'], 2))
            for row in found['algorithms'])]), '', *found['notes']]
    lines += ['', 'Folder: ' + run['directory'], 'Again: ' + (found['repeat'] or found['no_repeat_because']).removesuffix(' --json')]
    return '\n'.join(lines)


def status(arguments, parse):
    options = parse(reader('status', 'Show what works now, and the last run that ended.', {'nargs': '?', 'help': NAMES}), arguments)
    if options.run:
        chosen = [runs.find(options.run, options.output_dir)]
    else:
        everything = runs.every(options.output_dir)
        chosen = [data for data in everything if data['state'] in runs.WORKING]
        chosen += [data for data in everything if data['state'] not in runs.WORKING][:1]
    found, lines = [], []
    for data in chosen:
        row = runs.row(data)
        del row['algorithms']
        if data['state'] in runs.WORKING:
            row.update(runs.progress(data))
        else:
            row.update(exit_code=data.get('exit_code'), elapsed_s=runs.seconds(data))
        found.append(row)
        cases = f', {row["done"]} of {row["total"]} cases' if row.get('done') is not None else ''
        lines.append(f'{row["id"]}: {row["state"]}{cases}' + ('' if row['elapsed_s'] is None else f', {row["elapsed_s"]:.0f} s'))
    working = [data['output_directory'] for data in chosen if data['state'] in runs.WORKING]
    following = [command('status', path, '--json') for path in working] or [
        command(*(('results', 'show') if data['state'] == 'complete' else ('explain',)), data['output_directory'], '--json') for data in chosen]
    return Answer('status', {'runs': found, 'working': len(working)}, '\n'.join(lines) or 'No runs in ' + ' and '.join(map(str, runs.folders(options.output_dir))),
                  next=following[:3])


def explain(arguments, parse):
    options = parse(reader('explain', 'Say why a run failed, or what an error code means.',
                           {'metavar': 'RUN|CODE', 'help': NAMES + ', or an error code such as MEMORY_LOW'}), arguments)
    if options.run in CODES:
        code = CODES[options.run]
        return Answer('explain.code', {'code': options.run, 'meaning': code.meaning, 'fix': code.fix, 'exit': code.exit, 'retry': code.retry},
                      f'{options.run} (exit code {code.exit}): {code.meaning}\n{code.fix}')
    data = runs.find(options.run, options.output_dir)
    problem = runs.problem(data)
    name = Path(data['output_directory']).name
    if problem is None:
        claims = runs.result(data)['claims']
        return Answer('explain.run', {'run': name, 'state': data['state'], 'error': None, 'claims': claims},
                      '\n'.join([f'{name}: complete, check: PASS', 'You may say:', *('- ' + line for line in claims['say']),
                                 'Do not say:', *('- ' + line for line in claims['do_not_say'])]),
                      next=[command('results', 'show', data['output_directory'], '--json')])
    file, lines = runs.log(data, problem.code)
    again = runs.repeat(data)[0] if CODES[problem.code].retry else None
    return Answer('explain.run', {'run': name, 'state': data['state'], 'error': problem.facts(), 'claims': runs.claims(data), 'log_file': file, 'log': lines},
                  '\n'.join([f'{name}: {data["state"]}', f'{problem.code}: {problem.message}', problem.fix, '', *(['Log: ' + file] if file else []), *lines]),
                  next=[again] if again else [])


# presets

def presets(arguments, parse):
    parser = argparse.ArgumentParser(prog='lattora presets', description='List the ready examples, or show one with its full configuration.', allow_abbrev=False)
    parser.add_argument('name', nargs='?', metavar='NAME')
    parser.add_argument('--profile', choices=('stress', *cloudsim.CONFIGURED))
    add_json(parser)
    options = parse(parser, arguments)
    known = [(profile, name) for profile, module in (('stress', stress), *cloudsim.CONFIGURED.items()) for name in module.PRESETS]
    if options.name is None:
        found = [preset_row(profile, name) for profile, name in known if options.profile in (None, profile)]
        text = '\n'.join(table([('PRESET', 'PROFILE', 'VMS', 'HOSTS', 'CASES', 'WHAT IT IS'), *(tuple(row.values()) for row in found)]))
        return Answer('presets', {'presets': found, 'total': len(found)}, text)
    profile = next((profile for profile, name in known if name == options.name and options.profile in (None, profile)), None)
    if profile is None:
        raise unknown_preset(options.name, [name for _, name in known])
    config = (cloudsim.CONFIGURED[profile].preset_config(options.name) if profile in cloudsim.CONFIGURED
              else {key: value for key, value in stress.effective(stress.parse_args(['--preset', options.name])).items() if key != 'heap_mib'})
    row = preset_row(profile, options.name)
    text = '\n'.join([f'{options.name} ({profile}): {row["purpose"]}', *(scenario.request_bytes(config).decode().splitlines())])
    return Answer('presets.show', {**row, 'config': config}, text,
                  next=[command('run', '--profile', profile, '--preset', options.name, '--dry-run', '--json')])


def preset_row(profile, name):
    if profile == 'stress':
        options = stress.parse_args(['--preset', name])
        vms, hosts, cases = options.vms, options.hosts, stress.planned_work(options)['combined_totals']['expected_cases']
    else:
        config = cloudsim.CONFIGURED[profile].preset_config(name)
        resolved = scenario.resolve_config(config) if profile == 'scenario' else dynamic.model.resolve(config)
        vms = scenario.vm_count(resolved) if profile == 'scenario' else resolved['generate']['vms']
        hosts = sum(host['count'] for host in resolved['hosts'])
        cases = resolved['replications'] * len(resolved['algorithms' if profile == 'scenario' else 'replanners'])
    return {'name': name, 'profile': profile, 'vms': vms, 'hosts': hosts, 'cases': cases, 'purpose': PURPOSES[name]}


def unknown_preset(name, known):
    close = difflib.get_close_matches(name, known, 3)
    return Failure('PRESET_UNKNOWN', f'No preset is called "{name}".', value=name, allowed=close or None,
                   fix='Did you mean ' + ' or '.join(close) + '?' if close else None)


# JSON of the commands that also have their own text

def validate(arguments):
    options = parsed(cloudsim.parse_args, ['--validate', *arguments])
    options.validate = existing(context.given_run(arguments[0]), *where(options)[1:]).resolve()
    data = execute(options)
    if data['exit_code']:
        raise runs.problem({**data, 'state': runs.ENDED.get(data['status'], 'failed')})
    found = data['validation_result']
    return Answer('validate', {'run': str(options.validate), 'validation': 'PASS', 'replay': runs.replayed(found['kind'], found['limitations']),
                               'detail': found['limitations'], 'scope': found['scope'], 'directory': data['output_directory']})


def compare(arguments):
    options = parsed(placement_comparison.parse_args, arguments)
    options.directory = existing(options.directory, options.output_dir)
    ctx = context.get_context()
    output, result = placement_comparison.compare(options, ctx.results if ctx.bundled else None)
    # A run directory on its own has no record of the build.
    data = runs.around(options.directory) or {'state': 'complete', 'validation': 'PASS', 'profile': 'scenario'}
    claims = runs.claims(data, unplaced=any(row['placed'] < row['cases'] for row in result['algorithms']))
    percent = lambda value: None if value is None else runs.number(100 * value)
    proven = sum(entry['status'] == 'PROVEN' for entry in result['references'])
    return Answer('compare', {
        'run': str(options.directory), 'validation': 'PASS', 'workloads': len(result['references']), 'proven_workloads': proven,
        'algorithms': [{'name': row['algorithm'], 'cases': row['cases'], 'placed': row['placed'], 'proven_placed': row['proven_placed'], 'optimal': row['optimal'],
                        'mean_gap_percent': percent(row['mean_gap']), 'worst_gap_percent': percent(row['max_gap']), 'evaluations': row['evaluations_per_case'],
                        'time_ms_mean': runs.number(row['mean_allocation_wall_ns'] / 1e6)} for row in result['algorithms']],
        'pairs': [{'a': row['algorithm_a'], 'b': row['algorithm_b'], **{key: row[key] for key in placement_comparison.PAIRS[3:]}} for row in result['pairs']],
        'findings': placement_comparison.findings(result),
        'claims': {**claims, 'say': [*claims['say'], 'A gap is the distance to a proven optimum; null is unknown']},
        'directory': str(output)})


def report(arguments):
    options = parsed(run_report.parse_args, arguments)
    options.directory = existing(options.directory)
    output = run_report.make(options, say=lambda text: print(text, file=sys.stderr, flush=True))
    return Answer('report', {'run': str(options.directory), 'directory': str(output),
                             'files': {'html': str(output/'report.html'), 'markdown': str(output/'report.md'), 'evidence': str(output/'evidence.json'),
                                       'tables': str(output/'tables')}})


def doctor(arguments):
    ctx = context.get_context()
    data = execute(parsed(cloudsim.parse_args, ['--check', *arguments]))
    if data['exit_code']:
        raise runs.problem({**data, 'state': runs.ENDED.get(data['status'], 'failed')})
    free = context.writable(ctx.results)
    return Answer('doctor', {'version': ctx.version, 'installed': ctx.bundled, 'application': str(ctx.root), 'settings': str(ctx.config), 'results': str(ctx.results),
                             'results_writable': free, 'java': data['java'], 'memory_free_mib': data['usable_memory_bytes'] // shared.MIB},
                  warnings=[] if free else ['Results cannot be written to the results folder from here: add --output-dir ./lattora-results to commands that write.'])


# What an agent reads

READERS = ('results', 'status', 'explain', 'presets', 'agent')      # These have one implementation for text and JSON.
COMMANDS = (    # (command, what it does, does it have --json)
    ('lattora', 'Open the terminal workbench', False),
    ('lattora run --profile PROFILE', 'smoke | explore | research | stress | scenario | dynamic', True),
    ('lattora results', 'List runs; "lattora results show RUN" shows one', True),
    ('lattora status [RUN]', 'Show what works now, and the last run that ended', True),
    ('lattora explain RUN|CODE', 'Say why a run failed, or what an error code means', True),
    ('lattora presets [NAME]', 'List the ready examples, or show the configuration of one', True),
    ('lattora validate DIRECTORY', 'Independently validate retained evidence (--replay repeats every search of a large run)', True),
    ('lattora compare DIRECTORY', 'Compare a scenario run with proven optimums', True),
    ('lattora report DIRECTORY', 'Turn a finished scenario or dynamic run into tables, charts and a report', True),
    ('lattora inventory', 'Turn your own VM and host CSV files into a scenario', False),
    ('lattora agent', 'Guide for AI agents; "install" and "remove" change their skill file', True),
    ('lattora doctor', 'Check runtime, memory and installation', True),
    ('lattora update [VERSION]', 'Install a stable release (--check to inspect)', False),
    ('lattora rollback', 'Activate the previously installed version', False),
    ('lattora uninstall [--yes]', 'Remove app; retain results and settings', False),
    ('lattora completion SHELL', 'bash | zsh | fish', False),
    ('lattora --version', 'Print version', False))
WITH_JSON = {name.split()[1] for name, _, as_json in COMMANDS if as_json}


def agent(arguments, parse):
    parser = argparse.ArgumentParser(prog='lattora agent', allow_abbrev=False,
                                     description='Print the guide for AI agents, or write or remove the skill file that tells Claude Code and Codex about Lattora.')
    parser.add_argument('action', nargs='?', choices=('install', 'remove'), help='write the skill for the agents on this computer, or remove it and keep it away')
    add_json(parser)
    options = parse(parser, arguments)
    ctx = context.get_context()
    if options.action is None:
        data = {'version': ctx.version, 'commands': [{'command': name, 'does': does, 'json': as_json} for name, does, as_json in COMMANDS],
                'profiles': runs.PROFILES, 'algorithms': {'scenario': scenario.ALGORITHMS, 'dynamic': dynamic.model.REPLANNERS},
                'errors': {name: code._asdict() for name, code in CODES.items()}, 'guide': command('agent')}
        return Answer('agent', data, skill.GUIDE.read_text(encoding='utf-8').rstrip())
    if not ctx.bundled:
        raise Failure('NOT_SUPPORTED', 'Only the installed app manages the skill, because the skill needs the command "lattora".',
                      fix=f'Install Lattora, or copy {skill.SKILL} yourself.')
    try:
        if options.action == 'remove':
            done = [{'path': str(path), 'result': now, 'reason': why} for path, now, why in skill.remove(ctx, remember=True)]
        else:
            done = [{'agent': name, 'path': str(path), 'result': now, 'reason': why} for name, path, now, why in skill.install(ctx, asked=True)]
            if not done:
                raise Failure('FAILED', 'Neither Claude Code nor Codex has a folder on this computer, so no skill was written.',
                              fix='Start the agent once, then run this command again.')
            if all(row['result'] == 'failed' for row in done):
                raise Failure('FAILED', ' '.join(row['reason'] for row in done), fix='Correct the folder, or run the command outside the sandbox.')
    except OSError as error:
        raise Failure('FAILED', f'The skill cannot be changed from here: {error}', fix='Run the command outside the sandbox.') from error
    lines = [row['reason'] or f'{row["result"].capitalize()}: {row["path"]}' for row in done]
    if options.action == 'remove':
        lines.append('Lattora will not write a skill again. "lattora agent install" turns it on again.')
    return Answer('agent.' + options.action, {'files': done, 'automatic': options.action == 'install'}, '\n'.join(lines))


def existing(path, output_dir=None):
    """The given folder, or the run with this name: first in the --output-dir of the command, which can also be a new place for its files."""
    if os.path.isdir(path) and (output_dir is None or path.is_absolute()):
        return path.resolve()
    try:
        return Path(runs.find(str(path), output_dir)['output_directory'])
    except Failure as error:
        if output_dir is None or error.code != 'RUN_NOT_FOUND':
            raise
        return path.resolve() if os.path.isdir(path) else Path(runs.find(str(path))['output_directory'])


def main(name, arguments, as_json):
    """Answer one command. The caller turns every error into text or JSON."""
    if name in READERS:
        parse = lambda parser, given: parsed(parser.parse_args, given) if as_json else parser.parse_args(given)
        answer = {'results': results, 'status': status, 'explain': explain, 'presets': presets, 'agent': agent}[name](arguments, parse)
    else:
        answer = {'run': run, 'validate': validate, 'compare': compare, 'report': report, 'doctor': doctor}[name](
            arguments if name == 'run' else [argument for argument in arguments if argument != '--json'])
    return show(answer, as_json)
