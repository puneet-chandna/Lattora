"""What the app says about a run: the plan before it, the answer after it, and the reason when it failed."""
from dataclasses import dataclass, field
import re
import shutil
import textwrap

from rich.text import Text

import cpu_sharing
from lattora_cases import waiting
from lattora_json import CODES
from algorithm_table import GIVEN, SEARCHES
from lattora_names import both_ends, called, METHODS, PLANNERS, RULES, lasted, spoken
from lattora_picture import busy, missing_sign
import lattora_runs as runs
from placement_file import ROUNDED, ROUNDS
import recorded_cloud
import scenario_runner as scenario
from tuning_runner import EVALUATION, TUNED, TUNING

BEYOND = 'The line beside a host: what is above its real cores.'
OVER = 'is CPU that a host does not have.'
LATE = .01      # A search whose second half still saved so much was stopped, not finished.


def assumed(cpu, short=False):
    """[(what the numbers of a run assume, is it a warning)]: it belongs beside them, because it decides if they mean anything for real servers."""
    if not cpu:
        return []
    return [((cpu_sharing.brief if short else cpu_sharing.sentence)(cpu), False), *((text, True) for text in (cpu_sharing.brief_warnings if short else cpu_sharing.warnings)(cpu))]


def assumed_in(scene, short=False):
    """The same for a finished run."""
    return [((recorded_cloud.brief if short else recorded_cloud.use)(scene.cloud), True)] if scene.cloud else assumed(scene.cpu, short)


def plan(options, resolved):
    """What a run is going to do, in the order in which it does it."""
    cpu = scenario.cpu_of(resolved) if options.profile in ('scenario', 'tuning') else None
    if options.profile == 'scenario':
        sets, names = resolved['replications'], resolved['algorithms']
        vms = resolved['vms']
        first, second = f'{vms["count"] if isinstance(vms, dict) else len(vms):,} VMs are waiting', f'on the same {len(waiting(resolved).capacity):,} hosts'
    elif options.profile == 'dynamic':
        sets, names = resolved['replications'], resolved['replanners']
        first, second = f'{resolved["horizon_ms"] / 3600000:g} hours of arriving VMs', f'on the same {len(waiting(resolved).capacity):,} hosts'
    elif options.profile == 'tuning':
        tuned = [name for name in resolved['algorithms'] if name in TUNED]
        return (f'{resolved["replications"]:,} different sets of VMs', '  to try every setting.', '', f'{resolved["replications"]:,} new sets', '  to test what was best.', '',
                *textwrap.wrap(', '.join(tuned), 34), *([f'  {cpu_sharing.label(cpu)}.'] if cpu else []), '', 'Then a second program', '  checks every result.')
    elif options.profile == 'stress':
        sets, names, first, second = options.replications, ('HO', 'GA', 'FirstFit', 'BestFit'), f'{options.vms:,} VMs are waiting', f'on the same {options.hosts:,} hosts'
    else:
        return 'The frozen workloads', '', 'HO, GA, FirstFit and BestFit', '  place the same VMs.', '', 'Then a second program', '  checks every result.'
    named = textwrap.wrap(', '.join(map(called, names)), 34)
    return (first, *([f'  {sets:,} different sets of them.'] if sets > 1 else []), *([f'  {cpu_sharing.label(cpu)}.'] if cpu else []), '', *named,
            f'  {"each" if len(names) > 1 else "alone"} {second}.', '', 'Then a second program', '  checks every result.')


def method(scene, key, short=False):
    """What the chosen algorithm does. A search that was still getting better when its tries were used up says so, because then its result says little about it."""
    name = key[-1]
    if scene.day:
        return f'{name}: {PLANNERS.get(name, "a planner")}.'
    if name == GIVEN and (case := scene.cases[key]).worst:
        host = case.worst[0]
        return f'Work on {case.called(host)} takes up to {cpu_sharing.text(case.load[host][0])} times as long, if all its VMs slow down equally.'
    tries, text = scene.tries_of(key), METHODS.get(name, 'an algorithm')
    if not tries or tries == 1:
        return f'{called(name)}: {text}.'
    text = f'{name}: {tries:,} tries.' if short else f'{name}: {text}, {tries:,} tries.'
    last, gain = scene.improved.get(key, (None, 0))
    if gain >= LATE and short:
        text = f'{name}: {tries:,} tries, too short. The second half still saved {100 * gain:.1f} %.'
    elif gain >= LATE:
        text += f' The second half still saved {100 * gain:.1f} %: too short to show what {name} can do.'
    elif last:
        text += (f' Nothing better after try {last:,}.' if last <= tries / 2 or not gain else f' The second half saved {"only " + format(100 * gain, ".1f") if gain >= .001 else "less than 0.1"} %.')
    if name not in RULES and (lost := scene.lost_to(key)):          # So that nothing is excused.
        text += f' {lost[0]} {"reached a better score" if lost[1] else "did better"}{" on average" if len(scene.fair(key[0]).sets) > 1 else ""}{"" if short else " with one try"}.'
    return text


