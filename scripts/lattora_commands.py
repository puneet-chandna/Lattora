"""The commands that answer with one object, as text or as JSON: run --json, results, status, explain, presets and others.

Reading commands write nothing, so they work in a read-only sandbox.
"""
import argparse
from contextlib import redirect_stdout, suppress
from functools import partial
import json
import os
from pathlib import Path
import shutil
import select
import signal
import statistics
import subprocess
import sys
import time

import algorithm_table
import cloudsim
import cpu_sharing
import dynamic_runner as dynamic
import lattora_agent as skill
import lattora_config
import lattora_context as context
from lattora_json import CODES, JSON_HELP, Answer, Failure, add_json, asked, clip, command, did_you_mean, failure, from_stdin, parsed, show, table
from lattora_names import presets_table, results_table, WRONG
import lattora_placement
import lattora_runs as runs
import placement_comparison
import placement_file
import recorded_cloud
import research_runner as shared
import run_report
import scenario_runner as scenario
import stress_runner as stress
import tuning_runner as tuning
import tuning_text

PROGRAM = Path(__file__).with_name('lattora.py')
STILL_WORKS = 3       # The exit code of `wait` and `cancel` when the run has not ended yet.
STOP_SECONDS = 15
COMPARED = 40      # So many comparisons of a dynamic run fit into one answer.
BIG_VMS = 10000
BIG_DISK_MIB = 1024
BIG_SECONDS = 1800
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
    'slow-moves': 'Short VMs with much memory and a slow network for moves',
    'recorded-cloud': 'Two weeks with real VMs from a cloud: how many servers do they need, and what saves power?'}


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
        print(shared.sanitize(text), file=sys.stderr, flush=True)

    def set_log(self, path):
        pass

    def close(self):
        pass


def execute(options, dashboard=None):
    """Run one experiment or check with progress on stderr; return its metadata."""
    ended = []
    with redirect_stdout(sys.stderr):
        cloudsim.execute(options, dashboard=dashboard or Progress(options.action == 'profile'), on_complete=ended.append)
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
        if from_stdin(again):       # A command that needs something on stdin is not complete.
            following = None
        plan['data']['estimate'] = estimate(options)
        return Answer('run.plan', plan['data'], '', plan['warnings'], [following] if following else [])
    allow('run', arguments, options, plan, reasons)
    data = execute(options)
    data = {**data, 'state': runs.ENDED.get(data['status'], 'failed')}
    return ended(data, Path(data.get('output_directory') or '').name, *where(options))


def allow(name, arguments, options, plan, reasons):
    """Stop a run before its start if it cannot work, or if the user must agree first."""
    if not context.writable(options.output_dir):
        raise context.ReadOnlyFolder(options.output_dir)
    needs = plan['data']['needs']
    if needs['disk_mib'] > needs['disk_free_mib']:
        raise Failure('DISK_LOW', f'The run needs about {needs["disk_mib"]:,} MiB of disk, but {needs["disk_free_mib"]:,} MiB is free.',
                      value=needs['disk_free_mib'], allowed=f'{needs["disk_mib"]} MiB or more')
    if reasons and not options.yes:
        raise Failure('CONFIRMATION_NEEDED', 'This is a big run: ' + '; '.join(reasons) + '.',
                      fix='Ask the user first. After a yes, run: ' + command(name, *arguments, '--yes') + from_stdin(arguments))


def ended(data, *run):
    """The answer about a run that has ended: its result, or its Failure. `run` names it in the next command."""
    problem = runs.problem(data)
    if problem:
        problem.next = (command('explain', *run, '--json'),) if problem.run else ()
        if problem.code == 'MEMORY_LOW':
            wait_for_others(problem, working(Path(data['output_directory']).parent if problem.run else None))
        raise problem
    return result_answer('run.result', data, runs.result(data))


def working(output_dir):
    """The folders of the runs that work now, also outside of `output_dir`."""
    return list(dict.fromkeys(data['output_directory'] for place in (None, output_dir) for data in runs.every(place) if runs.works(data)))


def wait_for_others(problem, others):
    """The end of another run gives back its memory, so nobody has to close a program."""
    if others:
        problem.fix = f'Lattora runs that work now: {len(others)}. Wait until they end, then start the experiment again. Or: ' + problem.fix
        problem.next = (command('wait', others[0], '--json'), *problem.next)
    return problem


def where(options):
    """--output-dir for the next command, if this one had it."""
    return ['--output-dir', options.output_dir] if any(argument.split('=')[0] == '--output-dir' for argument in options.arguments) else []


