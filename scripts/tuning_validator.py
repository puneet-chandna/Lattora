#!/usr/bin/env python3
"""Independent check of a tuning run (stdlib only). It takes no code from tuning_runner, tuning_text and report_stats, and calculates every interval itself.

It makes the plan again from the configuration, and looks that no workload of the choice is in the test, that exactly the planned runs
exist, that all used the kept engine, that the choice follows from the recorded cases of the first set, that the test ran exactly what was
chosen, and that every comparison, count and the recommendation follow from the second set. Each part is an ordinary scenario run and is
checked by scenario_validator, which also repeats its searches. The workloads are those that the engine wrote.

What the files cannot show: that nobody has tried other seeds before, and that `tested_before`, `same_experiment_as` and `not_checked` in
runner.json are complete. It is only looked at that they are there, because the other tuning runs can be moved or deleted. The rest of runner.json is
compared with the files by tuning_record, when the run has ended.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys

import scenario_runner
import scenario_validator
from statistics_validator import require
from stress_validator import digest, load

VERSION = 1
VALID_PREFIX = f'VALID tuning tuning_version={VERSION}; '
CHOICE, TEST = 'tuning', 'evaluation'
TUNED, SIMPLE = ('HO', 'GA', 'RuleStartHO'), ('FirstFit', 'BestFit', 'Greedy', 'GreedyDecreasing')
# These texts are written again here, so that a run cannot claim other rules than the checker knows.
CHOICE_RULES = [
    'For each algorithm: the setting that left the fewest workloads without a placement. Then the lowest mean difference to its own default, in percent of the '
    'objective score, on the workloads that all its settings placed. If equal up to rounding: the default, then fewer tries, then the smaller population.',
    'Best tuned algorithm: the same two steps for the chosen settings, with the default of the first algorithm to compare with. If equal: the first in the list.',
    'Best simple rule: the same two steps for the simple rules, with FirstFit to compare with.']
TEST_RULES = [
    'These can be recommended: the default of the first algorithm, the best tuned algorithm, the chosen setting of the first algorithm, and the best simple rule. Each of them is '
    'compared with each other one, and each chosen setting with the default of its algorithm. What is the same is compared only once. All comparisons are corrected together.',
    'At least 10 independent workloads, and a value for both sides on every one of them.',
    'The bootstrap interval of the mean difference (BCa, 10,000 resamples, 2,000 above 1,000 workloads, fixed seed) does not include zero. It is widened so that all '
    'comparisons of the report together keep 95 % (Bonferroni).',
    'The two-sided exact sign test, Holm-corrected over all comparisons of the report, gives at most 0.05 and points the same way as the mean.',
    'The mean difference is at least 1 % of the baseline.']
USE_RULES = [
    'Only those that left the fewest workloads without a placement can be used. The first of them is used, in this order: the default of the first algorithm, the best '
    'tuned algorithm, the chosen setting of the first algorithm, the best simple rule.',
    'As long as another of them is reliably better than the one that is used, that one is used instead. If several are, the first in the same order.',
    'If this leads back to one that was used before, the comparisons contradict each other, and the one that was used first stays.']
STATISTICS = {'seed': 18, 'family_alpha': 0.05, 'bootstrap': 'BCa of the mean paired difference in percent', 'resamples': 10000, 'resamples_above_1000_workloads': 2000,
              'min_workloads': 10, 'min_effect_percent': 1.0, 'max_work_difference_percent': 0.1, 'tie_relative_tolerance': 2e-12, 'tie_absolute_tolerance': 1e-10,
              'quantile': 'type 7 (linear interpolation)', 'interval_correction': 'Bonferroni', 'sign_test_correction': 'Holm'}


EARLIER = {'tested_before': 'which tuning runs have tested on the same workloads before', 'same_experiment_as': 'which earlier runs are the same experiment',
           'not_checked': 'which earlier runs could not be checked'}


def agree(recorded, expected, place):
    """The same JSON value; two numbers may differ in the last digits."""
    if type(expected) is float and type(recorded) is float:
        require(math.isclose(recorded, expected, rel_tol=1e-8, abs_tol=1e-9), f'{place} is {recorded}, but {expected} follows from the runs')
        return
    require(type(recorded) is type(expected), f'{place} has the wrong kind of value')
    if isinstance(expected, dict):
        require(list(recorded) == list(expected), f'{place} has other keys than it must have')
        for key in expected:
            agree(recorded[key], expected[key], f'{place}: {key}')
    elif isinstance(expected, list):
        require(len(recorded) == len(expected), f'{place} has {len(recorded)} entries, but must have {len(expected)}')
        for number, value in enumerate(expected):
            agree(recorded[number], value, f'{place}, entry {number + 1}')
    else:
        require(recorded == expected, f'{place} is {recorded!r}, but must be {expected!r}')


# The plan again

def spent(setting):
    return setting[0] * (1 + 3 * setting[1])


def fits(population, tries):
    """The setting of this population that comes nearest to the tries of the default from below, or None if it wastes more than a tenth."""
    left = tries - population
    setting = population, left // population // 3 if left > 0 else 0
    return setting if setting[1] and 10 * spent(setting) >= 9 * tries else None


def automatic(default, tries):
    """The populations that are tried if the user names none."""
    result = [default]
    for up, down in ((1, 5), (1, 2), (2, 1), (6, 1)):
        best = None
        if up * default < 1_000_000 * down:
            # All sizes times 20 * down, so that nothing is rounded.
            middle, unit = 20 * up * default, 20 * down
            wide = min(1000 * unit, max(unit, 3 * up * default))
            for population in range(2, (middle + wide) // unit + 1, 2):
                away = abs(population * unit - middle)
                if away <= wide and (setting := fits(population, tries)):
                    mark = spent(setting), -away, -population
                    if best is None or mark > best[0]:
                        best = mark, population
        if best and best[1] not in result:
            result.append(best[1])
    return sorted(result)


def scenario_of(plan, part, algorithms, setting):
    """The bytes of the configuration of one part."""
    config = dict(plan['config'])
    config.update(name=f'{scenario_runner.resolve_config(plan["config"])["name"]}.{part}', algorithms=algorithms, optimizer=dict(zip(('population', 'iterations'), setting)))
    return (json.dumps(config, indent=2) + '\n').encode()


def run_of(plan, part, algorithms, setting):
    count = plan['config']['replications']
    searches = sum(name not in SIMPLE for name in algorithms)
    return {'directory': f'{part}/N{setting[0]}T{setting[1]}', 'algorithms': algorithms, 'population': setting[0], 'iterations': setting[1], 'cases': count * len(algorithms),
            'evaluations': count * (searches * spent(setting) + len(algorithms) - searches), 'config_sha256': hashlib.sha256(scenario_of(plan, part, algorithms, setting)).hexdigest()}


def check_plan(directory, plan):
    """Compare plan.json with the plan that follows from the configuration of the user. The workloads are compared later, with those of the runs."""
    request = scenario_runner.load_config(directory/'tuning-request.json')
    require(plan.get('config') == request, 'plan.json has another configuration than tuning-request.json')
    config = scenario_runner.resolve_config(request)
    names, count = config['algorithms'], config['replications']
    tuned, others = [name for name in names if name in TUNED], [name for name in names if name not in TUNED + SIMPLE]
    require(tuned and 'Given' not in names and count >= 10 and isinstance(config['vms'], dict), 'This configuration cannot be tuned')
    default = config['optimizer']['population'], config['optimizer']['iterations']
    tries, asked = spent(default), plan.get('populations')
    require(asked is None or isinstance(asked, list) and asked and all(type(number) is int for number in asked), 'plan.json has wrong populations')
    settings = [default if number == default[0] else fits(number, tries) for number in (sorted({default[0], *asked}) if asked else automatic(default[0], tries))]
    require(len(settings) > 1 and None not in settings, 'A setting in plan.json is no fair comparison with the default')
    everything = tuned + others + list(SIMPLE)
    sets = plan.get('sets') if isinstance(plan.get('sets'), dict) else {}
    expected = {'tuning_version': VERSION, 'config': request, 'populations': asked, 'algorithms': tuned, 'controls': others, 'rules': list(SIMPLE), 'objective': config['objective']['kind'],
                'settings': [{'population': setting[0], 'iterations': setting[1], 'default': setting == default, 'tries': spent(setting)} for setting in settings],
                'sets': {part: {'name': f'{config["name"]}.{part}', 'workloads': (sets.get(part) or {}).get('workloads'),
                                'runs': [run_of(plan, part, everything if setting == default else tuned, setting) for setting in chosen]}
                         for part, chosen in ((CHOICE, settings), (TEST, [default]))},
                'rules_of_choice': CHOICE_RULES, 'rules_of_test': TEST_RULES, 'rules_of_use': USE_RULES, 'statistics': STATISTICS}
    agree(plan, expected, 'plan.json')
    both = [value for part in (CHOICE, TEST) for value in plan['sets'][part]['workloads'] or ()]
    require(len(both) == 2 * count, 'plan.json has the wrong number of workloads')
    require(len(set(both)) == len(both), 'A workload occurs twice, so the test is not independent of the choice')
    return default


# What the runs found

def check_runs(directory, plan, part, planned, jar):
    """Look that exactly these runs exist for one set, and return {(algorithm, population): the score of each workload, None without a placement}."""
    here = {path.name for path in (directory/part).iterdir()}
    require(here == {run['directory'].partition('/')[2] for run in planned}, f'The runs in {part}/ are not those that were planned')
    count, scores = plan['config']['replications'], {}
    for run in planned:
        place, setting = run['directory'], (run['population'], run['iterations'])
        found = list((directory/place/'artifacts').iterdir())
        require(len(found) == 1 and (found[0]/'run.json').is_file(), f'{place} must have exactly one run')
        manifest, request = load(found[0]/'run.json'), scenario_of(plan, part, run['algorithms'], setting)
        require(manifest.get('state') == 'COMPLETE' and manifest.get('error') is None, f'{place} is not complete')
        require(manifest.get('artifact_sha256') == jar, f'{place} was made with another engine than {CHOICE}.jar')
        require((found[0]/'config/requested.json').read_bytes() == request == (directory/place/'scenario-request.json').read_bytes(), f'{place} ran another configuration than the planned one')
        names = ['raw/cases.csv', *(f'scenarios/replication-{number}.json' for number in range(count))]
        for name in names:
            require(digest(found[0]/name) == manifest['files'].get(name), f'{place}: {name} has changed')
        for number, name in enumerate(names[1:]):
            inputs = load(found[0]/name)['inputs']
            seen = json.dumps([inputs['hosts'], inputs['vms']], sort_keys=True, separators=(',', ':'))
            require(hashlib.sha256(seen.encode()).hexdigest() == plan['sets'][part]['workloads'][number], f'{place}: workload {number} is not the planned one')
        with (found[0]/'raw/cases.csv').open(encoding='utf-8', newline='') as file:
            cases = {(row['algorithm'], int(row['replication'])): row for row in csv.DictReader(file)}
        require(len(cases) == run['cases'], f'{place} has the wrong number of cases')
        for name in run['algorithms']:
            rows = [cases[name, number] for number in range(count)]
            scores[name, None if name in SIMPLE else setting[0]] = [float(row['objective_score']) if row['status'] == 'RUN_OK' else None for row in rows]
    return scores


def change(value, base):
    """The difference in percent, exactly zero if it is only rounding, None if there is none."""
    if value is None or base is None:
        return None
    return 0.0 if math.isclose(value, base, rel_tol=2e-12, abs_tol=1e-10) else 100 * (value - base) / base if base else None


def total(values):
    return math.fsum(values) / len(values) if values else None


def best_of(candidates, base):
    """(name of the best, {name: facts}, how many workloads count). `candidates`: (name, scores), the first wins if several are equal."""
    kept = [number for number, value in enumerate(base) if value is not None and not any(scores[number] is None for _, scores in candidates)]
    facts, marks = {}, []
    for name, scores in candidates:
        mean = total([percent for number in kept if (percent := change(scores[number], base[number])) is not None])
        facts[name] = {'without_placement': scores.count(None), 'mean_percent': mean}
        marks.append((scores.count(None), mean, name))
    fewest = min(mark[0] for mark in marks)
    marks = [mark for mark in marks if mark[0] == fewest]
    means = [mark[1] for mark in marks if mark[1] is not None]
    return next(name for _, mean, name in marks if not means or mean is not None and mean <= min(means) + 1e-9), facts, len(kept)


def check_choice(plan, plan_hash, selection, scores, default):
    """Choose again, and compare that with selection.json."""
    described = {row['population']: row for row in plan['settings']}
    order = [default[0], *sorted((number for number in described if number != default[0]), key=lambda number: (described[number]['tries'], number))]
    chosen = []
    for name in plan['algorithms']:
        best, facts, kept = best_of([(number, scores[name, number]) for number in order], scores[name, default[0]])
        chosen.append({'algorithm': name, **described[best], 'compared_workloads': kept, 'candidates': [{**described[number], **facts[number]} for number in described]})
    base = scores[plan['algorithms'][0], default[0]]
    method, methods, kept = best_of([(row['algorithm'], scores[row['algorithm'], row['population']]) for row in chosen], base)
    rule, rules, kept_rules = best_of([(name, scores[name, None]) for name in SIMPLE], scores[SIMPLE[0], None])
    winner = next(row for row in chosen if row['algorithm'] == method)
    runs = plan['sets'][TEST]['runs'] + [run_of(plan, TEST, [row['algorithm'] for row in chosen if row['population'] == number], (number, described[number]['iterations']))
                                         for number in sorted({row['population'] for row in chosen} - {default[0]})]
    agree(selection, {'tuning_version': VERSION, 'plan_sha256': plan_hash, 'settings': chosen, 'best_tuned': {
        'algorithm': method, **{key: winner[key] for key in ('population', 'iterations', 'default', 'tries')}, 'compared_workloads': kept,
        'candidates': [{'algorithm': name, **methods[name]} for name in plan['algorithms']]},
        'best_rule': {'algorithm': rule, 'compared_workloads': kept_rules, 'candidates': [{'algorithm': name, **rules[name]} for name in SIMPLE]}, 'runs': runs}, 'selection.json')


# The test again

def in_order(values):
    """The sum from left to right. Which resampled means lie below the real one depends on the last digit, so the order is part of the method."""
    result = 0.0
    for value in values:
        result += value
    return result


def drawn_places(name, count):
    """Endless places from 0 to count - 1, as java.util.Random draws them with the seed that belongs to a comparison."""
    text = b''.join(len(field).to_bytes(4, 'big') + field for field in (part.encode() for part in ('2', str(STATISTICS['seed']), 'report', 'objective_score', '0', 'bootstrap', name)))
    state = (int.from_bytes(hashlib.sha256(text).digest()[:8], 'big') ^ 25214903917) % 2 ** 48
    while True:
        state = (state * 25214903917 + 11) % 2 ** 48
        number = state >> 17
        if count & (count - 1) == 0:
            yield number * count >> 31
        elif number - number % count + count <= 2 ** 31:        # Else the last, shorter block of numbers would favour the low places.
            yield number % count


def limits_of(values, name, levels):
    """(the limits of the BCa interval at each level, or None; what is wrong). Efron and Tibshirani, An Introduction to the Bootstrap, chapter 14."""
    count = len(values)
    if count < 2:
        return None, 'SMALL_SAMPLE'
    if min(values) == max(values):
        return None, 'ZERO_VARIANCE'
    normal, places, centre = statistics.NormalDist(), drawn_places(name, count), in_order(values) / count
    size = STATISTICS['resamples'] if count <= 1000 else STATISTICS['resamples_above_1000_workloads']
    means = sorted(in_order([values[next(places)] for _ in range(count)]) / count for _ in range(size))
    below = sum(mean < centre for mean in means)
    without = [in_order(values[:number] + values[number + 1:]) / (count - 1) for number in range(count)]
    away = [in_order(without) / count - mean for mean in without]
    scale = 6 * in_order([value ** 2 for value in away]) ** 1.5
    if below in (0, size) or not 0 < scale < math.inf:
        return None, 'INTERVAL_UNDEFINED'
    bias, bend, found = normal.inv_cdf(below / size), in_order([value ** 3 for value in away]) / scale, []
    for level in levels:
        moved = bias + normal.inv_cdf(level)
        if bend * moved >= 1:
            return None, 'INTERVAL_UNDEFINED'
        place = (size - 1) * normal.cdf(bias + moved / (1 - bend * moved))
        low = math.floor(place)
        found.append(means[low] + (place - low) * (means[min(low + 1, size - 1)] - means[low]))
    return found, None


def comparison(values, bases, name, family):
    """One comparison without its corrected test and its decision."""
    pairs = [(value - base, percent) for value, base in zip(values, bases) if (percent := change(value, base)) is not None]
    percents = [percent for _, percent in pairs]
    if percents and all(math.isclose(percent, percents[0], rel_tol=1e-9) for percent in percents):
        percents = [percents[0]] * len(percents)
    lower, higher = sum(percent < 0 for percent in percents), sum(percent > 0 for percent in percents)
    limits, problem = limits_of(percents, name, [level for alpha in (.05, .05 / family) for level in (alpha / 2, 1 - alpha / 2)])
    reason = 'NO_PAIRS' if not percents else 'MISSING_PAIRS' if len(percents) < len(values) else 'ALL_EQUAL' if not lower + higher else 'SMALL_SAMPLE' if len(percents) < 10 else problem
    spread = statistics.stdev(percents) if len(set(percents)) > 1 else 0.0
    chance = min(1.0, 2 * sum(math.comb(lower + higher, k) for k in range(min(lower, higher) + 1)) / 2 ** (lower + higher)) if lower + higher else None
    return {'replications': len(values), 'workloads': len(values), 'pairs': len(percents), 'lower': lower, 'ties': len(percents) - lower - higher, 'higher': higher,
            'mean_difference': total([0.0 if percent == 0 else difference for (difference, _), percent in zip(pairs, percents)]), 'mean_percent': total(percents),
            'median_percent': statistics.median(percents) if percents else None, 'effect_dz': total(percents) / spread if spread else None,
            **dict(zip(('ci95_low_percent', 'ci95_high_percent', 'low_percent', 'high_percent'), limits or [None] * 4)), 'sign_test_p': chance, 'sign_test_p_holm': None,
            'decision': None, 'reason': reason, 'caution': None}


def decide(rows):
    """Holm over all comparisons together, then the rules of the test."""
    tested = sorted((number for number, row in enumerate(rows) if row['sign_test_p'] is not None), key=lambda number: rows[number]['sign_test_p'])
    highest = 0.0
    for rank, number in enumerate(tested):
        highest = max(highest, min(1.0, rows[number]['sign_test_p'] * (len(rows) - rank)))
        rows[number]['sign_test_p_holm'] = highest
    for row in rows:
        if row['reason'] is None:
            mean = row['mean_percent']
            one_side = (row['lower'] > row['higher']) == (mean < 0)
            row['reason'] = ('INTERVAL_INCLUDES_ZERO' if row['low_percent'] <= 0 <= row['high_percent'] else 'SIGN_TEST' if row['sign_test_p_holm'] > .05 or not one_side
                             else 'BELOW_PRACTICAL_SIZE' if abs(mean) < 1 else 'CLAIM_RULES_MET')
        row['decision'] = 'NO_CLAIM' if row['reason'] != 'CLAIM_RULES_MET' else 'LOWER' if row['mean_percent'] < 0 else 'HIGHER'


def recommended(order, rows, scores):
    """(what to use, why, what it replaces) by the rules of use. `order`: what can be recommended, the default first and the simple rule last."""
    beaten_by = {option: set() for option in scores}
    for row in rows:
        one, other = (row['algorithm'], row['population']), (row['baseline'], row['baseline_population'])
        if row['decision'] == 'LOWER':
            beaten_by[other].add(one)
        elif row['decision'] == 'HIGHER':
            beaten_by[one].add(other)
    lost = {option: scores[option].count(None) for option in order}
    able = [option for option in order if lost[option] == min(lost.values())]
    now, seen, circle = able[0], [], False
    while beaten_by[now] & set(able):
        seen.append(now)
        now = min(beaten_by[now] & set(able), key=able.index)
        if now in seen:
            now, circle = able[0], True
            break
    first, rule = order[0], order[-1]
    if lost[first] > lost[now]:
        return now, ('RULE_' if now == rule else '') + 'PLACED_MORE', first
    if now == first:
        return now, 'CONTRADICTION' if circle else 'NOTHING_BETTER', None
    kind = 'RULE_BETTER' if now == rule else 'BETTER_METHOD' if now[0] != first[0] else 'BETTER_SETTING'
    return now, kind, first if now in beaten_by[first] else seen[-1]


def asked_pairs(default, chosen, order):
    """Every comparison as (one, baseline): first the chosen settings with their defaults, then what can be recommended with the simple rule, and then the rest."""
    found = {}
    for name, population in chosen:
        if population != default:
            found[(name, population), (name, default)] = True
    searches = order[:-1]
    for one in searches:
        found[one, order[-1]] = True
    for place in range(len(searches)):
        for one in searches[place + 1:]:
            found[one, searches[place]] = True
    return list(found)


def check_result(plan, plan_hash, selection, selection_hash, result, scores, default):
    """Test again, and compare that with result.json."""
    described = {row['population']: row for row in plan['settings']}
    chosen = [(row['algorithm'], row['population']) for row in selection['settings']]
    order = []
    for option in ((chosen[0][0], default[0]), (selection['best_tuned']['algorithm'], selection['best_tuned']['population']), chosen[0], (selection['best_rule']['algorithm'], None)):
        if option not in order:
            order.append(option)
    pairs = asked_pairs(default[0], chosen, order)
    rows = [{'algorithm': one[0], 'population': one[1], 'baseline': other[0], 'baseline_population': other[1],
             **comparison(scores[one], scores[other], f'{one[0]}:{one[1]}/{other[0]}:{other[1]}', len(pairs))} for one, other in pairs]
    decide(rows)
    facts = {key: {'algorithm': key[0], 'population': key[1], 'iterations': described[key[1]]['iterations'] if key[1] else None, 'default': described[key[1]]['default'] if key[1] else None,
                   'tries': described[key[1]]['tries'] if key[1] else 1, 'without_placement': values.count(None), 'mean_score': total([value for value in values if value is not None])}
             for key, values in scores.items()}
    use, because, over = recommended(order, rows, scores)
    agree(result, {'tuning_version': VERSION, 'plan_sha256': plan_hash, 'selection_sha256': selection_hash, 'objective': plan['objective'], 'workloads': plan['config']['replications'],
                   'methods': list(facts.values()), 'comparisons': rows,
                   'evaluations': {CHOICE: sum(run['evaluations'] for run in plan['sets'][CHOICE]['runs']), TEST: sum(run['evaluations'] for run in selection['runs'])},
                   'use': {**{key: facts[use][key] for key in ('algorithm', 'population', 'iterations', 'default')}, 'because': because,
                           'instead_of': dict(zip(('algorithm', 'population'), over)) if over else None}}, 'result.json')


def check_names(record, name):
    """An entry about earlier runs is there, and has the right kind. Nobody can check what it says."""
    found = record.get(name)
    require(isinstance(found, list) and all(isinstance(run, str) and run for run in found) and len(set(found)) == len(found),
            f'runner.json does not say {EARLIER[name]} ({name})')


def validate(directory, replay=False, parts=True):
    """Raise ValueError unless everything follows from the runs; return one line about what was repeated. `parts=False`: somebody else checks each part with scenario_validator."""
    try:
        return _validate(Path(directory), replay, parts)
    except (OSError, KeyError, IndexError, TypeError, AttributeError, OverflowError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f'Invalid or missing tuning evidence: {type(error).__name__}: {error}') from error


def _validate(directory, replay, parts):
    plan, selection, result = (load(directory/f'{name}.json') for name in ('plan', 'selection', 'result'))
    plan_hash, selection_hash, jar = digest(directory/'plan.json'), digest(directory/'selection.json'), digest(directory/f'{CHOICE}.jar')
    record = load(directory/'runner.json')
    for name in EARLIER:
        check_names(record, name)
    default = check_plan(directory, plan)
    first = check_runs(directory, plan, CHOICE, plan['sets'][CHOICE]['runs'], jar)
    check_choice(plan, plan_hash, selection, first, default)
    second = check_runs(directory, plan, TEST, selection['runs'], jar)
    check_result(plan, plan_hash, selection, selection_hash, result, second, default)
    runs = [next((directory/run['directory']/'artifacts').iterdir()) for run in (*plan['sets'][CHOICE]['runs'], *selection['runs'])]
    require({path.parent for path in directory.rglob('run.json')} == set(runs), 'There are runs that belong to no part of this experiment')
    text = f'plan, choice and test follow from {len(runs)} runs'
    if not parts:
        return text
    said = [scenario_validator.validate(run, replay) for run in runs]
    repeated = sum(line.startswith('REPLAYED') for line in said)
    return (f'REPLAYED: all searches of all {len(runs)} runs match an independent replay from the recorded seeds; {text}' if repeated == len(runs) else
            f'CHECKED, NOT REPLAYED: the searches of {len(runs) - repeated} of {len(runs)} runs were not repeated; validate with --replay to repeat them; {text}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--replay', action='store_true', help='repeat the searches of every part, whatever their size')
    parser.add_argument('--without-parts', action='store_true', help='each part is checked by its own scenario_validator')
    args = parser.parse_args()
    try:
        status = validate(args.directory, args.replay, not args.without_parts)
    except ValueError as error:
        print(f'INVALID: {error}', file=sys.stderr)
        return 1
    print(VALID_PREFIX + status)
    return 0


if __name__ == '__main__':
    sys.exit(main())