STAGES = {'preflight': 'Checking this computer', 'build': 'Checking the engine', 'workloads': 'Drawing the VMs of every workload', 'configuration': 'Reading the experiment', 'validation': 'Checking the result a second time'}


PARTS = {TUNING: 'Trying every setting', EVALUATION: 'Testing the choice on new sets of VMs'}      # Of a tuning run.


def working(now, elapsed):
    """(what a run does now, the facts about it, the share that is done or None, its step). `now` is a Following, or None before there is a folder."""
    stage = (now.stage if now else '') or 'preflight'
    name, checks = stage.partition('-validation')[0], stage.endswith('validation')
    active, busy = ((now.now.get('current_case') or {}) if now else {}), now and now.group == name and not checks
    title, facts, share = STAGES.get('validation' if checks else name) or 'Starting the engine', [lasted(elapsed) if elapsed >= 10 else f'{elapsed:.0f} s'], 1 if checks else None
    if busy:
        title = f'{active["algorithm"]} is looking for a better place' if active.get('algorithm') in ('HO', 'GA') else 'Placing the VMs'
        if now.profile == 'dynamic':
            title = f'{active.get("replanner", "The planner")} runs through the day' if active else 'Running through the day'
        elif name.startswith('calibration'):
            title = f'A small trial first, with {name.partition("-")[2]} VMs'
        elif name in PARTS:
            title = PARTS[name]
        if active.get('horizon_ms'):
            facts.insert(0, f'{active.get("time_ms", 0) / 3600000:.1f} of {active["horizon_ms"] / 3600000:g} simulated hours')
    if busy or name in PARTS:
        done, total, tried, expected = now.counts()
        if expected and tried:
            facts.insert(0, f'{tried:,} of {expected:,} placements tried')
        if total:
            facts.insert(0, f'{done:,} of {total:,} cases')
        share = min(1, tried / expected) if expected else done / total if total else None
    return title, facts, share, 'check' if checks else 'search' if busy else 'start'


# What a run found