def planned(options):
    """({data, warnings} of a run that has not started, the reasons why it needs care). Proven impossible work is a Failure."""
    preview = cloudsim.preview(options)
    crowd = scenario.planned_overload(options.scenario_options) if options.profile == 'scenario' else None
    if options.profile == 'tuning':
        details = options.tuning_options
        if proof := details.seen['proof']:
            lattora_config.feasible([proof], dict(tuning.resolved_sets(details.plan))[proof['set']])
        feasible = details.seen['feasible']
    else:
        feasible = lattora_config.feasible(preview.get('feasibility', ()), preview.get('resolved_config'), crowd)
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
    if (work.get('rough_seconds') or 0) > BIG_SECONDS:
        reasons.append(f'it needs roughly {tuning_text.minutes(work["rough_seconds"])}')
    if needs['disk_mib'] > min(BIG_DISK_MIB, needs['disk_free_mib'] / 2):
        reasons.append(f'it needs about {needs["disk_mib"]:,} MiB of disk, and {needs["disk_free_mib"]:,} MiB is free')
    name = (runs.stress_name(options.preset, options.vms, options.hosts) if options.profile == 'stress'
            else not options.changes and options.preset or (preview.get('resolved_config') or {}).get('name'))
    data = {'profile': options.profile, 'name': name, 'source': preview['effective_config'].get('config') or 'options',
            'changes': [clip(change)[:200] for change in options.changes[:runs.SHOWN]], 'work': work, 'feasible': feasible, 'needs': needs,
            'needs_care': bool(reasons), 'needs_care_because': reasons, 'output_dir': str(options.output_dir),
            **(cpu_sharing.answer(scenario.cpu_of(preview['resolved_config'])) if options.profile in ('scenario', 'tuning') else {}), **(crowd.facts() if crowd else {})}
    return {'data': data, 'warnings': warnings}, reasons


def estimate(options):
    """How long finished runs of the same experiment took on this computer. Without one nobody knows it."""
    details = getattr(options, f'{options.profile}_options', None)
    execution = shared.execution_settings(1 if options.profile == 'dynamic' else options.workers, options.heap_mib)
    found = runs.earlier({'profile': options.profile, 'execution': execution, 'config_sha256': getattr(details, 'config_sha256', None),
                          'trace_sha256': getattr(details, 'trace_sha256', None), 'placement_sha256': getattr(details, 'placement_sha256', None), 'effective_config': details and vars(details),
                          'populations': [setting['population'] for setting in details.plan['settings']] if options.profile == 'tuning' else None,
                          'invocation': {'effective_config': getattr(options, 'frozen', (None, None))[1]}}, options.output_dir)
    if not found and options.profile == 'tuning':
        return {'seconds': details.planned_work['rough_seconds'], 'basis': 'a rough guess from the number of tries, VMs and hosts; this computer can need half or twice as long'}
    if not found:
        return {'seconds': None, 'basis': 'no finished run of the same experiment on this computer was found'}
    return {'seconds': round(statistics.median(found), 1), 'basis': f'{len(found)} finished run{"s" if len(found) > 1 else ""} of the same experiment on this computer'}


def planned_work(options, preview):
    """Cases, VMs, hosts and searches of a run, and roughly how much disk its rows need."""
    plan, resolved, rounds = preview['planned_work'], preview.get('resolved_config') or {}, 0
    if options.profile == 'stress':
        cases, evaluations = (plan['combined_totals'][key] for key in ('expected_cases', 'expected_evaluations'))
        vms, hosts = options.vms, options.hosts
    elif options.profile in ('scenario', 'tuning'):
        cases, evaluations = plan['expected_cases'], plan['expected_evaluations']
        vms, hosts = scenario.vm_count(resolved), sum(host['count'] for host in resolved['hosts'])
    elif options.profile == 'dynamic':
        cases, evaluations, vms, hosts = (plan[key] for key in ('expected_cases', 'max_search_evaluations', 'vms', 'hosts'))
        rounds = max(plan['planning_rounds'].values())
    else:
        cases, evaluations, vms, hosts = plan['expected_cases'], plan['expected_evaluations'], None, None
    # Dynamic runs keep no evaluations.
    lines = rounds * cases * (1 + resolved.get('max_moves_per_round', 0)) if options.profile == 'dynamic' else evaluations
    work = {'cases': cases, 'vms': vms, 'hosts': hosts, 'evaluations': evaluations, 'disk_mib': shared.disk_mib(lines, cases, vms or 100)}
    if options.profile == 'tuning':
        work.update(runs=plan['expected_runs'], settings=plan['settings'], **{key: plan[key] for key in ('workloads_for_the_choice', 'workloads_for_the_test', 'rough_seconds')},
                    at_most='The number of runs of the test depends on the choice, so runs, cases and evaluations are the most that are possible.')
    return {**work, 'planning_rounds': rounds} if options.profile == 'dynamic' else work


# results, status, explain

def result_answer(kind, data, found, text=''):
    directory, following = data['output_directory'], []
    if data['state'] == 'complete':
        names = {'scenario': ('compare', 'report'), 'dynamic': ('report',), 'tuning': ('report',)}.get(data['profile'], ())
        following = [command(name, directory, '--json') for name in names]
        if (options := runs.placement_options(data)) is not None:
            following.insert(0, command('placement', directory, *options, '--json'))
    elif data['state'] in runs.WORKING:
        following = [command('wait', directory, '--json')]
    else:
        following = [command('explain', directory, '--json')]
    return Answer(kind, found, text, runs.diagnostic_warnings(data), following)


