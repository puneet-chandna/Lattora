"""Is the answer of a tuning run right, whatever the scores are? Many small made-up results go through the choice, the test, the checker and the words.

Every number in every sentence is calculated again from the scores, and the recommendation is compared with a third version of the written rules.
`python3 test_tuning_answers.py ALL PART PARTS` goes through all tables, not only the few that the test takes.
"""
import itertools
import random
import re
import sys
import unittest
from unittest.mock import patch

import report_stats as stats
import scenario_runner as scenario
import tuning_runner as runner
import tuning_text
import tuning_validator as validator

COUNT, DEFAULT, OTHER, RULE = 12, 10, 4, 'FirstFit'
FIRST = 'HO', DEFAULT
NOTHING = '0' * 64
BASES = [80 + 7 * (number * number % 11) for number in range(COUNT)]
METHOD = '(?:RuleStartHO|HO|GA|FirstFit|BestFit|GreedyDecreasing|Greedy)(?: with its default| with population [0-9]+ and [0-9]+ iterations?)?'
NEEDS = re.compile(rf'\b([Ii]t|{METHOD}|population [0-9]+ with [0-9]+ iterations?) needs ([0-9.]+) % (less|more) power(?: than (its default|it\b|(?:the best simple rule )?{METHOD}))?(?: \((just above 0|[0-9.]+) to ([0-9.]+) %\))?')
LEFT = re.compile(rf'\b(it|{METHOD}|population [0-9]+ with [0-9]+ iterations?) left ([0-9]+|none)(?: of {COUNT} workloads)? without a placement, and (its default|(?:the best simple rule )?{METHOD}) left ([0-9]+|none)')
UNCLEAR = re.compile(rf'(?:(?:^|\. )({METHOD}) )?(cannot be compared with|gave the same result as|differs from|is not reliably better or worse than) (its default|(?:the best simple rule )?{METHOD})')
BETTER = re.compile(r'better(?: than (' + METHOD + r'))? on ([0-9]+) of ([0-9]+)(?: and equal on ([0-9]+))?,.*?(just above 0|[0-9.]+) to ([0-9.]+) %')