def comparison(scene, key):
    """(the heading, a row for each algorithm, [(algorithm, why it has no row or not all of them)], what else must be said with the numbers). The least energy is first.
    A row is (name, energy in kJ, that as a text, how it compares, what else is worth knowing). Only sets and days that all of them finished count."""
    if scene.cloud:
        return (recorded_cloud.energy_title(scene.cloud), [(name, kwh, f'{kwh:,.0f} kWh', '' if percent is None else change(-percent), note) for name, kwh, percent, note in recorded_cloud.steps(scene.cloud)],
                [], [])
    unit = 'day' if scene.day else 'workload'
    workload = None if scene.day else key[0] if key else scene.result['algorithms'][0]['workload']
    fair = scene.fair(workload)
    sets, rows, warned = len(fair.sets), [], []
    title = 'No comparison' if not sets else 'Energy' if fair.of <= 1 and not scene.day else (
        'Energy, ' + ('mean of ' if sets > 1 and not scene.day else '') + (f'{sets:,} of ' if sets < fair.of else '') + spoken(fair.of, unit))
    if scene.day:
        lost = [(name, f'not the same VMs finished{"" if fair.of == 1 else " on any day"}') for name, days in fair.have.items() if not days]
    else:
        lost = [(name, 'no placement' + (f' for {spoken(fair.of - len(found), unit)}' if found or fair.of > 1 else '')) for name, found in fair.have.items() if len(found) < fair.of]
    lost = [(name, why) for name, why in lost if name != GIVEN or not scene.crowded]
    for name, kj, percent in fair.rows:
        if scene.day:
            total = fair.totals[name]
            more, note = '' if name == 'None' else change(percent), f'{spoken(total["moves_done"], "move")}, {spoken(total["boots"], "host start")}'
        else:
            used = [scene.cases[workload, number, name].used for number in fair.sets if (workload, number, name) in scene.cases] or [0]
            more = '' if len(fair.rows) == 1 else 'equal' if all(other == 0 for *_, other in fair.rows) else 'least' if percent == 0 else change(percent)
            note = (f'{min(used):,} to {max(used):,} hosts' if max(used) > min(used) else spoken(max(used), 'host')) + ' in use'
        rows.append((name, kj, f'{kj:,.1f} kJ' if kj < 1e5 else f'{kj / 1000:,.1f} MJ', more, note))
    if not sets and any(fair.have.values()):
        warned.append(f'No {unit} was finished by all of them{" with the same VMs" if scene.day else ""}, so their energy cannot be compared.')
        lost = [(name, f'{"compares on" if scene.day else "placed"} {len(found):,} of {spoken(fair.of, unit)}') for name, found in fair.have.items() if name != GIVEN or not scene.crowded]
    elif 0 < sets < fair.of:
        warned.append(f'Only {"days on which every VM ended the same way" if scene.day else "workloads that all of them placed"} are compared.')
    if uneven := [f'{name} {pair["work_done_mean_absolute_difference_percent"]:,.1f} %' for name, pair in fair.pairs.items() if 'UNEQUAL_PROGRESS' in pair['cautions']]:
        warned.append(f'The work done differs too: {", ".join(uneven)}.')
    if not scene.day and scene.crowded:         # It has a placement, so it must not look as if it had none, and never like the least energy.
        over = max(len(case.worst) for case in scene.cases.values())
        lost.insert(0, (GIVEN, f'{"overloads " + spoken(over, "host") if over else "is not simulated"}, so it has no energy'))
    return title, rows, lost, warned


def chosen(scene, key):
    """The name of the row that belongs to the picture."""
    return key and (recorded_cloud.label(scene.cloud, key[-1]) if scene.cloud else key[-1])


def overloaded(case):
    """(the heading, [(host, percent of its CPU)] the worst first) of an overloaded placement."""
    heading = 'Overloaded or at the limit' if case.worst and case.full else 'Overloaded hosts, the worst first' if len(case.worst) > 1 else 'The overloaded host' if case.worst else 'At the limit through the rounding'
    return heading, [(case.called(host), case.load[host][0]) for host in (*case.worst, *case.full)]


def load_bar(percent, worst, width, c):
    """What the VMs of a host need, next to those of the worst one. The first part, as far as the host has CPU, is equally long for all."""
    has = max(1, min(width - 1, round(width * 100 / max(worst, 100))))
    more = min(width - has, max(1, round(has * (percent - 100) / 100))) if percent > 100 else 0
    return Text.assemble(('▄' * has, c['low']), (('▄' if missing_sign(c) == '▒' else '!') * more, c['error']), ' ' * (width - has - more))


def change(percent):
    """A difference in percent, as short as its size allows."""
    if percent is None:
        return ''
    if percent == 0:
        return 'equal'
    return f'{percent:+,.0f} %' if percent > 10 else f'{percent:+.1f} %' if abs(percent) >= .1 else f'{percent:+.2f} %'


def checked(scene, key=None):
    """What the second program did, and what the result is not."""
    replay = scene.result['claims'].get('replay')
    again = 'Every plan was made again.' if scene.day else 'Every search was repeated.' if scene.words or any(algorithm in SEARCHES for *_, algorithm in scene.cases) else 'Every placement was checked again.'
    return ('Checked by a second program', again if replay == 'full' else
            'The recorded rows were checked.' if replay == 'partial' else 'The recorded numbers agree.', 'Your placement is not simulated.' if scene.cases and key and scene.cases[key].load else 'A simulation of these VMs only.')


# A run that failed

@dataclass
class Trouble:
    title: str
    said: str
    help: str
    bars: list = field(default_factory=list)      # (label, amount, its text). The first is what was needed.
    calm: bool = False                            # Somebody wanted it, so it is no error.
    hosts: list = field(default_factory=list)     # (name, percent of its CPU, the percent of that which its VMs get) of all hosts that the placement of the user fills too much, the worst first.