def reader(name, description, run=None):
    parser = argparse.ArgumentParser(prog='lattora ' + name, description=description, allow_abbrev=False)
    if run:
        parser.add_argument('run', **{'metavar': 'RUN', **run})
    parser.add_argument('--output-dir', help='search only this folder (default: the results library and ./lattora-results)')
    add_json(parser)
    return parser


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
    found = [(row, data) for data in runs.every(options.output_dir) for row in [runs.row(data)]
             if all(getattr(options, key) in (None, row[key]) for key in ('profile', 'state', 'name'))]
    shown = [row for row, _ in found[:options.limit]]
    searched = [str(folder) for folder in runs.folders(options.output_dir)]
    if sys.stdout.isatty() and shown:
        lines = results_table([data for _, data in found[:options.limit]], shutil.get_terminal_size().columns)
    else:
        lines = table([('RUN', 'NAME', 'STATE', 'CHECK'), *((row['id'], row['name'] or '-', row['state'], row['validation'] or '-') for row in shown)])
    text = '\n'.join([*lines, f'{len(shown)} of {len(found)} runs in ' + ' and '.join(searched)])
    return Answer('results.list', {'results': shown, 'shown': len(shown), 'total': len(found), 'searched': searched}, text,
                  next=[command('results', 'show', shown[0]['directory'], '--json')] if shown else [])


def hosts_range(used):
    return '-' if used is None else f'{used["min"]:,}' if used['min'] == used['max'] else f'{used["min"]:,}-{used["max"]:,}'


def real_vms(found):
    """The answer of a run with the VMs of `recorded-cloud`, as lines."""
    return [line for heading, texts in recorded_cloud.blocks(found['recorded_cloud']) for line in ('', *([heading] if heading else []), *(('  ' if heading else '') + text for text in texts))] if 'recorded_cloud' in found else []


def show_text(data, found):
    run = found['run']
    lines = [f'{run["id"]}: {run["state"]}, check: {run["validation"]}', 'Name: ' + (run['name'] or '-'),
             'Size: ' + ', '.join(f'{key.replace("_", " ")} {value}' for key, value in found['workload'].items())]
    if data['state'] != 'complete':
        if 'error' in found:
            lines += [f'{found["error"]["code"]}: {found["error"]["message"]}', found['error']['fix']]
    elif data['profile'] == 'dynamic':
        lines += ['', dynamic.table(data['results']).rstrip(), *real_vms(found)]
    elif data['profile'] == 'tuning':
        lines += ['', *tuning_text.lines(found['answer']), '', *found['notes']]
    else:
        cell = lambda value, digits: '-' if value is None else f'{value:,.{digits}f}'
        # A scenario has only one workload, and its name is above.
        extra = ('Hosts in use', lambda row: hosts_range(row['hosts_in_use'])) if data['profile'] == 'scenario' else ('Workload', lambda row: row['workload'])
        lines += ['', *table([('Algorithm', extra[0], 'Cases', 'Mean energy kJ', 'SLA %', 'Mean time ms'), *(
            (row['name'], extra[1](row), placement_file.called(found['your_placement']) if 'overloaded_cases' in row else row['cases'], cell(row['energy_kj_mean'], 2), cell(row['sla_percent'], 2), cell(row['time_ms_mean'], 2))
            for row in found['algorithms'])]), '', *found['notes']]
        if (options := runs.placement_options(data)) is not None:
            lines += ['', 'Which VM goes where: ' + command('placement', run['directory'], *options)]
        if 'your_placement' in found:
            lines += ['Which placement is the best possible: ' + command('compare', run['directory'])]
    lines += ['', 'Folder: ' + run['directory'], 'Again: ' + (found['repeat'] or found['no_repeat_because']).removesuffix(' --json')]
    return '\n'.join(lines)


def placement(arguments, parse):
    parser = reader('placement', 'Show which VM goes on which host in a finished scenario run, and how full each host is.', {'help': NAMES})
    return lattora_placement.answer(parse(lattora_placement.add_options(parser), arguments))


def status(arguments, parse):
    options = parse(reader('status', 'Show what works now, and the last run that ended.', {'nargs': '?', 'help': NAMES}), arguments)
    if options.run:
        chosen = [runs.find(options.run, options.output_dir)]
    else:
        everything = runs.every(options.output_dir)
        chosen = [data for data in everything if runs.works(data) or data.get('abandoned')]
        chosen += [data for data in everything if data not in chosen][:1]
    found, lines = [], []
    for data in chosen:
        row, line = status_row(data)
        found.append(row)
        lines.append(line)
    working = [data['output_directory'] for data in chosen if runs.works(data)]
    following = [command('wait', path, '--json') for path in working] or [
        command(*(('results', 'show') if data['state'] == 'complete' else ('explain',)), data['output_directory'], '--json') for data in chosen]
    return Answer('status', {'runs': found, 'working': len(working)}, '\n'.join(lines) or 'No runs in ' + ' and '.join(map(str, runs.folders(options.output_dir))),
                  next=following[:3])