def shape(kind, luck):
    """The scores of one method on every workload, compared with the others: clearly better or worse, equal, almost equal, near a limit, or without a placement."""
    chance = [luck.uniform(-1, 1) for _ in BASES]
    percent = {'equal': [0] * COUNT, 'better': [-10 + wide for wide in chance], 'worse': [10 + wide for wide in chance], 'much better': [-25 + wide for wide in chance],
               'tiny': [-.6 + wide / 10 for wide in chance], 'at 1 %': [-1 + wide / 20 for wide in chance], 'mixed': [8 * wide for wide in chance],
               'one far away': [22 + 3 * chance[0], *(-3 + wide for wide in chance[1:])], 'two against': [6, 5, *(-5 + 2 * wide for wide in chance[2:])],
               'often equal': [0] * 5 + [-9 + wide for wide in chance[5:]]}
    if kind in percent:
        return [base * (1 + change / 100) for base, change in zip(BASES, percent[kind])]
    missing = {'one missing': {luck.randrange(COUNT)}, 'the first missing': {0}, 'half missing': set(range(COUNT // 2)), 'other half missing': set(range(COUNT // 2, COUNT)), 'none placed': set(range(COUNT))}[kind]
    return [None if number in missing else value for number, value in enumerate(shape('better' if len(missing) == 1 else 'equal', luck))]


KINDS = ('equal', 'better', 'worse', 'much better', 'tiny', 'at 1 %', 'mixed', 'one far away', 'two against', 'often equal', 'one missing', 'the first missing', 'half missing',
         'other half missing', 'none placed')
# What each choice leads to: the scores of the first set, as sizes. Without a size a method is much worse.
CHOICES = {'nothing else': {('HO', 10): 1.}, 'setting': {('HO', 4): 1., ('HO', 10): 1.1}, 'method': {('GA', 10): 1., ('HO', 10): 1.1}, 'method with setting': {('GA', 4): 1., ('HO', 10): 1.1},
           'both': {('GA', 4): 1., ('HO', 4): 1.1, ('HO', 10): 1.2}, 'both, method with default': {('GA', 10): 1., ('HO', 4): 1.1, ('HO', 10): 1.2}, 'setting of another': {('HO', 10): 1., ('GA', 4): 1.2, ('GA', 10): 1.3},
           'two settings': {('HO', 4): 1., ('HO', 10): 1.1, ('GA', 4): 1.2, ('GA', 10): 1.3}, 'nothing else, but a rule and a control are better': {('HO', 10): 1., (RULE, None): .99, ('RandomSearch', 10): .9},
           'setting, but a rule and a control are better': {('HO', 4): 1., ('HO', 10): 1.1, (RULE, None): .9, ('RandomSearch', 10): .8}}
PLAN, _ = runner.look(runner.make_plan({**scenario.preset_config('heterogeneous-hosts'), 'name': 'mine', 'replications': COUNT, 'algorithms': ['HO', 'GA', 'RandomSearch'],
                         'optimizer': {'population': DEFAULT, 'iterations': 10}}, [OTHER]))
KEYS = [(name, number) for name in ('HO', 'GA') for number in (OTHER, DEFAULT)] + [('RandomSearch', DEFAULT)] + [(name, None) for name in runner.RULES]


def chosen(sizes):
    """(selection.json for one of CHOICES, checked, and the scores that led to it)."""
    scores = {key: [base * sizes.get(key, 1.5 if key == (RULE, None) else 2.) for base in BASES] for key in KEYS}
    selection = runner.select(PLAN, NOTHING, scores)
    validator.check_choice(PLAN, NOTHING, selection, scores, (DEFAULT, 10))
    return selection, scores


def best_by_the_rules(options, base):
    """RULES_OF_CHOICE once more: whatever has the fewest workloads without a placement and then the lowest mean difference. `options`: {name: scores}."""
    both = [number for number in range(COUNT) if all(values[number] is not None for values in (base, *options.values()))]
    left = {name for name, values in options.items() if values.count(None) == min(other.count(None) for other in options.values())}
    means = {name: stats.average([100 * (options[name][number] / base[number] - 1) for number in both]) for name in left}
    return {name for name in left if not both or means[name] <= min(means.values()) + 1e-9}


def by_the_rules(options, beats, missing):
    """RULES_OF_USE once more, as a person would follow them: (what to use, do the comparisons contradict each other?)."""
    fewest = [one for one in options if all(missing[one] <= missing[other] for other in options)]
    used = fewest[0]
    before = {used}
    while any((other, used) in beats for other in fewest):
        used = [other for other in fewest if (other, used) in beats][0]
        if used in before:
            return fewest[0], True
        before.add(used)
    return used, False


def percents(scores, one, other):
    return [stats.difference(value, base)[1] for value, base in zip(scores[one], scores[other]) if value is not None and base is not None]


class Reader:
    """Looks for a wrong sentence in one answer. `scores` are those of the test, `first` those of the choice."""

    def __init__(self, test, selection, result, said, scores, first):
        self.test, self.selection, self.result, self.said, self.scores, self.first = test, selection, result, said, scores, first
        self.use = result['use']['algorithm'], result['use']['population']
        self.rows = {((row['algorithm'], row['population']), (row['baseline'], row['baseline_population'])): row for row in result['comparisons']}
        self.beats = {pair for pair, row in self.rows.items() if row['decision'] == 'LOWER'} | {pair[::-1] for pair, row in self.rows.items() if row['decision'] == 'HIGHER'}
        self.missing = {one: values.count(None) for one, values in scores.items()}

    def meant(self, name, it):
        """The method of a name in a sentence. `it` is what the sentence is about."""
        if name is None or name in ('it', 'It'):
            return it
        if name == 'its default':
            return it[0], DEFAULT
        name, number = name.removeprefix('the best simple rule '), re.search('population ([0-9]+)', name)
        return it[0] if name.startswith('population') else name.split()[0], int(number[1]) if number else DEFAULT if 'default' in name else None

    def interval(self, row, low, high):
        self.test.assertGreater(row['low_percent'] * row['high_percent'], 0)
        near, far = sorted(map(abs, (row['low_percent'], row['high_percent'])))
        self.test.assertEqual((low, high), ('just above 0' if near < .05 else f'{near:.1f}', f'{far:.1f}'))

    def sentences(self, text, it, other=None):
        """Every claim in one text. Returns how many there were."""
        count = 0
        for subject, percent, direction, against, low, high in NEEDS.findall(text):
            one = self.meant(subject, it)
            base = self.meant(against, it) if against and not (against == 'it' and one == it) else other
            found = stats.average(percents(self.scores, one, base))
            self.test.assertEqual((f'{abs(found):.1f}', 'less' if found < 0 else 'more'), (percent, direction), text)
            if low:
                self.interval(self.rows[one, base], low, high)
                self.test.assertIn((one, base) if found < 0 else (base, one), self.beats, text)
            count += 1
        for subject, mine, against, theirs in LEFT.findall(text):
            one, base = self.meant(subject, it), self.meant(against, it)
            self.test.assertEqual((mine, theirs), tuple(str(self.missing[key] or 'none') for key in (one, base)), text)
            count += 1
        for subject, how, against in UNCLEAR.findall(text):
            row = self.rows[self.meant(subject or None, it), self.meant(against, it)]
            self.test.assertEqual(row['decision'], 'NO_CLAIM', text)
            lost = self.missing[self.meant(subject or None, it)]
            reasons = {'gave the same result as': 'ALL_EQUAL', 'differs from': 'BELOW_PRACTICAL_SIZE', 'cannot be compared with': 'MISSING_PAIRS'}
            self.test.assertEqual(reasons.get(how) if how in reasons else None, row['reason'] if row['reason'] in reasons.values() else 'MISSING_PAIRS' if lost else None, text)
            count += 1
        return count

    def best_in_the_choice(self, one, others):
        """Was none of `others` better than `one` with the scores of the choice?"""
        base = self.first[one[0], DEFAULT] if one[1] and all(other[0] == one[0] for other in others) else self.first[RULE, None] if one[1] is None else self.first[FIRST]
        self.test.assertIn(one, best_by_the_rules({option: self.first[option] for option in (one, *others)}, base))

    def about_the_choice(self):
        """Every sentence that says what was better in the choice. It may only be about those that it names, because rules and controls can be better than all of them."""
        test, why, method = self.test, self.said['why'], self.said['method']
        tuned, chosen = {'HO', 'GA'}, {row['algorithm']: (row['algorithm'], row['population']) for row in self.selection['settings']}
        everything = ' '.join((why, method, self.said['how_sure'], *(line['text'] for line in self.said['settings'])))
        test.assertNotRegex(everything, 'no other method|best method|nothing here|each method|no method')
        if found := re.search('In the choice, (?:no other population of (HO|GA) looked better than its default|(HO|GA) did not look better than (' + METHOD + '))(?:, and (HO|GA) did not look better either)?, so', why):
            population, other, than, either = found.groups()
            if population:
                self.best_in_the_choice((population, DEFAULT), [(population, OTHER)])
            for name in filter(None, (other, either)):
                self.best_in_the_choice(self.meant(than, None) if than else (population, DEFAULT), [chosen[name]])
        test.assertEqual('In the choice' in why, bool(found), why)
        names, best = re.search('^Of the tuned algorithms (.*?), (' + METHOD + ') was the best in the choice[.]', method).groups()
        test.assertEqual(set(names.split(' and ')), tuned)
        self.best_in_the_choice(self.meant(best, None), [option for option in chosen.values() if option != self.meant(best, None)])
        for name in re.findall('best simple rule ([A-Za-z]+)', everything):
            self.best_in_the_choice((name, None), [(other, None) for other in runner.RULES if other != name])
        for line, row in zip(self.said['settings'], self.selection['settings']):
            for text, one, other in (('no other population looked better than its default in the choice', DEFAULT, OTHER), ('looked best of its populations in the choice', OTHER, DEFAULT)):
                if text in line['text']:
                    self.best_in_the_choice((row['algorithm'], one), [(row['algorithm'], other)])
        # The control is only in the table, but if it was better in the test, the answer says it.
        control, use = self.scores['RandomSearch', DEFAULT], self.scores[self.use]
        lost, left = control.count(None), use.count(None)
        lower = None if lost or left else 100 - 100 * stats.average(control) / stats.average(use)
        said = re.search('But in the test RandomSearch left (only 1 workload|only [0-9]+ workloads|none) without a placement, and (.*?) left ([0-9]+)[.]', method)
        test.assertEqual(said and (said[1], self.meant(said[2], None), int(said[3])), (f'only {lost} workload{"s" * (lost > 1)}' if lost else 'none', self.use, left) if lost < left else None, method)
        test.assertEqual('But in the test RandomSearch had a mean score' in method, lower is not None and lower > .05, method)
        if lower and lower > .05:
            test.assertIn(f'that was {lower:.1f} % lower than that of', method)

    def check(self, warning=False):
        self.about_the_choice()
        test, because, over = self.test, self.result['use']['because'], self.result['use']['instead_of']
        over = over and (over['algorithm'], over['population'])
        own = self.selection['settings'][0]['population']
        options = list(dict.fromkeys((FIRST, (self.selection['best_tuned']['algorithm'], self.selection['best_tuned']['population']), ('HO', own), (self.selection['best_rule']['algorithm'], None))))
        # The recommendation.
        test.assertEqual((self.use, because == 'CONTRADICTION'), by_the_rules(options, self.beats, self.missing))
        test.assertEqual(len(self.rows), len({frozenset(pair) for pair in self.rows}), 'a comparison is there twice')
        for one, other in itertools.combinations(options, 2):
            test.assertIn(frozenset((one, other)), {frozenset(pair) for pair in self.rows})
        for other in options:
            test.assertGreaterEqual(self.missing[other], self.missing[self.use])
            if because != 'CONTRADICTION':
                test.assertNotIn((other, self.use), self.beats)
                worse = percents(self.scores, self.use, other)
                test.assertFalse(len(worse) == COUNT and min(worse) > 1.5, f'{other} was better on every workload')       # Whatever the comparisons say.
        test.assertEqual(because == 'NOTHING_BETTER' or because == 'CONTRADICTION', self.use == FIRST)
        test.assertEqual(over is not None, self.use != FIRST)
        # The words.
        title, why, sure = self.said['title'], self.said['why'], self.said['how_sure']
        if self.missing[self.use] == COUNT:
            test.assertEqual(title, 'No placement found' if set(self.missing.values()) == {COUNT} else 'Nothing to recommend')
            test.assertEqual('Only' in why, any(left < COUNT for left in self.missing.values()))
            return
        test.assertEqual(title.partition(', ')[0], 'Use HO with population 10 and 10 iterations' if self.use == FIRST else f'Use {self.use[0]}' + (
            '' if self.use[1] is None else f' with population {self.use[1]} and {10 if self.use[1] == DEFAULT else 25} iterations'))
        test.assertEqual(title.partition(', ')[2], 'the default' if self.use == FIRST else 'its default' if self.use[1] == DEFAULT else '')
        certain = because in ('BETTER_SETTING', 'BETTER_METHOD', 'RULE_BETTER')
        test.assertEqual('Very sure' in sure, certain and not warning, sure)
        test.assertEqual('not new' in sure, warning, sure)
        test.assertEqual('It found no placement for' in sure, bool(self.missing[self.use]))
        if certain:
            test.assertIn((self.use, over), self.beats)
            than, better, pairs, equal, low, high = BETTER.search(sure).groups()
            test.assertEqual(self.meant(than, self.use) if than else FIRST, over)
            found = percents(self.scores, self.use, over)
            measured = found if (self.use, over) in self.rows else [-value for value in percents(self.scores, over, self.use)]
            test.assertEqual((int(better), int(pairs), int(equal or 0)), (sum(value < 0 for value in measured), len(found), sum(value == 0 for value in measured)), sure)
            test.assertGreater(2 * int(better), int(pairs) - int(equal or 0))
            self.interval(self.rows.get((self.use, over)) or self.rows[over, self.use], low, high)
            test.assertEqual(self.sentences(why, self.use, over), 1, why)
            test.assertEqual('Compared directly' in why, (self.use, FIRST) not in self.beats, why)
        elif over:
            test.assertEqual((over, self.missing[over] > self.missing[self.use]), (FIRST, True))
            both = percents(self.scores, self.use, over)
            test.assertEqual(self.sentences(why, self.use, over), 2 if both and 'about the same' not in why else 1, why)
            test.assertEqual(f'{len(both)} workload' in why, bool(both), why)
            test.assertEqual('none was placed by both' in why, not both, why)
        elif because == 'NOTHING_BETTER':
            named = {self.meant(name, None) for name in re.findall(METHOD, why.partition('. In the choice')[0])}
            test.assertEqual(named, set(options) - {FIRST}, why)            # All that was tested, and nothing else.
            test.assertFalse({(other, FIRST) for other in named} & self.beats)
            test.assertEqual(('no other population' in why, 'GA did not look better' in why), (own == DEFAULT, self.selection['best_tuned']['algorithm'] == 'HO'), why)
        # `it` is the best method of the choice in the first two sentences, and what is used in the one after them.
        best = self.selection['best_tuned']['algorithm'], self.selection['best_tuned']['population']
        test.assertEqual(self.sentences(self.said['method'], best), 1 + (best != FIRST) + (self.use not in (best, options[-1])), self.said['method'])
        test.assertIn('RandomSearch was not compared', self.said['method'])
        for line, row in zip(self.said['settings'], self.selection['settings']):
            test.assertEqual(self.sentences(line['text'], (row['algorithm'], row['population'])), row['population'] != DEFAULT, line)
            test.assertEqual('none was tested' in line['text'], row['population'] == DEFAULT)
            test.assertNotIn('keep', line['text'])          # Advice is only in the title.
            good = (row['algorithm'], row['population']), (row['algorithm'], DEFAULT)
            test.assertEqual('looked best of its populations in the choice, but' in line['text'], row['population'] != DEFAULT and good not in self.beats and self.missing[good[0]] >= self.missing[good[1]], line)


def tables():
    """(name of the choice, the kind of scores of each method that is tested), for all possibilities."""
    for name, sizes in CHOICES.items():
        tested = list(dict.fromkeys((FIRST, ('GA', DEFAULT), *(key for key in sizes if key[0] != 'RandomSearch'), (RULE, None))))
        for kinds in itertools.product(KINDS, repeat=len(tested)):
            yield name, dict(zip(tested, kinds))


def look(test, name, kinds, number, selections):
    (selection, first), luck = selections[name], random.Random(number)
    scores = {}
    for run in selection['runs']:
        for method in run['algorithms']:
            key = method, None if method in runner.RULES else run['population']
            scores[key] = shape(kinds.get(key) or (luck.choice(KINDS) if key[0] == 'RandomSearch' else 'worse'), luck)
    result = runner.evaluate(PLAN, selection, NOTHING, scores)
    validator.check_result(PLAN, NOTHING, selection, NOTHING, result, scores, (DEFAULT, 10))
    before = ('tuning-x',) if number % 5 == 0 else ()
    said = tuning_text.answer(PLAN, selection, result, earlier={'tested_before': before, 'same_experiment_as': ('tuning-y',) * (number % 7 == 0)})
    Reader(test, selection, result, said, scores, first).check(bool(before))
    test.assertEqual('This is the same experiment as tuning-y; it adds no new evidence.' in said['how_sure'], number % 7 == 0)
    return result


def quick():
    """Fewer draws of the bootstrap in the runner and in the checker. Both still draw the same."""
    return patch.object(stats, 'RESAMPLES', 300), patch.dict(validator.STATISTICS, resamples=300)


class AnswerTest(unittest.TestCase):
    def test_the_answer_agrees_with_the_scores(self):
        luck, seen = random.Random(1), set()
        everything = list(tables_of_few(luck))
        for change in quick():
            change.start()
            self.addCleanup(change.stop)
        selections = {name: chosen(sizes) for name, sizes in CHOICES.items()}
        for number, (name, kinds) in enumerate(everything):
            with self.subTest(number=number, name=name, kinds=kinds):
                seen.add(look(self, name, kinds, number, selections)['use']['because'])
        self.assertEqual(seen, {'NOTHING_BETTER', 'BETTER_SETTING', 'BETTER_METHOD', 'RULE_BETTER', 'PLACED_MORE', 'RULE_PLACED_MORE'})

    def test_any_choice_follows_the_rules_and_the_answer_fits_to_it(self):
        for change in quick():
            change.start()
            self.addCleanup(change.stop)
        for number in range(120):
            luck = random.Random(number)
            first = {key: shape(luck.choice(KINDS), luck) for key in KEYS}
            selection = runner.select(PLAN, NOTHING, first)
            with self.subTest(number=number):
                validator.check_choice(PLAN, NOTHING, selection, first, (DEFAULT, 10))
                for row in selection['settings']:
                    best = best_by_the_rules({population: first[row['algorithm'], population] for population in (OTHER, DEFAULT)}, first[row['algorithm'], DEFAULT])
                    self.assertEqual(row['population'], DEFAULT if DEFAULT in best else OTHER)
                methods = best_by_the_rules({row['algorithm']: first[row['algorithm'], row['population']] for row in selection['settings']}, first[FIRST])
                self.assertEqual(selection['best_tuned']['algorithm'], 'HO' if 'HO' in methods else 'GA')
                rules = best_by_the_rules({name: first[name, None] for name in runner.RULES}, first[RULE, None])
                self.assertEqual(selection['best_rule']['algorithm'], next(name for name in runner.RULES if name in rules))
                look(self, 'any', {key: luck.choice(KINDS) for key in KEYS}, number, {'any': (selection, first)})

    def test_every_possible_set_of_decisions_gives_what_the_rules_say(self):
        """Also those that scores can hardly give, such as three methods of which each is better than the next one."""
        options = [FIRST, ('GA', OTHER), ('HO', OTHER), (RULE, None)]
        pairs = [(one, options[3]) for one in options[:3]] + [(options[1], options[0]), (options[2], options[0]), (options[2], options[1])]
        contradictions = 0
        for decisions in itertools.product(('LOWER', 'HIGHER', 'NO_CLAIM'), repeat=len(pairs)):
            rows = [{'algorithm': one[0], 'population': one[1], 'baseline': other[0], 'baseline_population': other[1], 'decision': decision} for (one, other), decision in zip(pairs, decisions)]
            beats = {pair if decision == 'LOWER' else pair[::-1] for pair, decision in zip(pairs, decisions) if decision != 'NO_CLAIM'}
            for left in itertools.product((0, 1), repeat=4):
                missing = dict(zip(options, left))
                expected, contradiction = by_the_rules(options, beats, missing)
                found = runner.what_to_use(options, rows, missing)
                self.assertEqual(found, validator.recommended(options, rows, {one: [None] * lost + [1.] * (1 - lost) for one, lost in missing.items()}))
                self.assertEqual((found[0], found[1] == 'CONTRADICTION'), (expected, contradiction and expected == FIRST), (rows, missing))
                if not contradiction:
                    self.assertFalse([other for other in options if (other, expected) in beats and missing[other] == missing[expected]])
                contradictions += contradiction
        self.assertGreater(contradictions, 100)

    def test_a_control_that_placed_more_is_named_with_the_right_number(self):
        selection, _ = chosen(CHOICES['nothing else'])
        for lost, words in ((0, 'left none without'), (1, 'left only 1 workload without'), (2, 'left only 2 workloads without')):
            scores = {(name, None if name in runner.RULES else run['population']): [None] * 3 + BASES[3:] for run in selection['runs'] for name in run['algorithms']}
            scores['RandomSearch', DEFAULT] = [None] * lost + BASES[lost:]
            said = tuning_text.answer(PLAN, selection, runner.evaluate(PLAN, selection, NOTHING, scores))
            self.assertIn(f'But in the test RandomSearch {words} a placement, and HO with its default left 3.', said['method'])

    def test_a_contradiction_is_said(self):
        selection, _ = chosen(CHOICES['both'])
        scores = {(name, None if name in runner.RULES else run['population']): shape('mixed', random.Random(name)) for run in selection['runs'] for name in run['algorithms']}
        with patch.object(runner, 'what_to_use', return_value=(FIRST, 'CONTRADICTION', None)):
            said = tuning_text.answer(PLAN, selection, runner.evaluate(PLAN, selection, NOTHING, scores))
        self.assertIn('contradict each other', said['why'])
        self.assertIn('Not sure', said['how_sure'])

    def test_a_simple_rule_that_is_worse_than_the_default_is_never_recommended(self):
        """A reviewer found it: the best method of the choice was bad in the test, and the simple rule was only compared with that one."""
        selection, _ = chosen(CHOICES['method'])
        for rule, expected in (('better', FIRST), ('much better', (RULE, None))):
            scores = {(name, None if name in runner.RULES else DEFAULT): shape('worse', random.Random(name)) for name in selection['runs'][0]['algorithms']}
            scores.update({FIRST: [value * .85 for value in BASES], (RULE, None): shape(rule, random.Random(3))})
            use = runner.evaluate(PLAN, selection, NOTHING, scores)['use']
            self.assertEqual((use['algorithm'], use['population']), expected)

    def test_the_intervals_of_the_checker_are_calculated_apart_and_are_the_same(self):
        for name in ('bca', 'endpoint', 'JavaRandom', 'seed', 'mean', 'quantile'):
            self.assertFalse(hasattr(validator, name))
        for number in range(40):
            luck, levels = random.Random(number), (.025, .975, .05 / 14, 1 - .05 / 14)
            values = [luck.choice((luck.gauss(-1, 2), 0., -1., 2.5)) for _ in range(luck.choice((1, 2, 3, 8, 10, 12, 16, 30)))]
            plain, wide, problem = stats.interval(values, (runner.MEASURE, 'x:1/y:2'), 7)
            limits, wrong = validator.limits_of(values, 'x:1/y:2', levels)
            self.assertEqual(problem, wrong)
            for one, other in zip((*plain, *wide), limits or [None] * 4):
                self.assertTrue(one is other is None or abs(one - other) < 1e-7, (values, one, other))


def tables_of_few(luck, each=45):
    """Some of all tables: for every choice each kind of every method at least once, and then by chance."""
    for name, sizes in CHOICES.items():
        tested = list(dict.fromkeys((FIRST, ('GA', DEFAULT), *(key for key in sizes if key[0] != 'RandomSearch'), (RULE, None))))
        columns = [luck.sample(KINDS, len(KINDS)) + [luck.choice(KINDS) for _ in range(each - len(KINDS))] for _ in tested]
        for kinds in zip(*columns):
            yield name, dict(zip(tested, kinds))


def everything(part, parts, share=1):
    """All tables, or one of `share`, divided among processes."""
    test, wrong, count, seen = unittest.TestCase(), 0, 0, {}
    for change in quick():
        change.start()
    selections = {name: chosen(sizes) for name, sizes in CHOICES.items()}
    for number, (name, kinds) in enumerate(tables()):
        if number % (parts * share) != part:
            continue
        count += 1
        try:
            because = look(test, name, kinds, number, selections)['use']['because']
            seen[because] = seen.get(because, 0) + 1
        except (AssertionError, AttributeError, LookupError, TypeError, ValueError) as error:
            wrong += 1
            if wrong <= 5:
                print('WRONG', number, name, kinds, type(error).__name__, error, flush=True)
    print(f'{count} tables, {wrong} wrong, {seen}', flush=True)


if __name__ == '__main__':
    if sys.argv[1:2] == ['ALL']:
        everything(*map(int, sys.argv[2:]))
    else:
        unittest.main()