KINDS = {'ram_mib': ('memory', 1024, 'GiB'), 'storage_mib': ('disk', 1024, 'GiB'), 'bw_mbps': ('network', 1000, 'Gbit/s'), 'pes': ('cores', 1, 'cores'), 'mips': ('computing power', 1, 'MIPS')}
# (title, what helps here). The other codes use their own texts.
TROUBLES = {
    'INFEASIBLE': ('These VMs cannot fit on these hosts', 'Use more or larger hosts, or fewer or smaller VMs.'),
    'NO_PLACEMENT': ('No host was found for some VM', 'Use more or larger hosts, a longer search or another algorithm.'),
    'MEMORY_LOW': ('Not enough free memory for Java', 'Close other programs, then press a to try again.'),
    'DISK_LOW': ('The disk is full', 'Free some space, then press a to run it again. Your other runs are safe.'),
    'DATA_FOLDER_READ_ONLY': ('The results cannot be written', 'Allow writing in this folder, or start Lattora with --output-dir and another folder.'),
    'CANCELLED': ('This run was stopped', 'Press a to run it again from the start.'),
    'TIME_LIMIT': ('The time limit ended this run', 'Give it a longer time limit, or make the run smaller.'),
    'RUN_NOT_FOUND': ('This run is gone', 'Its folder was deleted or moved while it was shown here. Press a to run it again.'),
    'RUN_LOST': ('This run was killed', 'Press a to run it again from the start.'),
    'RUN_NOT_COMPLETE': ('This run has no end', 'Look on the computer that made it, or press a to run it here.'),
    'RUN_MOVED': ('This run was moved', 'Put its folder back where it was made. It is not damaged.'),
    'VALIDATION_FAILED': ('The second program does not agree', 'Do not use the numbers of this run. Press l to read what the check found.'),
    'ENGINE_FAILED': ('The engine stopped with an error', 'Press l to read its log.'),
    'CONFIG_INVALID': ('This file has a mistake', 'Correct it in the file, then start again. "lattora config schema scenario" lists every key.'),
    'CONFIG_UNREADABLE': ('This file cannot be read', 'Check the path, and that the file holds JSON.'),
    'INSTALL_DAMAGED': ('Files of Lattora are missing or changed', 'Run "lattora uninstall", then install it again. Results and settings stay.'),
    'JAVA_MISSING': ('Java 21 was not found', 'Press F5: the setup can install it for this project only.')}


def shortage(message):
    """(what is missing, how much the VMs need, how much the hosts have, the overcommit or the use of the CPU that was counted), when the engine says so."""
    found = re.search(r'total (\w+) demand (\d+) exceeds total host \w+ capacity (\d+)(?: at (overcommit\.cpu|utilization) ([\d.]+))?', message)
    return (KINDS[found[1]], int(found[2]), int(found[3]), (found[4], found[5].rstrip('.')) if found[4] else None) if found and found[1] in KINDS else None


def sentence(text):
    text = text.strip().rstrip('.')
    start = text[:1] if re.match(r'\w+[._]\w', text) else text[:1].upper()       # The name of a key stays as it is written in the file.
    return start + text[1:] + '.' if text else ''


def elsewhere(helps):
    """The same help on a page that is not the one of the run, where its keys do nothing."""
    helps = re.sub(r'(?<![\w])([Pp])ress a to (?:try again|run it again(?: from the start)?|run it here)', lambda found: f'{"S" if found[1] == "P" else "s"}tart it again', helps)
    return re.sub(r'(?<![\w])([Pp])ress l to', lambda found: f'{"O" if found[1] == "P" else "o"}pen the run and press l to', helps)