def status_row(data):
    """(what one run does now or how it ended, the same as a line of text)."""
    row = runs.row(data)
    del row['algorithms']
    if runs.works(data):
        row.update(runs.progress(data))
    else:
        row.update(exit_code=data.get('exit_code'), elapsed_s=runs.seconds(data))
    cases = f', {row["done"]} of {row["total"]} cases' if row.get('done') is not None else ''
    alone = f'\n{(problem := runs.problem(data)).message}\n{problem.fix}' if data.get('abandoned') else ''
    return row, f'{row["id"]}: {row["state"]}{cases}' + ('' if row['elapsed_s'] is None else f', {row["elapsed_s"]:.0f} s') + alone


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
        claims, cpu = runs.result(data)['claims'], runs.cpu_of(data)
        return Answer('explain.run', {'run': name, 'state': data['state'], 'error': None, 'claims': claims, **cpu_sharing.answer(cpu)},
                      '\n'.join([f'{name}: complete, check: PASS', 'You may say:', *('- ' + line for line in claims['say']),
                                 'Do not say:', *('- ' + line for line in claims['do_not_say'])]), cpu_sharing.warnings(cpu),
                      next=[command('results', 'show', data['output_directory'], '--json')])
    _, file, lines, _ = runs.log(data, problem.code)
    again = runs.repeat(data)[0] if CODES[problem.code].retry or problem.code == 'CANCELLED' else None
    return Answer('explain.run', {'run': name, 'state': data['state'], 'error': problem.facts(), 'claims': runs.claims(data), 'log_file': file, 'log': lines},
                  '\n'.join([f'{name}: {data["state"]}', f'{problem.code}: {problem.message}', problem.fix, '', *(['Log: ' + file] if file else []), *lines]),
                  next=[again] if again else [])


# Runs in the background

class Started(Progress):
    """Says nothing but where the run is, as soon as the runner has its folder and holds its locks. Later output goes to console.log.

    stdin is a pipe from `start`, which first writes the configuration of `--config -` to it, and one byte after its answer. The run
    goes on only then. If the pipe ends before that, nobody knows of this run, so it stops."""
    def __init__(self, size=0):
        super().__init__(True)
        self.starter, self.stdin = os.dup(0), b''
        while len(self.stdin) < size and (part := os.read(self.starter, size - len(self.stdin))):
            self.stdin += part
        with open(os.devnull) as nothing:
            os.dup2(nothing.fileno(), 0)        # The processes of the run must not read from the pipe.

    def poll(self, control):
        if self.console and not self.named:
            self.named = True
            with suppress(BrokenPipeError):
                os.write(1, json.dumps({'directory': str(Path(self.console.name).parent)}).encode() + b'\n')
            for number in (1, 2):
                os.dup2(self.console.fileno(), number)
            while not select.select([self.starter], [], [], .1)[0]:
                control.check()
            if not os.read(self.starter, 1):
                control.on_signal(signal.SIGTERM, None)

    def say(self, text):
        pass


def start(arguments, _):
    given = [argument for argument in arguments if argument != '--json']
    if not any(argument.split('=')[0] == '--profile' for argument in given):
        raise Failure('USAGE', 'Select --profile smoke|explore|research|stress|scenario|dynamic|tuning; the options are those of lattora run --help.')
    if '--dry-run' in given:        # Before anything waits for stdin.
        raise Failure('USAGE', '--dry-run starts nothing, so it has no use here.', fix='Run: ' + command('run', *given, '--json') + from_stdin(given))
    options = parsed(cloudsim.parse_args, ['--json', *given])       # Only with --json it accepts --yes.
    plan, reasons = planned(options)
    allow('start', arguments, options, plan, reasons)
    others = working(options.output_dir)
    try:
        shared.require_memory(options.heap_mib)
    except context.CodedError as error:
        raise wait_for_others(failure(error), others) from error
    folder, pipe = launch(inputs(options), [argument for argument in given if argument != '--yes'], options.stdin or b'')
    try:
        data = runs.read(folder)
        if data['state'] not in (*runs.WORKING, 'complete', 'unknown'):
            ended(data, data['output_directory'])
        row = {key: value for key, value in runs.row(data).items() if key in ('id', 'profile', 'name', 'state', 'directory')}
        warnings = [f'Other runs that work now: {len(others)}. Each run needs about 3 GiB of memory.'] if others else []
        if data['state'] == 'unknown':
            warnings.append('This file system has no locks, so nobody can see if the run still works. Use "lattora run" here.')
        following = command('wait', row['directory'], '--json')
        needs = f'\n{tuning_text.plan_line(options.tuning_options.planned_work)}.' if options.profile == 'tuning' else ''
        warnings += plan['warnings'] if options.profile == 'tuning' else []
        return Answer('run.started', {'run': row, 'other_runs': len(others), **({'plan': plan['data']} if options.profile == 'tuning' else {})},
                      f'Started {row["id"]}. It goes on without this terminal.{needs}\nFolder: {row["directory"]}', warnings, [following], shown=partial(known, folder, pipe),
                      more=['Wait for it: ' + following.removesuffix(' --json')])
    except BaseException:       # Nobody hears of this run, so it stops.
        pipe.close()
        raise


