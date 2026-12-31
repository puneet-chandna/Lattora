"""Find the population for a search on one set of workloads, and test the choice on another set that was not used for it.

The configuration is an ordinary scenario. Its `optimizer` is the default setting and gives the number of tries, `replications` is the
number of workloads in each set, and `algorithms` says what is tuned. Every setting gets the same workloads and about the same number of
tries. All workloads and rules are fixed in plan.json before the first run, and the choice is in selection.json before the first test.
A plan with many workloads takes minutes to draw, so before the start only as many are drawn as take a moment, and the run draws the rest.
Each part is an ordinary scenario run. tuning_validator checks all of this with its own code.
"""
import argparse
from copy import deepcopy
import csv
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import io
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time

from algorithm_table import GIVEN, RULES
import lattora_context
from lattora_context import CodedError
import report_stats as stats
import research_runner as shared
import scenario_runner as scenario
import tuning_text

ROOT = scenario.ROOT
PHASE = 'tuning'
VERSION = 1
PRESETS, preset_config = scenario.PRESETS, scenario.preset_config
TUNING, EVALUATION = SETS = 'tuning', 'evaluation'      # Part of the names of the configurations, and so of every seed.
TUNED = ('HO', 'GA', 'RuleStartHO')     # For RandomSearch and RandomRepair the population only changes the number of tries.
MAX_NAME = 64 - len('.' + EVALUATION)
LEAST_USED_PERCENT = 90
MAX_POPULATIONS = 20
FACTORS = Fraction(1, 5), Fraction(1, 2), Fraction(2), Fraction(6)
TIE_PERCENT = 1e-9
MEASURE = 'objective_score'
IMPOSSIBLE = 'No placement can exist for one of the workloads: '
FILES = PLAN, SELECTION, RESULT = 'plan.json', 'selection.json', 'result.json'
TIME_LIMIT_SCOPE = 'drawing the workloads, all runs and their checks; excludes build/tests'
LOOK_ITEMS, LOOK_PAIRS = 30_000, 400_000       # How many VMs and hosts are drawn before the start, and how many pairs of both are tried there. Together under half a second.
LOOK_SECONDS, SEARCH_SECONDS = .3, 10       # How long other tuning runs are searched before the start, and in the run.
RULES_OF_CHOICE = (
    'For each algorithm: the setting that left the fewest workloads without a placement. Then the lowest mean difference to its own default, in percent of the '
    'objective score, on the workloads that all its settings placed. If equal up to rounding: the default, then fewer tries, then the smaller population.',
    'Best tuned algorithm: the same two steps for the chosen settings, with the default of the first algorithm to compare with. If equal: the first in the list.',
    'Best simple rule: the same two steps for the simple rules, with FirstFit to compare with.')
RULES_OF_TEST = (
    'These can be recommended: the default of the first algorithm, the best tuned algorithm, the chosen setting of the first algorithm, and the best simple rule. Each of them is '
    'compared with each other one, and each chosen setting with the default of its algorithm. What is the same is compared only once. All comparisons are corrected together.', *stats.RULES)
RULES_OF_USE = (
    'Only those that left the fewest workloads without a placement can be used. The first of them is used, in this order: the default of the first algorithm, the best '
    'tuned algorithm, the chosen setting of the first algorithm, the best simple rule.',
    'As long as another of them is reliably better than the one that is used, that one is used instead. If several are, the first in the same order.',
    'If this leads back to one that was used before, the comparisons contradict each other, and the one that was used first stays.')


# Settings

def iterations_for(population, tries):
    """The most iterations that do not need more than so many tries."""
    return (tries - population) // (3 * population)


def tries_of(population, iterations):
    return population + 3 * population * iterations


def usable(population, tries):
    """Does this population have a number of iterations that uses nearly all tries?"""
    iterations = iterations_for(population, tries)
    return iterations >= 1 and 100 * tries_of(population, iterations) >= LEAST_USED_PERCENT * tries


def around_default(default, tries):
    """About five populations around the default, each moved a little to where it uses the most tries."""
    found = {default}
    for factor in FACTORS:
        target = default * factor
        wide = min(1000, max(1, Fraction(15, 100) * target))
        near = [number for number in range(2, int(target + wide) + 1, 2) if number >= target - wide and usable(number, tries)] if target < 1_000_000 else []
        if near:
            found.add(max(near, key=lambda number: (tries_of(number, iterations_for(number, tries)), -abs(number - target), -number)))
    return sorted(found)


def population_list(text):
    """What --populations gives. The order means nothing, so 18,4 is the same experiment as 4,18."""
    if not re.fullmatch(r'[0-9]{1,10}(,[0-9]{1,10})*', text):
        raise argparse.ArgumentTypeError('must be numbers with commas between them, such as 4,10,20')
    found = [int(number) for number in text.split(',')]
    if len(set(found)) != len(found):
        raise argparse.ArgumentTypeError('has a number twice')
    if len(found) > MAX_POPULATIONS:
        raise argparse.ArgumentTypeError(f'must have at most {MAX_POPULATIONS} numbers')
    return sorted(found)