def trouble(problem, data=None, came=None):
    """How to show a Failure. `came` is how far the run came: (finished cases, all cases)."""
    code, details = problem.code, problem.details
    title, helps = TROUBLES.get(code, ('This run did not finish' if data else 'This run could not start', problem.fix))
    found = Trouble(title, sentence(problem.message), helps, calm=code == 'CANCELLED')
    short = shortage(problem.message)
    if code == 'INFEASIBLE' and short:
        (name, unit, word), need, there, (key, value) = *short[:3], short[3] or ('', '')
        amount = lambda number: (f'{number:,} ' if unit == 1 else f'{number / unit:,.1f} ') + word
        found.said = f'All hosts together have too {"few" if name == "cores" else "little"} {name}' + {'overcommit.cpu': f', also with overcommit {value}:1', 'utilization': f' for VMs at {float(value or 0):.0%} CPU load'.replace('%', ' %')}.get(key, '') + '.'
        if ROUNDED in problem.message:
            found.title, found.said = 'Only the rounding is too much for these hosts', sentence(problem.message.partition(': replication ')[0])
        found.bars = [('After rounding' if ROUNDED in problem.message else 'The VMs use' if key == 'utilization' else 'The VMs need', need, amount(need)), ('May be promised' if key == 'overcommit.cpu' else 'The hosts have', there, amount(there))]
    elif code == 'MEMORY_LOW' and isinstance(details['value'], int):
        need = int(re.match(r'\d+', details['allowed'])[0])
        found.said = 'Java was not started, because it could run out of memory in the middle.'
        found.bars = [('Java needs', need, f'{need:,} MiB'), ('Free were', details['value'], f'{details["value"]:,} MiB')]
        if need > 3072:
            found.help = 'Close other programs, or give Java less memory with F5. Then press a to try again.'
    elif code == 'DISK_LOW':
        found.said = 'The run could not write its files.' + (f' {shutil.disk_usage(data["output_directory"]).free / (1 << 30):,.1f} GiB are free now.' if data and data.get('output_directory') else '')
    elif code == 'TIME_LIMIT':
        found.said = 'It used all the time that --time-limit allows.'
    elif code == 'CANCELLED':
        found.said = 'Somebody stopped it: in the app, with Ctrl+C or with "lattora cancel".'
    elif code == 'VALIDATION_FAILED' and data and data.get('validation') == 'PASS':
        found.title, found.help = 'The files of this run have changed', 'Do not use its numbers. Press a to run it again.'
    elif code == 'RUN_LOST':
        found.said = 'The computer went off, something ended the program that ran it, or the disk was full.'
        if 'The disk is full' in problem.message:
            found.said, found.help = problem.message, TROUBLES['DISK_LOW'][1]
        if 'still works' in problem.message:
            found.said, found.help = problem.message, problem.fix.replace(CODES[code].fix, found.help)
    elif code == 'CONFIG_INVALID' and details['allowed'] and str(details['allowed']) not in problem.message:
        found.said += f' Allowed: {details["allowed"]}.'
    elif code == 'ENGINE_FAILED' and problem.fix != CODES[code].fix:       # The cause is known.
        found.said, found.help = 'Java needed more memory than it may use.', 'Give Java more memory with F5, or make the run smaller.'
    _, mark, own = problem.fix.partition('Your placement (Given)')
    if code == 'INFEASIBLE' and mark:           # Which hosts are too full is known, although nothing can run.
        found.hosts = [(host.get('name') or f'Host {host["id"] + 1} (id {host["id"]})', host['cpu_percent'], host['vms_get_percent']) for name in ('overloaded_hosts', 'hosts_at_limit') for host in problem.more.get(name, ())]
        found.said += ' Your placement' + (re.split('[:.] ', own)[0] + '.' if found.hosts else own)       # The list says the rest.
    if not found.bars and came and came[1]:
        done, total = came
        found.bars = [('Finished', done, f'{done:,} of {spoken(total, "case")}'), ('', total, '')]
        if data and (took := runs.seconds(data)):
            found.said += f' It worked for {lasted(took)}.'
        found.said += ' The files of the finished cases are kept, but they are no result.' if done else ' No case was finished.'
    return found


def trouble_text(found, c, width):
    """The reason and its bars. The part that is missing has the colour of an error; how far a run came has not."""
    text = Text(found.said, c['muted'])
    if not found.bars:
        return text
    room = max(8, width - 32)
    (first, one, said), (second, two, other) = found.bars
    if not second:
        done = round(room * one / two)
        return text.append_text(Text.assemble((f'\n\n{first:<16}', c['muted']), ('█' * done, c['high']), ('█' * (room - done), c['panel']), (f'  {said}', c['text'])))
    held = min(room, round(room * two / one))
    return text.append_text(Text.assemble((f'\n\n{first:<16}', c['muted']), ('█' * held, c['high']), ('▒' * (room - held), c['error']), (f'  {said}\n\n', c['text']),
                                          (f'{second:<16}', c['muted']), ('█' * held, c['line']), (' ' * (room - held), c['text']), (f'  {other}', c['text'])))