def inputs(options):
    """What is in the files that an experiment reads. The runner reads them again, and must find what `start` has checked."""
    details = getattr(options, f'{options.profile}_options', None)
    return json.dumps([getattr(options, 'frozen', (None, None))[1], getattr(details, 'config_sha256', None), getattr(details, 'trace_sha256', None), getattr(details, 'placement_sha256', None),
                       len(options.stdin or b'')])


def launch(checked, arguments, stdin=b'', begin=lambda start: start()):
    """Start a runner in its own session, so that it outlives this command, its terminal and the agent. Return the folder of the run and the
    pipe to its runner: see `known`. `stdin` is the configuration that this command has read, because the runner cannot read it again.
    `begin` calls what starts the process, or refuses."""
    process = begin(lambda: subprocess.Popen([sys.executable, '-B', str(PROGRAM), '_start', checked, *arguments],
                                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True))
    try:
        with suppress(BrokenPipeError):     # A runner that ends at once says why.
            while stdin:
                stdin = stdin[os.write(process.stdin.fileno(), stdin):]
        said = []
        for line in process.stdout:
            try:
                found = json.loads(line)
            except ValueError:
                said.append(line.decode(errors='replace'))
                continue
            if 'directory' in found:
                return Path(found['directory']), process.stdin
            process.wait()
            raise Failure(**found)
        if process.wait() == -signal.SIGTERM:       # It came before the runner could write that down.
            raise Failure('CANCELLED', 'The run was stopped before it had a folder.', exit=128 + signal.SIGTERM)
        raise Failure('FAILED', f'The runner ended with exit code {process.returncode} before the run had a folder: ' + ' '.join(said[-3:]))
    except BaseException:
        process.stdin.close()
        raise
    finally:
        process.stdout.close()


def known(folder, pipe, told):
    """Tell the runner that somebody was told of its run, so that it goes on. If the pipe ends without that, the run stops: see `Started`."""
    with suppress(BrokenPipeError), pipe:       # The run may have ended already.
        if told:
            shared.last_run = folder            # It goes on now, so nothing that is still to be said can make this command fail.
            os.write(pipe.fileno(), b'1')


def background(checked, *arguments):
    """The process that `launch` starts: run the experiment, and report an error on stdout if there is no folder yet."""
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    dashboard = Started(json.loads(checked)[-1])
    try:
        options = parsed(lambda given: cloudsim.parse_args(given, dashboard.stdin), arguments)
        if inputs(options) != checked:
            raise Failure('CONFIG_INVALID', 'The configuration or a file that it names was changed while the run started, so nothing has started.',
                          fix='Start the experiment again when the files do not change any more.')
        data = execute(options, dashboard)
        if not dashboard.named:
            ended({**data, 'state': runs.ENDED.get(data['status'], 'failed')}, data.get('output_directory'))
        return data['exit_code']
    except Exception as error:
        if dashboard.named:
            raise
        problem = failure(error, ['start', *arguments])
    found = {**problem.facts(), 'exit': problem.exit, 'next': problem.next}
    del found['retry']
    print(json.dumps(found), flush=True)
    return problem.exit


def seconds(text):
    if not text.isascii() or not text.isdigit():
        raise argparse.ArgumentTypeError('must be a whole number of seconds')
    return int(text)


def wait(arguments, parse):
    parser = reader('wait', f'Wait until a run ends, then show its result and return its exit code. Exit code {STILL_WORKS}: the time is over and the run still works.',
                    {'help': NAMES})
    parser.add_argument('--timeout', type=seconds, default=100, metavar='SECONDS', help='how long (default: 100)')
    options = parse(parser, arguments)
    data = runs.follow(runs.find(options.run, options.output_dir), options.timeout)
    if runs.works(data):
        return still_works(data)
    try:
        answer = ended(data, data['output_directory'])
    except Failure as error:
        if error.exit == STILL_WORKS:       # Java ends with 3 when its heap is full. A script would wait for ever.
            error.exit = 1
        raise
    again, why = runs.repeat(data)
    return answer._replace(text=show_text(data, {**answer.data, 'repeat': again, 'no_repeat_because': why}))