def nearest(population, tries):
    """(the next smaller, the next larger usable population), None if there is none. A small one next to it is nearly always usable. If not, only few numbers of iterations are possible,
    and for each of them the usable populations are one range."""
    def ends(iterations):
        """The least and the largest even population that can be used with so many iterations."""
        least, largest = -(-LEAST_USED_PERCENT * tries // (100 * (1 + 3 * iterations))), tries // (1 + 3 * iterations)
        return max(2, least + least % 2), largest - largest % 2
    below, above = (number if number > 1 and usable(number, tries) else None for number in (population - 2, population + 2))
    iterations = max(1, iterations_for(population, tries))
    for more in range(iterations, 0, -1) if not above else ():        # A larger population has fewer iterations.
        least, largest = ends(more)
        if max(least, population + 2) <= largest:
            above = max(least, population + 2)
            break
    while not below and population > 2 and tries_of(2, iterations) <= tries:
        least, largest = ends(iterations)
        if least <= min(largest, population - 2):
            below = min(largest, population - 2)
        iterations += 1
    return below, above


def refuse_unusable(population, default, tries):
    if population < 2 or population % 2:
        raise scenario.ConfigError(f'--populations: {population} is not possible, because a population must be an even number of at least 2')
    if population == default or usable(population, tries):
        return
    below, above = nearest(population, tries)
    near = ' or '.join(str(number) for number in (below, above) if number)
    raise scenario.ConfigError(f'--populations: {population} cannot use at least {LEAST_USED_PERCENT} % of the {tries:,} tries that the default has, so it would not be a fair '
                               'comparison' + (f'. The nearest that can: {near}' if near else ''))


# The plan

def workload_hash(inputs):
    """What an algorithm sees of a workload. The `scenario_sha256` of a run also has the run time of each VM, which no algorithm sees."""
    return hashlib.sha256(json.dumps([inputs['hosts'], inputs['vms']], sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def part_config(request, part, algorithms, population, iterations):
    """The scenario of one part. Only the name, the algorithms and the optimizer differ from that of the user."""
    return {**request, 'name': f'{scenario.resolve_config(request)["name"]}.{part}', 'algorithms': list(algorithms),
            'optimizer': {'population': population, 'iterations': iterations}}


def config_bytes(config):
    try:
        return scenario.request_bytes(config)
    except TypeError as error:
        raise scenario.ConfigError('a number has too many digits; write it with at most 17') from error


def part_run(request, part, algorithms, population, iterations):
    """One planned scenario run, as plan.json and selection.json have it."""
    config = part_config(request, part, algorithms, population, iterations)
    work = scenario.planned_work(scenario.resolve_config(config))
    return {'directory': f'{part}/N{population}T{iterations}', 'algorithms': list(algorithms), 'population': population, 'iterations': iterations,
            'cases': work['expected_cases'], 'evaluations': work['expected_evaluations'], 'config_sha256': hashlib.sha256(config_bytes(config)).hexdigest()}


def make_plan(request, populations=None):
    """Everything that is fixed before the first run, without the workloads: `draw` adds them. A configuration that cannot be tuned in a fair way is a ConfigError."""
    resolved = scenario.resolve_config(request)
    tuned = [name for name in resolved['algorithms'] if name in TUNED]
    controls = [name for name in resolved['algorithms'] if name not in (*TUNED, *RULES, GIVEN)]
    if GIVEN in resolved['algorithms']:
        raise scenario.ConfigError('algorithms: Given cannot be used for tuning, because it is one placement for VMs that never change. Remove it, and describe the VMs as ranges')
    if not tuned:
        raise scenario.ConfigError('algorithms has nothing to tune. Add at least one of ' + ', '.join(TUNED))
    if scenario.is_listed(resolved):
        raise scenario.ConfigError('vms is a list of single VMs, so every workload would be the same and no test of the choice is possible. Describe the VMs as ranges, '
                                   'such as --set vms.pes.min=1 --set vms.pes.max=8; "lattora config schema scenario" shows how')
    if resolved['replications'] < stats.MIN_WORKLOADS:
        raise scenario.ConfigError(f'replications must be at least {stats.MIN_WORKLOADS} for tuning. "--set replications=30" is a good number. It is the number of workloads for the choice, and again for the test')
    if len(resolved['name']) > MAX_NAME:
        raise scenario.ConfigError(f'name must have at most {MAX_NAME} characters for tuning, because "tuning" and "evaluation" are added to it')
    default, iterations = resolved['optimizer']['population'], resolved['optimizer']['iterations']
    tries = tries_of(default, iterations)
    for population in populations or ():
        refuse_unusable(population, default, tries)
    chosen = sorted({default, *populations}) if populations else around_default(default, tries)
    if len(chosen) < 2:
        raise scenario.ConfigError(f'--populations has only the default, {default}, so there is nothing to choose from' if populations else
                                   f'optimizer: with {tries:,} tries there is no other population to try. Give the search more iterations')
    settings = [{'population': number, 'iterations': iterations if number == default else iterations_for(number, tries), 'default': number == default} for number in chosen]
    for setting in settings:
        setting['tries'] = tries_of(setting['population'], setting['iterations'])
    everything = [*tuned, *controls, *RULES]
    runs = {part: [part_run(request, part, everything if setting['default'] else tuned, setting['population'], setting['iterations'])
                   for setting in settings if part == TUNING or setting['default']] for part in SETS}
    return {'tuning_version': VERSION, 'config': request, 'populations': populations, 'algorithms': tuned, 'controls': controls, 'rules': list(RULES),
            'objective': resolved['objective']['kind'], 'settings': settings,
            'sets': {part: {'name': f'{resolved["name"]}.{part}', 'workloads': None, 'runs': runs[part]} for part in SETS},
            'rules_of_choice': list(RULES_OF_CHOICE), 'rules_of_test': list(RULES_OF_TEST), 'rules_of_use': list(RULES_OF_USE), 'statistics': stats.settings()}


def draw(plan, count=None, meanwhile=lambda done: None, sets=SETS):
    """Draw the first `count` workloads of each set, or all: ({set: their hashes}, a proof that one of them cannot be placed or None). `meanwhile` is called before each one."""
    workloads, count = {part: [] for part in sets}, plan['config']['replications'] if count is None else count
    for part, resolved in resolved_sets(plan):
        for number in range(count if part in sets else 0):
            meanwhile(sum(map(len, workloads.values())))
            inputs, _ = scenario.generated_inputs(resolved, number)
            if proof := scenario.impossible(inputs, number):
                return workloads, {'set': part, **proof}
            workloads[part].append(workload_hash(inputs))
    check_different(workloads)
    return workloads, None


def with_workloads(plan, workloads):
    return {**plan, 'sets': {part: {**plan['sets'][part], 'workloads': workloads and workloads[part]} for part in SETS}}


def is_drawn(plan):
    return all(plan['sets'][part]['workloads'] is not None for part in SETS)


def look(plan):
    """(the plan, with its workloads if they are few, what the look at them found). Quick for every size that a scenario can have."""
    sets = resolved_sets(plan)
    first, count = sets[0][1], plan['config']['replications']
    vms, hosts = scenario.vm_count(first), sum(host['count'] for host in first['hosts'])
    drawn = min(count, max(1, LOOK_ITEMS // (len(SETS) * (vms + hosts))))
    workloads, proof = draw(plan, drawn, sets=SETS if drawn > 1 else SETS[:1])
    if drawn == count:
        plan = with_workloads(plan, workloads)
    tried = min(count, LOOK_PAIRS // (len(SETS) * vms * hosts))
    kinds = {scenario.feasibility(scenario.generated_inputs(resolved, number)[0], number)['kind'] for _, resolved in sets for number in range(tried)} if not proof else ()
    return plan, {'proof': proof, 'feasible': 'yes' if tried == count and kinds == {'CONSTRUCTIBLE'} else 'unknown'}


def check_different(workloads):
    """No workload may occur twice, else the test would not be new or the workloads would not be independent."""
    seen = {}
    for part, found in workloads.items():
        for number, digest in enumerate(found):
            if digest in seen:
                raise scenario.ConfigError('vms draws the same VMs twice: workload {} for the {} and workload {} for the {}. So the test would not be fair. Use wider ranges, more VMs or '
                                           'fewer replications'.format(*(value for place, name in (seen[digest], (number, part)) for value in (place + 1, {TUNING: 'choice', EVALUATION: 'test'}[name]))))
            seen[digest] = number, part


def resolved_sets(plan):
    """(name, the scenario that draws its workloads) of each set."""
    return [(part, part_resolved(plan, plan['sets'][part]['runs'][0])) for part in SETS]


def part_resolved(plan, run):
    return scenario.resolve_config(part_document(plan, run))


def part_document(plan, run):
    return part_config(plan['config'], run['directory'].partition('/')[0], run['algorithms'], run['population'], run['iterations'])


def planned_work(plan):
    """How much there is to do. The number of evaluation runs depends on the choice, so these are the most that are possible."""
    first, test = plan['sets'][TUNING]['runs'], plan['sets'][EVALUATION]['runs'][0]
    count, most = plan['config']['replications'], max((setting['tries'] for setting in plan['settings'] if not setting['default']))
    others = min(len(plan['algorithms']), len(plan['settings']) - 1)
    work = {'expected_cases': sum(run['cases'] for run in first) + test['cases'] + count * len(plan['algorithms']),
            'expected_evaluations': sum(run['evaluations'] for run in first) + test['evaluations'] + count * len(plan['algorithms']) * most,
            'expected_runs': len(first) + 1 + others, 'evaluation_budget': next(setting['tries'] for setting in plan['settings'] if setting['default']),
            'workloads_for_the_choice': count, 'workloads_for_the_test': count,
            'settings': [f'population {setting["population"]}, iterations {setting["iterations"]}' + (' (default)' if setting['default'] else '') for setting in plan['settings']]}
    vms = scenario.vm_count(part_resolved(plan, first[0]))
    return {**work, 'rough_seconds': rough_seconds(plan, work), 'disk_mib': shared.disk_mib(work['expected_evaluations'], work['expected_cases'], vms)}


def chosen_work(plan, selection):
    """How much there really is to do, when the choice is made."""
    work, runs = planned_work(plan), [*plan['sets'][TUNING]['runs'], *selection['runs']]
    return {**{key: value for key, value in work.items() if key not in ('rough_seconds', 'disk_mib')}, 'expected_cases': sum(run['cases'] for run in runs),
            'expected_evaluations': sum(run['evaluations'] for run in runs), 'expected_runs': len(runs)}


def rough_seconds(plan, work):
    """From measurements with 48 to 400 VMs on one computer. Another one can easily need half or twice the time."""
    resolved = part_resolved(plan, plan['sets'][TUNING]['runs'][0])
    size = scenario.vm_count(resolved) * sum(host['count'] for host in resolved['hosts'])
    return round(3 * work['expected_runs'] + work['expected_evaluations'] * (35 + size / 50) / 1e6)


# Choice and test

def average(values):
    return stats.average(values)


def rank(options, base, order):
    """(the best of `order`, what is known of each). `options` has the score of each workload, or None without a placement."""
    count = len(base)
    common = [number for number in range(count) if all(values[number] is not None for values in (base, *options.values()))]
    percents = {key: [percent for number in common if (percent := stats.difference(options[key][number], base[number])[1]) is not None] for key in order}
    found = {key: {'without_placement': sum(value is None for value in options[key]), 'mean_percent': average(percents[key])} for key in order}
    least = min(row['without_placement'] for row in found.values())
    left = [key for key in order if found[key]['without_placement'] == least]
    lowest = min((found[key]['mean_percent'] for key in left if found[key]['mean_percent'] is not None), default=None)
    best = next(key for key in left if lowest is None or found[key]['mean_percent'] <= lowest + TIE_PERCENT)
    return best, found, len(common)


def default_of(plan):
    return next(setting for setting in plan['settings'] if setting['default'])


def select(plan, plan_sha256, scores):
    """selection.json: what is chosen from the scores of the first set, {(algorithm, population): scores}. A simple rule has no population."""
    default, settings = default_of(plan), {setting['population']: setting for setting in plan['settings']}
    order = sorted(settings, key=lambda number: (not settings[number]['default'], settings[number]['tries'], number))
    chosen = []
    for name in plan['algorithms']:
        best, found, common = rank({number: scores[name, number] for number in order}, scores[name, default['population']], order)
        chosen.append({'algorithm': name, **settings[best], 'compared_workloads': common,
                       'candidates': [{**settings[number], **found[number]} for number in sorted(settings)]})
    first = scores[plan['algorithms'][0], default['population']]
    method, methods, common = rank({row['algorithm']: scores[row['algorithm'], row['population']] for row in chosen}, first, plan['algorithms'])
    rule, rules, shared_ = rank({name: scores[name, None] for name in plan['rules']}, scores[plan['rules'][0], None], plan['rules'])
    used = next(row for row in chosen if row['algorithm'] == method)
    populations = {row['population'] for row in chosen if not row['default']}
    runs = [*plan['sets'][EVALUATION]['runs'], *(part_run(plan['config'], EVALUATION, [row['algorithm'] for row in chosen if row['population'] == number], number,
                                                          settings[number]['iterations']) for number in sorted(populations))]
    return {'tuning_version': VERSION, 'plan_sha256': plan_sha256, 'settings': chosen,
            'best_tuned': {**{key: used[key] for key in ('algorithm', 'population', 'iterations', 'default', 'tries')}, 'compared_workloads': common,
                            'candidates': [{'algorithm': name, **methods[name]} for name in plan['algorithms']]},
            'best_rule': {'algorithm': rule, 'compared_workloads': shared_, 'candidates': [{'algorithm': name, **rules[name]} for name in plan['rules']]}, 'runs': runs}


def options_of(plan, selection):
    """What can be recommended, as (algorithm, population), in the order of RULES_OF_USE and each only once."""
    first, best = plan['algorithms'][0], selection['best_tuned']
    own = next(row['population'] for row in selection['settings'] if row['algorithm'] == first)
    return list(dict.fromkeys(((first, default_of(plan)['population']), (best['algorithm'], best['population']), (first, own), (selection['best_rule']['algorithm'], None))))


def pairs_of(plan, selection):
    """What the test compares, as (one, its baseline). They are known before the test, and none is there twice."""
    default, (*searches, rule) = default_of(plan)['population'], options_of(plan, selection)
    pairs = [((row['algorithm'], row['population']), (row['algorithm'], default)) for row in selection['settings'] if row['population'] != default]
    pairs += [(one, rule) for one in searches] + [(one, other) for number, other in enumerate(searches) for one in searches[number + 1:]]
    return list(dict.fromkeys(pairs))


def evaluate(plan, selection, selection_sha256, scores):
    """result.json: the comparisons on the second set, and what to use."""
    settings, pairs = {setting['population']: setting for setting in plan['settings']}, pairs_of(plan, selection)
    observed = stats.observations(plan['sets'][EVALUATION]['workloads'])
    comparisons = [{'algorithm': one[0], 'population': one[1], 'baseline': other[0], 'baseline_population': other[1],
                    **stats.compare(list(zip(observed, scores[one], scores[other])), (MEASURE, '{}:{}/{}:{}'.format(*one, *other)), len(pairs))} for one, other in pairs]
    stats.finish(comparisons)
    methods = [{'algorithm': name, 'population': number, 'iterations': number and settings[number]['iterations'], 'default': number and settings[number]['default'],
                'tries': settings[number]['tries'] if number else 1, 'without_placement': sum(value is None for value in values),
                'mean_score': average([value for value in values if value is not None])} for (name, number), values in scores.items()]
    use, because, over = what_to_use(options_of(plan, selection), comparisons, {(row['algorithm'], row['population']): row['without_placement'] for row in methods})
    return {'tuning_version': VERSION, 'plan_sha256': selection['plan_sha256'], 'selection_sha256': selection_sha256, 'objective': plan['objective'], 'workloads': len(observed),
            'methods': methods, 'comparisons': comparisons,
            'evaluations': {TUNING: sum(run['evaluations'] for run in plan['sets'][TUNING]['runs']), EVALUATION: sum(run['evaluations'] for run in selection['runs'])},
            'use': {**{key: next(row for row in methods if (row['algorithm'], row['population']) == use)[key] for key in ('algorithm', 'population', 'iterations', 'default')}, 'because': because,
                    'instead_of': over and {'algorithm': over[0], 'population': over[1]}}}


def what_to_use(options, comparisons, missing):
    """(what, why, what it is better than or None), by RULES_OF_USE."""
    def better(one, other):
        return any((row['decision'] == 'LOWER' and pair == (one, other)) or (row['decision'] == 'HIGHER' and pair == (other, one)) for row, pair in decided)
    decided = [(row, ((row['algorithm'], row['population']), (row['baseline'], row['baseline_population']))) for row in comparisons]
    default, rule = options[0], options[-1]
    left = [option for option in options if missing[option] == min(missing[each] for each in options)]
    used = left[:1]
    while following := next((option for option in left if better(option, used[-1])), None):
        if following in used:
            used, following = used[:1], 'CONTRADICTION'
            break
        used.append(following)
    use = used[-1]
    if default not in left:
        return use, 'RULE_PLACED_MORE' if use == rule else 'PLACED_MORE', default
    if use == default:
        return use, following or 'NOTHING_BETTER', None
    return use, 'RULE_BETTER' if use == rule else 'BETTER_SETTING' if use[0] == default[0] else 'BETTER_METHOD', default if better(use, default) else used[-2]


def read_scores(run, planned):
    """{(algorithm, population): the objective score of each workload, None without a placement} of one checked part."""
    found = {name: [] for name in planned['algorithms']}        # In this order, whatever the order in the file is.
    with (run/'raw/cases.csv').open(encoding='utf-8', newline='') as file:
        for row in csv.DictReader(file):
            found[row['algorithm']].append(float(row['objective_score']) if row['status'] == 'RUN_OK' else None)
    return {(name, None if name in RULES else planned['population']): scores for name, scores in found.items()}


# Options and preview

def parse_args(argv=None, given=None):
    """The reader of scenarios checks the configuration and all other options. What only tuning needs is checked here."""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, add_help=False)
    parser.add_argument('--populations', type=population_list)
    own, rest = parser.parse_known_args(list(argv if argv is not None else sys.argv[1:]))
    args = scenario.parse_args(rest, given)
    args.populations = own.populations
    try:
        args.plan, args.seen = look(make_plan(args.request, own.populations))
    except scenario.ConfigError as error:
        parser.error(str(error))
    args.planned_work = planned_work(args.plan)
    return args


def commands(plan, java, retained, heap_mib, workers=1):
    """A template of the engine command of every run that is planned before the choice."""
    return [scenario.java_command(java, Path('<CONFIG>'), retained/f'{PHASE}.jar', retained/run['directory']/'artifacts', workers, heap_mib=heap_mib)
            for part in SETS for run in plan['sets'][part]['runs']]


def same_workloads(config):
    """What two configurations have in common if they draw the same VMs for the same hosts."""
    resolved = scenario.resolve_config(config)
    return [resolved['name'], resolved['master_seed'], resolved['vms'], [{key: value for key, value in host.items() if key != 'names'} for host in resolved['hosts']]]


def engine_now(args):
    """The hash of the engine that a run would use, or None if it is only built after the start."""
    bundled = lattora_context.get_context(ROOT).bundled
    jars = [*ROOT.glob('engine/app.jar')] if bundled else [*ROOT.glob('target/lattora-*.jar')] if args.skip_build else []
    try:
        return shared.sha256(jars[0]) if len(jars) == 1 else None
    except OSError:
        return None


def earlier_runs(output_dir, plan, engine, limit=SEARCH_SECONDS):
    """What other tuning runs in this folder have tested, as it goes into runner.json. `tested_before`: other experiments that have tested on one of these workloads. Then the
    test is not new any more: somebody has seen its result. `same_experiment_as`: finished runs with the same plan and the same engine, the oldest first. They make the same
    choice and the same test, so it is no second look at the workloads. It also is no second proof, and all that was said about the first run holds for it too. With another engine
    the numbers can differ, so that is another experiment. `engine` is None if nobody knows it yet; then runs with the same plan are in `same_plan_as`."""
    wanted, mine = set(plan['sets'][EVALUATION]['workloads'] or ()), same_workloads(plan['config'])
    bare, found, same, end = json.loads(file_bytes(with_workloads(plan, None))), [], [], time.monotonic() + limit
    try:
        folders = sorted((path for path in Path(output_dir).iterdir() if path.name.startswith(PHASE + '-')), reverse=True)
    except OSError:
        folders = []
    for folder in folders:
        if time.monotonic() > end:
            break
        try:
            if not (folder/SELECTION).is_file() or not (folder/PLAN).is_file():
                continue        # It has never reached the test.
            other = json.loads((folder/PLAN).read_bytes())
            if with_workloads(other, None) == bare:
                record = json.loads((folder/'runner.json').read_bytes())
                if engine not in (None, record.get('artifact_sha256')):
                    found.append(folder.name)
                elif record.get('status') == 'complete':
                    same.append((str(record.get('started_at')), folder.name))
                    found += [name for name in record.get('tested_before') or () if isinstance(name, str) and name]
            elif not wanted.isdisjoint(other['sets'][EVALUATION]['workloads']) or same_workloads(other['config']) == mine:
                found.append(folder.name)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    same = [name for _, name in sorted(same)]       # Two runs of one second have no order in their names.
    return {'tested_before': list(dict.fromkeys(name for name in found if name not in same)), 'same_experiment_as' if engine else 'same_plan_as': same}


def file_bytes(document):
    return (json.dumps(document, indent=2) + '\n').encode()


def warnings(args):
    """What a person must know before the start."""
    return tuning_text.not_new(earlier_runs(args.output_dir, args.plan, engine_now(args), LOOK_SECONDS), args.resolved['master_seed'])


def progress(folder, metadata, deadline=None):
    """What a working tuning run does now, over all of its parts."""
    records, total = metadata.get('parts') or [], (metadata.get('planned_work') or {}).get('expected_cases')
    remaining = None if deadline is None else max(0, deadline - time.monotonic())
    result = {'done': sum(record['cases'] for record in records if record.get('validation') == 'PASS'), 'total': total, 'detail': '',
              'deadline_remaining': remaining, 'deadline_unlimited': deadline is None}
    if records and records[-1].get('validation') != 'PASS':
        record = records[-1]
        now = scenario.progress(Path(folder)/record['directory']/'artifacts', record['resolved_config'], None)
        result.update(done=result['done'] + (now.get('done') or 0), detail=f'{record["directory"]}: ' + now['detail'],
                      **{key: now.get(key) for key in ('algorithm', 'scenario', 'replication', 'phase')})
    return result


def replay_status(records):
    """What the checks of all parts together say about repeating the searches."""
    repeated = sum(record['replay'].startswith('REPLAYED') for record in records)
    if repeated == len(records):
        return f'REPLAYED: all searches of all {len(records)} runs match an independent replay from the recorded seeds'
    return f'CHECKED, NOT REPLAYED: the searches of {len(records) - repeated} of {len(records)} runs were not repeated; validate with --replay to repeat them'


# The run

def draw_all(plan, control, metadata, outer, deadline):
    """The plan with all of its workloads. For a very large one this takes minutes, so it can be stopped and says how far it is."""
    metadata['status'], said, count = 'workloads', 0, len(SETS) * plan['config']['replications']
    shared.save_metadata(outer, metadata)

    def meanwhile(done):
        nonlocal said
        control.present('poll', control)
        control.check(deadline)
        if time.monotonic() - said >= 1:
            said = time.monotonic()
            control.render('workloads', {'detail': f'Drawing the workloads: {done:,} of {count:,}'})
    try:
        workloads, proof = draw(plan, meanwhile=meanwhile)
    except scenario.ConfigError as error:
        raise CodedError('CONFIG_INVALID', str(error)) from error
    if proof:
        metadata['feasibility'] = [proof]
        raise CodedError('INFEASIBLE', IMPOSSIBLE + proof['reason'])
    return with_workloads(plan, workloads)


def main(argv=None, *, options=None, dashboard=None, on_complete=None, invocation=None) -> int:
    """`options`: what parse_args made of the arguments, if the caller has checked them already."""
    import tuning_record        # It needs this module.
    arguments = list(argv if argv is not None else sys.argv[1:])
    args = options or parse_args(arguments)
    plan, resolved, work = args.plan, args.resolved, args.planned_work
    metadata = {'started_at': shared.stamp(), 'status': 'preflight', 'exit_code': None, 'profile': PHASE, 'arguments': arguments, 'config': args.source,
                'config_sha256': args.config_sha256, 'resolved_config': resolved, 'effective_config': scenario.effective(resolved, args.config_sha256),
                'populations': [setting['population'] for setting in plan['settings']], 'planned_work': work, 'feasibility': [args.seen['proof']] if args.seen['proof'] else [], 'parts': [],
                'validation': 'NOT_RUN', 'tests': 'NOT_RUN', 'memory_evidence': scenario.memory_preview(), 'time_limit_scope': TIME_LIMIT_SCOPE,
                'skip_build': args.skip_build, 'execution': shared.execution_settings(args.workers, args.heap_mib)}
    if args.changes:
        metadata['changes'] = args.changes
    if invocation is not None:
        metadata['invocation'] = deepcopy(invocation)
    supplied_dashboard = dashboard is not None
    if not supplied_dashboard:
        dashboard = shared.Dashboard(plain=args.plain, heap_mib=args.heap_mib, title='TUNING', total=work['expected_cases'])
    control = shared.ProcessControl(dashboard, ROOT)
    control.install()
    outer = console = result = None
    code = 1
    try:
        if args.seen['proof']:
            raise CodedError('INFEASIBLE', IMPOSSIBLE + args.seen['proof']['reason'])
        args.output_dir = args.output_dir.resolve()
        args.output_dir.mkdir(parents=True, exist_ok=True)
        outer = Path(tempfile.mkdtemp(prefix=PHASE + '-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-', dir=args.output_dir))
        control.own(outer, metadata)
        console = (outer/'console.log').open('a')
        dashboard.console = console
        request = scenario.write_request(outer, 'tuning-request.json', args.request_data)
        metadata.update(output_directory=str(outer), request_file=str(request))
        if args.config_path is not None:
            metadata['config_file'] = str(args.config_path.resolve())
        shared.save_metadata(outer, metadata)
        java, metadata['usable_memory_bytes'] = shared.check_environment(control, args.heap_mib)
        metadata.update(java=str(java))
        shared.save_metadata(outer, metadata)
        shared.capture_provenance(control, metadata, outer, root=ROOT)
        retained, artifact_source = shared.prepare_artifact(args, metadata, control, outer, PHASE, root=ROOT)
        digest = shared.sha256(retained)
        metadata.update(artifact_sha256=digest, artifact_source=str(artifact_source), deadline_started_at=shared.stamp())
        deadline = time.monotonic() + args.time_limit if args.time_limit is not None else None
        if not is_drawn(plan):
            plan = draw_all(plan, control, metadata, outer, deadline)
        metadata.update(earlier_runs(args.output_dir, plan, digest))
        control.render('configuration', {'detail': tuning_text.plan_line(work), 'extra_lines': [*tuning_text.not_new(metadata, resolved['master_seed']), 'Settings: ' + '; '.join(work['settings']),
                                                                                               f'Time limit: {"none" if args.time_limit is None else f"{args.time_limit:.0f} seconds"}']}, force=True)
        plan_data = file_bytes(plan)
        plan_sha256 = hashlib.sha256(plan_data).hexdigest()
        (outer/PLAN).write_bytes(plan_data)

        def run_part(planned):
            """Run and check one scenario; return its scores."""
            part = planned['directory'].partition('/')[0]
            document = part_document(plan, planned)
            shared.require_memory(args.heap_mib)
            control.check(deadline)
            block = outer/planned['directory']
            block.mkdir(parents=True)
            parent, config = block/'artifacts', block/'scenario-request.json'
            config.write_bytes(config_bytes(document))
            command = scenario.java_command(java, config, retained, parent, metadata['execution']['workers'], heap_mib=args.heap_mib)
            record = {'phase': part, 'directory': planned['directory'], 'cases': planned['cases'], 'evaluations': planned['evaluations'], 'resolved_config': scenario.resolve_config(document),
                      'config_sha256': planned['config_sha256'], 'java_command': command, 'validation': 'NOT_RUN'}
            metadata['parts'].append(record)
            metadata['status'] = part
            shared.save_metadata(outer, metadata)
            reader = lambda: progress(outer, metadata, deadline)
            code = control.run(command, block/'java.log', part, cwd=block, timeout=None, deadline=deadline, progress_reader=reader)
            record.update(control.last_measurement)
            if code:
                shared.save_metadata(outer, metadata)
                raise shared.child_failure(parent, code, block, planned['directory'])
            recorded = parent, digest, record['resolved_config'], planned['config_sha256']
            run = scenario.completed_run(*recorded)
            record['run_directory'] = str(run)
            metadata['status'] = part + '-validation'
            shared.save_metadata(outer, metadata)
            code = control.run([sys.executable, '-B', str(ROOT/'scripts/scenario_validator.py'), str(run)], block/'validation.log', part + '-validation', cwd=ROOT,
                               timeout=None, deadline=deadline, progress_reader=reader)
            if code:
                raise CodedError('VALIDATION_FAILED', f'Independent validation of {planned["directory"]} failed with exit {code}; see {block/"validation.log"}')
            if shared.sha256(retained) != digest:
                raise CodedError('VALIDATION_FAILED', 'Retained JAR changed during the run')
            scenario.completed_run(*recorded)
            record.update(validation='PASS', replay=scenario.replay_status(block/'validation.log'), validation_wall_seconds=control.last_measurement['wall_seconds'])
            shared.save_metadata(outer, metadata)
            return read_scores(run, planned)

        scores = {}
        for planned in plan['sets'][TUNING]['runs']:
            scores.update(run_part(planned))
        selection = select(plan, plan_sha256, scores)
        selection_data = file_bytes(selection)
        (outer/SELECTION).write_bytes(selection_data)       # Before the first test.
        metadata['planned_work'] = chosen_work(plan, selection)
        scores = {}
        for planned in selection['runs']:
            scores.update(run_part(planned))
        result = evaluate(plan, selection, hashlib.sha256(selection_data).hexdigest(), scores)
        (outer/RESULT).write_bytes(file_bytes(result))
        metadata['status'] = EVALUATION + '-validation'
        shared.save_metadata(outer, metadata)
        code = control.run([sys.executable, '-B', str(ROOT/'scripts/tuning_validator.py'), str(outer), '--without-parts'], outer/'validation.log', EVALUATION + '-validation', cwd=ROOT,
                           timeout=None, deadline=deadline, progress_reader=lambda: {**progress(outer, metadata, deadline), 'detail': 'Making the choice and the test again with the independent checker'})
        if code:
            raise CodedError('VALIDATION_FAILED', f'Independent validation of the choice failed with exit {code}; see {outer/"validation.log"}')
        control.check(deadline)
        artifact = json.loads((Path(metadata['parts'][-1]['run_directory'])/'run.json').read_text())
        diagnostic = metadata['source_dirty'] or args.skip_build or artifact.get('git_dirty') is not False or artifact.get('git_revision') != metadata['source_revision']
        end = {'validation': 'PASS', 'diagnostic': diagnostic, 'artifact_revision': artifact.get('git_revision'), 'artifact_dirty': artifact.get('git_dirty'),
               'production': {'phase': PHASE, 'validation': 'PASS', 'replay': replay_status(metadata['parts'])}, 'files': {name: shared.sha256(outer/name) for name in FILES}}
        tuning_record.check_before_the_end(outer, {**metadata, **end})      # What every command asks later.
        metadata.update(status='complete', **end)
        control.render('complete', {'done': metadata['planned_work']['expected_cases'], 'total': metadata['planned_work']['expected_cases'], 'detail': f'VALIDATED: {len(metadata["parts"])} runs; retained: {outer}',
                                    'extra_lines': [metadata['production']['replay']]}, force=True)
        code = 0
    except shared.Interrupted as error:
        code = 128 + error.signum
        metadata.update(status='interrupted', error=f'Interrupted by signal {error.signum}')
    except shared.DeadlineExceeded as error:
        code = 124
        metadata.update(status='timeout', error=str(error))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        code = getattr(error, 'exit_code', 0) or (code if code not in (0, 1) else 1)
        shared.failed(metadata, error)
    finally:
        if metadata['status'] in ('failed', 'timeout', 'interrupted'):
            metadata['validation'] = 'NOT_RUN'
            try:
                control.render(metadata['status'], {'detail': metadata['error'] + f'; retained: {outer}'}, force=True)
            except shared.PresentationError:
                pass
        code = shared.finish(control, metadata, code, outer, console, on_complete, tuning_record.seal)
        if outer and not supplied_dashboard:
            try:
                if code == 0:
                    print('\n' + '\n'.join(tuning_text.lines(tuning_text.answer(plan, selection, result, metadata))))
                print(f'Retained results: {shared.sanitize(outer)}')
            except (OSError, ValueError):
                pass
    return code


if __name__ == '__main__':
    sys.exit(main())