def hosts_text(found, c, width):
    """Every host that a placement fills too much, with the same bars as a result has."""
    size = min(max(len(name) for name, *_ in found.hosts), max(8, width - 27))        # The whole name is worth more than a long bar: nothing else says which host it is.
    room = max(4, width - size - 23)
    return Text('\n').join(Text.assemble((f'{both_ends(name, size):<{size}}  ', c['text']), load_bar(percent, found.hosts[0][1], room, c), (f'{percent:>6,} %', f'bold {c["error"]}' if percent > 100 else c['muted']),
                                         (f'  get {get:>3} %' if percent > 100 else '  at its limit', c['muted']), no_wrap=True) for name, percent, get in found.hosts)


def headline(scene, key=None, short=False):
    """(the answer in one sentence, the facts below it)."""
    if runs.works(scene.data):
        return 'This run works now', 'Open it to watch.'
    if scene.problem:
        found = trouble(scene.problem, scene.data)
        return found.title, found.said
    if scene.words:
        return scene.words['title'], scene.words['why'] + ('' if short else ' ' + scene.words['how_sure'])
    if scene.day:
        replication, planner = key or (0, scene.day.names[-1])
        lit, day = scene.day.lit((replication, planner)), f'on day {replication + 1}' if scene.day.replications > 1 else 'on average'
        if scene.cloud:
            return recorded_cloud.title(scene.cloud), '\n'.join(recorded_cloud.answer(scene.cloud)[:None if key else 2])           # A list of runs has room for the start of it only.
        fair, busy = scene.fair(None), f'{lit:.1f} of {len(scene.day.hosts)} hosts'
        saving, pair = fair.percent(planner), fair.pairs.get(planner)
        if planner == 'None' or saving is None:
            why = 'Every VM stays where it was placed first' if planner == 'None' else 'No day is left on which every planner finished the same VMs, so the energy cannot be compared' if fair.have[planner] else \
                f'Not the same VMs finished as without moves{"" if fair.of == 1 else ", on any day"}, so the energy cannot be compared'
            return f'{planner}: {busy} are busy {day}', why
        total, signed, uneven = fair.totals[planner], pair['work_done_difference_percent'], pair['work_done_mean_absolute_difference_percent'] or 0
        sets, other = len(fair.sets), scene.day.lit((replication, scene.day.names[0]))
        days = f'In {"these" if sets > 1 else "this"} {spoken(sets, "simulated day")} only. ' if sets == fair.of else f'In {sets:,} of {spoken(fair.of, "simulated day")}: only there every VM ended the same way. '
        days += 'Others can differ.' if short else 'Other VMs, hosts or days can give another answer.'
        # The signs of several days can cancel each other out, so the size of the difference counts, as in the reports.
        work = 'the same work done' if uneven < .005 else f'{uneven:.2f} % {"less" if signed < 0 else "more"} work done' if sets == 1 or abs(abs(signed) - uneven) < .005 else f'work done {uneven:.2f} % apart, day by day'
        unequal = 'UNEQUAL_PROGRESS' in pair['cautions']
        return ((f'{planner} needs {abs(saving):.1f} % {"less" if saving < 0 else "more"} energy than no moves' if abs(saving) >= .05 else f'{planner} needs as much energy as no moves') + (', but the work differs too' if unequal else ''),
                days + (f'\nThe work done differs by {uneven:.2f} %{" a day" if sets > 1 else ""}, so part of the difference is not saved energy.' if unequal else '') + '\n' +
                '   '.join((spoken(total['moves_done'], 'move'), *([] if unequal else [work]), f'{busy} busy' + (f' {day}, without moves {other:.1f}' if not short else ''))))
    if not scene.cases:
        return 'No algorithm found a place for every VM', 'Use more or larger hosts, a longer search or another algorithm.'
    key = key or scene.best()
    case, watts, energy = scene.cases[key], scene.power_of(key), scene.energy_of(key)
    off = len(case.hosts) - case.used
    if case.load:
        return crowded(scene, case, short)
    if case.algorithm == GIVEN and 'your_placement' in scene.result:
        said = scene.result['your_placement']['text'].replace('Your placement (Given) uses', 'It uses')
        return f'Your placement uses {case.used:,} of {len(case.hosts):,} hosts for {len(case.places):,} VMs', '. '.join(part for part in said.partition(' The watts are')[0].split('. ') if 'equally good' not in part) + ' What it assumes: see the details.' if short else said
    return (f'{called(case.algorithm)} uses {case.used:,} of {len(case.hosts):,} hosts for {len(case.places):,} VMs',
            '   '.join(part for part in (f'{off:,} {"is" if off == 1 else "are"} {"off" if case.empty == "off" else "idle"}' if off else 'every host is in use', f'{watts:,.0f} W predicted' if watts else '',
                                       f'{energy:,.1f} kJ simulated' if energy else '') if part))