def still_works(data, text='', **more):
    row, line = status_row(data)
    return Answer('status', {'runs': [row], 'working': 1, **more}, text + line, next=[command('wait', row['directory'], '--json')], exit=STILL_WORKS)


def logs(arguments, parse):
    parser = reader('logs', 'Show the last lines of the log of a run. Repeated progress lines are shown once.', {'help': NAMES})
    parser.add_argument('--lines', type=stress.positive, default=40, metavar='N', help='how many (default: 40)')
    parser.add_argument('--part', choices=runs.PARTS, help='default: the step that failed or works now')
    options = parse(parser, arguments)
    data = runs.find(options.run, options.output_dir)
    problem = runs.problem(data)
    part, file, lines, total = runs.log(data, problem and problem.code, options.lines, options.part)
    return Answer('logs', {'run': Path(data['output_directory']).name, 'state': data['state'], 'part': part, 'file': file, 'lines': lines, 'lines_total': total},
                  '\n'.join([file, *lines] if file else [f'This run has no text in its {part} log.']))


def cancel(arguments, parse):
    options = parse(reader('cancel', 'Stop a run as Ctrl+C does. Its partial files stay.', {'help': 'folder name, its last part or a path'}), arguments)
    if options.run == 'latest':
        raise Failure('USAGE', 'The latest run can be the run of somebody else, so name the run.', fix='Look for it with "lattora status --json".',
                      next=[command('status', *(['--output-dir', options.output_dir] if options.output_dir else []), '--json')])
    data = runs.find(options.run, options.output_dir)
    folder, problem = Path(data['output_directory']), runs.problem(data)
    if data['state'] in runs.ENDED.values():
        return cancelled(data, False)
    if not runs.here(data):
        raise Failure('NOT_SUPPORTED', f'This run was made on the computer {data["host"]}, so only that computer can stop it.', fix='Run the command there.',
                      run=folder.name)
    if problem.code != 'RUN_LOST':
        if runs.locked(folder, 'runner.lock') is None:
            raise Failure('NOT_SUPPORTED', 'This run cannot be asked to stop, because an older version of Lattora made it or its file system has no locks.',
                          fix='Press Ctrl+C where it works.', run=folder.name)
        data = ask_to_stop(data)
        if runs.works(data):
            return still_works(data, 'The run was asked to stop, but it has not ended yet.\n', changed=False)
    if data['state'] not in runs.ENDED.values():
        ended(data, folder)
    return cancelled(data, data['state'] == 'cancelled')


def leave_request(data):
    """The file that asks a run to stop. The runner finds it in its loop, also when the program that left it has ended."""
    request = Path(data['output_directory'])/shared.CANCEL
    try:
        request.touch()
    except OSError as error:
        if error.errno not in context.READ_ONLY:
            raise
        raise Failure('DATA_FOLDER_READ_ONLY', f'The run cannot be asked to stop, because its folder {request.parent} is read-only here.',
                      fix='Run the command where the folder can be written, for example outside the sandbox.', run=request.parent.name) from error
    return request


def ask_to_stop(data):
    """Leave the request, and give the runner time to stop Java."""
    request = leave_request(data)
    data = runs.follow(data, STOP_SECONDS)
    if not runs.works(data):
        request.unlink(missing_ok=True)
    return data


def cancelled(data, changed):
    row, line = status_row(data)
    return Answer('cancel', {'run': {key: row[key] for key in ('id', 'state', 'exit_code', 'directory')}, 'changed': changed},
                  line + ('' if changed else '\nIt had already ended, so nothing was changed.'), next=[command('results', 'show', row['directory'], '--json')])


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
        text = '\n'.join(presets_table(found) if sys.stdout.isatty() else table([('PRESET', 'PROFILE', 'VMS', 'HOSTS', 'CASES', 'WHAT IT IS'), *(tuple(row.values()) for row in found)]))
        return Answer('presets', {'presets': found, 'total': len(found)}, text)
    profile = next((profile for profile, name in known if name == options.name and options.profile in (None, profile)), None)
    if profile is None:
        raise unknown_preset(options.name, [name for _, name in known])
    config = (dynamic.copied_config(options.name) if profile == 'dynamic' else scenario.preset_config(options.name) if profile == 'scenario'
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
        vms = scenario.vm_count(resolved) if profile == 'scenario' else dynamic.check_traces(resolved, dynamic.bundled_trace(name, resolved))[0]
        hosts = sum(host['count'] for host in resolved['hosts'])
        cases = resolved['replications'] * len(resolved['algorithms' if profile == 'scenario' else 'replanners'])
    return {'name': name, 'profile': profile, 'vms': vms, 'hosts': hosts, 'cases': cases, 'purpose': PURPOSES[name]}


def unknown_preset(name, known):
    close, better = did_you_mean(name, known, 3, .6)
    return Failure('PRESET_UNKNOWN', f'No preset is called "{name}".', value=name, allowed=close or None,
                   fix=better or None)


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
    if answer := planners(options, arguments, True):
        return answer
    ctx = context.get_context()
    output, result = placement_comparison.compare(options, ctx.results if ctx.bundled else None)
    # A run directory on its own has no record of the build.
    data = runs.around(options.directory) or {'state': 'complete', 'validation': 'PASS', 'profile': 'scenario'}
    crowded = 'overloaded_hosts' in (result['your_placement'] or {})
    claims = runs.claims(data, unplaced=any(row['no_placement'] for row in result['algorithms']), resolved=result['resolved'], crowded=crowded and placement_file.called(result['your_placement']))
    percent = lambda value: None if value is None else runs.number(100 * value)
    proven = sum(entry['status'] == 'PROVEN' for entry in result['references'])
    return Answer('compare', {
        'run': str(options.directory), 'validation': 'PASS', 'workloads': len(result['references']), 'proven_workloads': proven, **cpu_sharing.answer(scenario.cpu_of(result['resolved'])),
        'algorithms': [{'name': row['algorithm'], 'cases': row['cases'], 'placed': row['placed'], **({'overloaded_cases': row['cases']} if crowded and row['algorithm'] == algorithm_table.GIVEN else {}), 'proven_placed': row['proven_placed'], 'optimal': row['optimal'],
                        'mean_gap_percent': percent(row['mean_gap']), 'worst_gap_percent': percent(row['max_gap']), 'evaluations': row['evaluations_per_case'],
                        'time_ms_mean': None if row['algorithm'] == algorithm_table.GIVEN else runs.number(row['mean_allocation_wall_ns'] / 1e6)} for row in result['algorithms']],
        'pairs': [{'a': row['algorithm_a'], 'b': row['algorithm_b'], **{key: row[key] for key in placement_comparison.PAIRS[3:]}} for row in result['pairs']],
        **({'your_placement': result['your_placement']} if result['your_placement'] else {}),
        'findings': placement_comparison.findings(result),
        'claims': {**claims, 'say': [*claims['say'], 'A gap is the distance to a proven optimum; null is unknown']},
        'directory': str(output)}, warnings=runs.diagnostic_warnings(data, result['resolved']))


def planners(options, arguments, as_json=False):
    """Find the run that `compare` names. Its answer, if that is a finished dynamic run."""
    try:
        options.directory = existing(options.directory, options.output_dir)
    except Failure as error:
        if as_json or error.code != 'RUN_NOT_FOUND':
            raise
        return None     # The comparison checks the application first, and then says that this is no run.
    data = runs.around(options.directory)
    if data and data['profile'] == 'dynamic' and data['state'] == 'complete':
        return compare_planners(data, arguments)
    if data and data['profile'] == 'tuning' and options.directory == Path(data['output_directory']).resolve():
        return compare_settings(data, arguments)


def compare_planners(data, arguments):
    """Every planner against `None`, from the numbers and by the rules of `results show`, but with more of the replications. It writes no files."""
    if any(argument.split('=')[0] == '--state-limit' for argument in arguments):
        raise Failure('USAGE', '--state-limit is only for scenario runs: a dynamic run has no proven optimum.')
    found = runs.result(data, COMPARED)
    return Answer('compare', {'run': data['output_directory'], 'validation': 'PASS', **{key: found[key] for key in (
        'overall', 'comparisons', 'comparisons_total', 'cautions', 'recorded_cloud', 'claims') if key in found}, 'directory': None}, '\n'.join([dynamic.table(data['results']).rstrip(), *real_vms(found)]),
        runs.diagnostic_warnings(data), [command('report', data['output_directory'], '--json')])


def compare_settings(data, arguments):
    """What a tuning run has compared already. Its parts are scenario runs, and each can be compared with the proven optimums."""
    if any(argument.split('=')[0] == '--state-limit' for argument in arguments):
        raise Failure('USAGE', '--state-limit is only for scenario runs. Name one part of this tuning run to use it.')
    if data['state'] != 'complete':
        raise runs.problem(data)
    found = runs.result(data)
    return Answer('compare', {'run': data['output_directory'], 'validation': 'PASS', **{key: found[key] for key in ('answer', 'use', 'comparisons', 'methods', 'claims')}, 'directory': None},
                  '\n'.join([*tuning_text.lines(found['answer']), '', 'To compare one part with the proven optimums: ' + command('compare', found['parts'][-1]['run_directory'])]),
                  runs.diagnostic_warnings(data), [command('report', data['output_directory'], '--json')])


def report(arguments):
    options = parsed(run_report.parse_args, arguments)
    options.directory = existing(options.directory)
    output = run_report.make(options, say=lambda text: print(text, file=sys.stderr, flush=True))
    run, kind, _ = run_report.locate(options.directory)
    data = {**(runs.around(options.directory) or {}), 'profile': kind}
    resolved = json.loads((run/'config/resolved.json').read_text(encoding='utf-8')) if kind == 'scenario' else data.get('resolved_config') if kind == 'tuning' else {}      # The report has just checked it.
    return Answer('report', {'run': str(options.directory), 'directory': str(output), **cpu_sharing.answer(runs.cpu_of(data, resolved)),
                             'files': {'html': str(output/'report.html'), 'markdown': str(output/'report.md'), 'evidence': str(output/'evidence.json'),
                                       'tables': str(output/'tables')}}, warnings=runs.diagnostic_warnings(data, resolved))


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

READERS = ('start', 'wait', 'logs', 'cancel', 'results', 'status', 'explain', 'presets', 'config', 'inventory', 'placement', 'agent')      # These have one implementation for text and JSON.
COMMANDS = (    # (command, what it does, does it have --json)
    ('lattora', 'Open the terminal app', False),
    ('lattora run --profile PROFILE', 'smoke | explore | research | stress | scenario | dynamic | tuning', True),
    ('lattora start --profile PROFILE', 'The same, but in the background: it goes on after the terminal closes', True),
    ('lattora wait RUN', 'Wait for the result of a run, 100 seconds or --timeout SECONDS', True),
    ('lattora logs RUN', 'Show the last lines of the log of a run', True),
    ('lattora cancel RUN', 'Stop a run', True),
    ('lattora results', 'List runs; "lattora results show RUN" shows one', True),
    ('lattora status [RUN]', 'Show what works now, and the last run that ended', True),
    ('lattora explain RUN|CODE', 'Say why a run failed, or what an error code means', True),
    ('lattora presets [NAME]', 'List the ready examples, or show the configuration of one', True),
    ('lattora config schema|new', 'List every key of a configuration, or make one from options (--placement FILE.csv: your own placement)', True),
    ('lattora validate DIRECTORY', 'Independently validate retained evidence (--replay repeats every search of a large run)', True),
    ('lattora placement RUN', 'Show which VM goes on which host in a finished scenario run', True),
    ('lattora compare DIRECTORY', 'Compare a scenario run with proven optimums, the planners of a dynamic run with no moves, or the settings of a tuning run', True),
    ('lattora report DIRECTORY', 'Turn a finished scenario, dynamic or tuning run into tables, charts and a report', True),
    ('lattora inventory', 'Turn your own VM and host CSV files into a scenario (--placement FILE.csv adds where your VMs run now)', True),
    ('lattora agent', 'Guide for AI agents; "install" and "remove" change their skill file', True),
    ('lattora doctor', 'Check runtime, memory and installation', True),
    ('lattora update [VERSION]', 'Install a stable release (--check to inspect)', False),
    ('lattora rollback', 'Activate the previously installed version', False),
    ('lattora uninstall [--yes]', 'Remove app; retain results and settings', False),
    ('lattora completion SHELL', 'bash | zsh | fish', False),
    ('lattora --version', 'Print version', False))
OF_RUNS = 'wait', 'logs', 'cancel', 'results', 'status', 'explain', 'validate', 'placement', 'compare', 'report'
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


def named(path, output_dir=None):
    """The folder of the run with this name. Anything else stays as it is: the command checks the application first, and then says that this is no run."""
    try:
        found = existing(path, output_dir)
        return path if found == path.resolve() else found
    except Failure as error:
        if error.code != 'RUN_NOT_FOUND':
            raise
        return path


def blamed(error, arguments):
    """What a command about a run can raise only because a value of the record has a wrong type or size: then it is the Failure of a damaged run, not a bug.
    Any other error stays what it is, with its own text."""
    wrong = isinstance(error, WRONG) or type(error) is ValueError and 'not JSON compliant' in str(error)      # A number that JSON does not have.
    if arguments[:1] and arguments[0] in OF_RUNS and wrong:
        parser = argparse.ArgumentParser(add_help=False, exit_on_error=False)
        parser.add_argument('--output-dir')
        with suppress(Exception):
            options, rest = parser.parse_known_args(arguments[1:])
            for argument in rest:
                with suppress(Exception):
                    return runs.damaged(runs.find(argument, options.output_dir), error)
    return error


def main(name, arguments, as_json):
    """Answer one command. Without an answer it has written its result itself. The caller turns every error into text or JSON."""
    if name in READERS:
        parse = lambda parser, given: (parsed if as_json else asked)(parser.parse_args, given)
        answer = {'start': start, 'wait': wait, 'logs': logs, 'cancel': cancel, 'results': results, 'status': status, 'explain': explain, 'presets': presets,
                  'config': lattora_config.config, 'inventory': lattora_config.inventory, 'placement': placement, 'agent': agent}[name](arguments, parse)
    else:
        answer = {'run': run, 'validate': validate, 'compare': compare, 'report': report, 'doctor': doctor}[name](
            arguments if name == 'run' else [argument for argument in arguments if argument != '--json'])
    return show(answer, as_json) if answer else 0