def crowded(scene, case, short):
    """The answer for a placement that overloads a host: which one, by how much, why there are no watts, and what can be had without it."""
    better, total, count = scene.result['your_placement']['better'], f'{len(case.hosts):,}', len(case.worst)
    if count:
        percent, get = case.load[case.worst[0]]
        title = f'Your placement overloads {count:,} of {total} hosts'
        said = [(f'The VMs on {case.called(case.worst[0])} need' if count == 1 else f'The worst is {case.called(case.worst[0])}: its VMs need') + f' {percent:,} % of its CPU and get {get} % of that.',
                'No watts: an overloaded host looks cheaper than it is.' if short else 'Your placement has no watts and no energy, because an overloaded host looks cheaper than it is.']
    else:
        title, name = f'Your placement has {len(case.full):,} of {total} hosts at {"its" if len(case.full) == 1 else "their"} limit, only through the rounding', case.called(case.full[0])
        said = [f'No host is overloaded{": the VMs on " + name if len(case.full) == 1 else ". The fullest is " + name + ": its VMs"} really need {case.real} % of its CPU. But {ROUNDS}, so it cannot simulate your placement, and there are no watts.']
    fits = 'without overload' if count else 'that fits after the rounding'
    said.append(f'{called(better["algorithm"])} found the best placement {fits}: {spoken(better["hosts_in_use"], "host")}, {better["power_w"]:,.0f} W.' if better else
                f'Add another algorithm, such as FirstFit, to see what a placement {fits} needs.' if len(scene.result['algorithms']) == 1 else f'No algorithm found a placement {fits}, but that is no proof that none exists.')
    return title, ' '.join(said)


def lengths(amounts, width, parts):
    """The length of each bar in parts of a cell. Bars that are one percent or more apart never look equal, although a part is wider than that in a small window."""
    most = max(amounts, default=1)
    found = [max(1, round(amount / most * width * parts)) for amount in amounts]
    order = sorted(range(len(amounts)), key=lambda place: amounts[place])
    for less, more in reversed(list(zip(order, order[1:]))):
        if amounts[more] >= 1.01 * amounts[less] and found[less] >= found[more] > 1:
            found[less] = found[more] - 1
    return found


def bar(length, width, c, chosen, thin=False):
    """A bar from zero. A thin one leaves air above it and has half cells, a thick one has eighths."""
    text = '▄' * (length // 2) + '▖' * (length % 2) if thin else '█' * (length // 8) + ' ▏▎▍▌▋▊▉'[length % 8].strip()
    return Text(text + ' ' * (width - len(text)), c['warm'] if chosen else c['faint'])


def servers(scene, key):
    """What the picture of a run with the VMs of `recorded-cloud` needs: the time, the day without moves and that of the chosen planner, its name, the fewest and the most servers of all planners,
    and whether this planner saved something."""
    day = scene.day
    if not scene.reach:
        found = [value for name in day.names for value in busy(day.rows[0, name], day.horizon, 240)]
        scene.reach = min(found), max(found)
    return day.horizon, [day.rows[0, name] for name in dict.fromkeys(('None', key[-1])) if name in day.names], f' ({key[-1]})', scene.reach, recorded_cloud.less(scene.cloud, key[-1])


def scale(first, width):
    """What stands directly below the days if the scale does not start at 0: the longest of these lines that has room, or none."""
    return [line for line in (f'The scale starts at {first:,} servers, not at 0.', f'The scale starts at {first:,}.') if first and len(line) <= width][:1]
