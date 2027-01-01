"""The answer of a tuning run in words, from its plan, choice and result. For the terminal, the app, JSON and the report.

It must make sense to somebody who knows no statistics: first what to use and how sure that is, then what every algorithm showed. The
interval stands behind each number.
"""
from datetime import datetime
import hashlib
import textwrap

import lattora_config
from lattora_json import command
import scenario_runner as scenario

BRACKETS = 'The numbers in brackets say where the real difference most likely is. '
EARLIER = 'tested_before', 'same_experiment_as', 'not_checked'       # The entries of runner.json about earlier runs.
LIMIT = 'This holds for workloads like these. A setting that was not tried can be better.'


def spoken(value, unit):
    return f'{value:,} {unit}' + ('' if value == 1 else 's')


def listed(names):
    return ' and '.join(filter(None, (', '.join(names[:-1]), names[-1]))) if names else ''


def minutes(seconds):
    return f'{seconds:.0f} s' if seconds < 90 else f'{seconds / 60:.0f} min' if seconds < 5400 else f'{seconds / 3600:.1f} h' if seconds < 172_800 else f'{seconds / 86400:,.0f} days'


def lasted(data):
    """The seconds from the start to the end of a finished run, or None."""
    try:
        took = (datetime.fromisoformat(data['finished_at']) - datetime.fromisoformat(data['started_at'])).total_seconds()
        return took if took >= 0 else None          # Somebody has set the clock back.
    except (KeyError, TypeError, ValueError):
        return None


def plan_line(work):
    """What a run needs, before its start."""
    return (f'{work["expected_runs"]} runs at most, {work["expected_evaluations"]:,} tries at most, roughly {minutes(work["rough_seconds"])} and {work["disk_mib"]:,} MiB of disk: '
            f'{work["workloads_for_the_choice"]:,} workloads for the choice and {work["workloads_for_the_test"]:,} others for the test')


def named(row):
    """An algorithm with its setting. A simple rule has none."""
    return row['algorithm'] if not row['population'] else f'{row["algorithm"]} with population {row["population"]} and {spoken(row["iterations"], "iteration")}'


def amount(percent, objective, digits=1):
    """A difference in words. The score of another objective than power is no amount of power."""
    size, less = f'{abs(percent):.{digits}f} %', percent < 0
    return f'{size} {"less" if less else "more"} power' if objective == 'power' else f'a {size} {"lower" if less else "higher"} objective score'


def counted(number):
    return f'{number:,}' if number else 'none'


def needs(objective):
    return 'needs' if objective == 'power' else 'gives'


def between(row):
    """The interval that belongs to a claim, as sizes without a sign."""
    low, high = sorted(abs(row[key]) for key in ('low_percent', 'high_percent'))
    return ('just above 0' if low < .05 else f'{low:.1f}') + f' to {high:.1f} %'


def repeated(names):
    """What must be said if the same experiment was done before. The same plan and engine give the same result, so the numbers stay as good as they were, but they do not count twice."""
    return [f'This is the same experiment as {names[0]}' + (f' and {spoken(len(names) - 1, "more tuning run")}' if len(names) > 1 else '') + '; it adds no new evidence.'] if names else []


def same_plan(names):
    """Before the start, when the engine is not built yet."""
    return [f'{names[0]} has the same plan. If the engine is still the same, this is the same experiment and adds no new evidence. If the engine has changed, the test is not new.'] if names else []


def not_new(earlier, seed):
    """All that must be said about earlier runs before the start, from what tuning_earlier.earlier_runs has found."""
    return [*repeated(earlier.get('same_experiment_as') or ()), *same_plan(earlier.get('same_plan_as') or ()), *used_before(earlier.get('tested_before') or (), seed),
            *(text + ' Only if such a run has ended and you know that it has not tested on these workloads, move its folder out of the results folder. Otherwise use a new seed. A damaged run is named with every seed.' for text in not_known(earlier.get('not_checked') or ()))]


def used_before(names, seed):
    """The warning about other tuning runs that have tested on the same workloads. Somebody can have seen their results before this run."""
    return [f'{names[0]} has tested on the same workloads already' + (f', and so {"has 1 more tuning run" if len(names) == 2 else f"have {len(names) - 1} more tuning runs"}' if len(names) > 1 else '')
            + f'. A test is only fair if its workloads are new: use a seed that you have not used before, such as --set master_seed={3 if str(seed) == "2" else 2}.'] if names else []


def not_known(names):
    """The warning about tuning runs that cannot say what they have tested. Nothing may look as if nobody had tested before."""
    return [f'{names[0]}' + (f' and {spoken(len(names) - 1, "more tuning run")}' if len(names) > 1 else '')
            + f' could not be checked, so it is not known if {"it has" if len(names) == 1 else "they have"} tested on the same workloads.'] if names else []


class Words:
    """The sentences about one result. What can be used is (algorithm, population); a simple rule has no population."""

    def __init__(self, plan, selection, result):
        self.plan, self.selection, self.kind, self.count = plan, selection, result['objective'], result['workloads']
        self.rows = {((row['algorithm'], row['population']), (row['baseline'], row['baseline_population'])): row for row in result['comparisons']}
        self.missing = {(row['algorithm'], row['population']): row['without_placement'] for row in result['methods']}
        self.means = {(row['algorithm'], row['population']): row['mean_score'] for row in result['methods']}
        self.default = next(setting['population'] for setting in plan['settings'] if setting['default'])
        self.first, self.because = (plan['algorithms'][0], self.default), result['use']['because']
        self.best = selection['best_tuned']['algorithm'], selection['best_tuned']['population']
        self.rule = selection['best_rule']['algorithm'], None
        self.chosen = [(row['algorithm'], row['population']) for row in selection['settings']]
        self.use = result['use']['algorithm'], result['use']['population']
        self.over = result['use']['instead_of'] and (result['use']['instead_of']['algorithm'], result['use']['instead_of']['population'])
        self.lower = '' if self.kind == 'power' else ' Lower is better.'
        self.unseen = f'{self.count} workloads that the choice had not seen'

    def setting(self, one, joined='and'):
        return f'population {one[1]} {joined} ' + spoken(next(setting['iterations'] for setting in self.plan['settings'] if setting['population'] == one[1]), 'iteration')

    def called(self, one):
        return one[0] if one[1] is None else f'{one[0]} with its default' if one[1] == self.default else f'{one[0]} with {self.setting(one)}'

    def between_two(self, one, other):
        """(their comparison, is `one` the one that is measured?)"""
        return (self.rows[one, other], True) if (one, other) in self.rows else (self.rows[other, one], False)

    def against(self, one, other, name=None):
        """What the test says about `one`, as the rest of a sentence. `other` is its baseline."""
        row, name = self.rows[one, other], name or self.called(other)
        if row['decision'] != 'NO_CLAIM':
            return f'{needs(self.kind)} {amount(row["mean_percent"], self.kind)} than {name} ({between(row)})'
        if self.missing[one] != self.missing[other]:
            return f'left {counted(self.missing[one])} of {self.count} workloads without a placement, and {name} left {counted(self.missing[other])}'
        if row['pairs'] < row['workloads']:
            return f'cannot be compared with {name}, because ' + ('not every workload got a placement' if self.missing[one] else 'a score of 0 has no percentage')
        return {'ALL_EQUAL': f'gave the same result as {name} on every workload',
                'BELOW_PRACTICAL_SIZE': f'differs from {name} by less than 1 %, which is too small to count'}.get(row['reason'], f'is not reliably better or worse than {name}')

    def why(self):
        """What the recommendation rests on."""
        kind = self.kind
        if self.because == 'NOTHING_BETTER':
            return self.nothing_better()
        if self.because == 'CONTRADICTION':
            return f'On {self.unseen}, the comparisons contradict each other: each step to a better one leads back to one before it. So there is no clear reason to change.'
        row, measured = self.between_two(self.use, self.over)
        if self.because in ('PLACED_MORE', 'RULE_PLACED_MORE'):
            text = f'On {self.unseen} it left {counted(self.missing[self.use])} without a placement, and {self.called(self.over)} left {counted(self.missing[self.over])}. '
            if not row['pairs']:
                return text + f'No workload shows which of them {needs(kind)} {"less power" if kind == "power" else "a lower objective score"}, because none was placed by both.'
            both = f'On the {spoken(row["pairs"], "workload")} that both placed, '
            if abs(row['mean_percent']) < .05:
                return text + both + ('they need about the same power.' if kind == 'power' else 'they give about the same objective score.')
            return text + both + f'{"it" if measured else self.called(self.over)} {needs(kind)} {amount(row["mean_percent"], kind)}{"" if measured else " than it"}.{self.lower}'
        over = 'its default' if self.over == (self.use[0], self.default) else self.called(self.over)
        start = 'It needs no search. ' if self.because == 'RULE_BETTER' else ''
        text = f'{start}On {self.unseen}, ' + (f'it {needs(kind)} {amount(row["mean_percent"], kind)} than {over}' if measured else
                                               f'{self.called(self.over)} {needs(kind)} {amount(row["mean_percent"], kind)} than it') + f'.{self.lower}'
        return text if self.over == self.first else text + f' Compared directly with {self.called(self.first)}, it was not reliably better, but {self.called(self.first)} was reliably worse than another method.'

    def nothing_better(self):
        tested = [self.called(one) for one in dict.fromkeys((self.chosen[0], self.best)) if one != self.first] + [f'the best simple rule {self.rule[0]}']
        text = f'On {self.unseen}, ' + (f'{tested[0]} was not reliably better' if len(tested) == 1 else f'neither {" nor ".join(tested)} was reliably better') + '.'
        own, others = self.chosen[0] == self.first, listed([name for name, _ in self.chosen[1:]]) if self.best[0] == self.first[0] else ''
        if own:
            text += f' In the choice, no other population of {self.first[0]} looked better than its default' + (f', and {others} did not look better either' if others else '') + ', so none was compared with it.'
        elif others:
            text += f' In the choice, {others} did not look better than {self.called(self.best)}, so {"it was" if len(self.chosen) == 2 else "they were"} not compared with it.'
        return text

    def sure(self, warning, same='', unknown=''):
        """How far one can rely on it, without words from statistics. `warning`: the workloads of the test were used before. `same`: this experiment was done before.
        `unknown`: nobody knows if the workloads were used before."""
        trust = same and same + ' '
        trust += f'This test is not new, so it is less sure than its numbers look. {warning} ' if warning else 'It is not known if this test is new. ' if unknown else ''
        trust += unknown and unknown + ' '
        if self.because in ('PLACED_MORE', 'RULE_PLACED_MORE'):
            trust += 'This is a count, not a proof: other workloads can give another count.'
        elif self.because == 'CONTRADICTION':
            trust += 'Not sure: the workloads differ too much. More of them, with another --set replications, can give a clear answer.'
        elif self.because == 'NOTHING_BETTER':
            trust += f'A small gain can stay hidden with {self.count} workloads, but nothing that was compared is a reason to change.'
        else:
            row, measured = self.between_two(self.use, self.over)
            better, equal = row['lower'] if measured else row['higher'], f' and equal on {row["ties"]}' if row['ties'] else ''
            than = '' if self.over == self.first else f' than {self.called(self.over)}'
            trust += (f'In this test it was better{than} on {better} of {row["pairs"]}{equal}, by {between(row)}.' if warning or unknown else
                      f'Very sure for workloads like these: it was better{than} on {better} of {row["pairs"]}{equal}, and the real difference is most likely {between(row)}.')
        return trust + (f' It found no placement for {self.missing[self.use]} of the {self.count} workloads.' if self.missing[self.use] else '')

    def own_line(self, one):
        """What came out for the setting of one algorithm. It is no advice: that is only in the title."""
        if one[1] == self.default:
            return 'no other population looked better than its default in the choice, so none was tested'
        other = one[0], self.default
        good = self.rows[one, other]['decision'] == 'LOWER' or self.missing[one] < self.missing[other]
        return self.setting(one, 'with') + (' ' if good else ' looked best of its populations in the choice, but in the test it ') + self.against(one, other, 'its default')

    def methods(self):
        """The best tuned algorithm against the default of the first algorithm and against the best simple rule, and what was not compared."""
        name = f'the best simple rule {self.rule[0]}'
        found = ([self.against(self.best, self.first)] if self.best != self.first else []) + [self.against(self.best, self.rule, name)]
        text = (f'Of the tuned algorithms {listed([one for one, _ in self.chosen])}, {self.called(self.best)} was the best in the choice. On the other workloads it' if len(self.chosen) > 1 else
                f'On the workloads of the test, {self.called(self.best)}') + f' {"; it ".join(found)}.'
        if self.use not in (self.best, self.rule):
            text += f' {self.called(self.use)} {self.against(self.use, self.rule, name)}.'
        controls = self.plan['controls']
        return text + (f' {listed(controls)} {"was" if len(controls) == 1 else "were"} not compared with anything.' if controls else '') + ''.join(map(self.looks_better, controls))

    def looks_better(self, name):
        """A control is never recommended, but nobody should have to find out alone that its numbers are better."""
        one, start = (name, self.default), f' But in the test {name} '
        if self.missing[one] != self.missing[self.use]:
            return start + f'left {"only " + spoken(self.missing[one], "workload") if self.missing[one] else "none"} without a placement, and {self.called(self.use)} left {self.missing[self.use]}.' if self.missing[one] < self.missing[self.use] else ''
        if self.missing[one] or not self.means[self.use] or self.means[one] >= self.means[self.use] * .9995:
            return ''
        return start + f'had a mean score that was {100 - 100 * self.means[one] / self.means[self.use]:.1f} % lower than that of {self.called(self.use)}. A scenario run with both can show if that is reliable.'

    def nobody(self):
        """No recommendation: all that could be used found nothing."""
        others = [self.called(one) for one, left in self.missing.items() if left < self.count]
        return f'All {self.count} workloads of the test ended without a placement' + (f' for all that could be recommended. Only {listed(others)} placed some.' if others else '.')


def same_config(preset, changes, digest):
    """Does this preset with these changes still give the configuration of the run? A later version can have another preset with this name."""
    try:
        return hashlib.sha256(lattora_config.document_bytes(lattora_config.change(scenario.preset_config(preset), 'scenario', changes))).hexdigest() == digest
    except (KeyError, ValueError):
        return False


def use_command(data, use):
    """The scenario run with what is recommended, or None if the run has no folder."""
    arguments = data.get('arguments') or []
    preset = arguments[arguments.index('--preset') + 1] if '--preset' in arguments[:-1] else None
    if preset and same_config(preset, data.get('changes') or (), data.get('config_sha256')):
        given = ['--preset', preset, *(part for change in data.get('changes') or () if not change.startswith(('algorithms', 'optimizer')) for part in ('--set', change))]
    elif data.get('request_file'):
        given = ['--config', data['request_file']]
    else:
        return None
    setting = ['--set', f'optimizer.population={use["population"]}', '--set', f'optimizer.iterations={use["iterations"]}'] if use['population'] else ['--set', 'optimizer=null']
    return command('run', '--profile', 'scenario', *given, '--set', f'algorithms=["{use["algorithm"]}"]', *setting)


def answer(plan, selection, result, data=None, earlier=None):
    """All sentences, by what they are about. `earlier`: what runner.json says about earlier runs, if there is no `data`."""
    words, use, evaluations = Words(plan, selection, result), result['use'], result['evaluations']
    earlier = {name: list((data or earlier or {}).get(name) or ()) for name in EARLIER}
    warning, same = ' '.join(used_before(earlier['tested_before'], plan['config'].get('master_seed'))), ' '.join(repeated(earlier['same_experiment_as']))
    unknown = ' '.join(not_known(earlier['not_checked']))
    nothing = words.missing[words.use] == words.count
    title = ('No placement found' if all(left == words.count for left in words.missing.values()) else 'Nothing to recommend') if nothing else f'Use {named(use)}' + (', the default' if words.use == words.first else ', its default' if use['default'] else '')
    took = data and lasted(data)
    settings, method = [{'algorithm': one[0], 'text': words.own_line(one)} for one in words.chosen], words.methods()
    return {'title': title, 'why': words.nobody() if nothing else words.why(), 'how_sure': (same and same + ' ') + 'Use more or larger hosts, or a longer search.' if nothing else words.sure(warning, same, unknown),
            'command': use_command(data, use) if data and not nothing else None, **earlier,
            'settings': settings, 'method': method,
            'cost': f'{sum(evaluations.values()):,} tries' + (f' in {minutes(took)}' if took else '') + f': {evaluations["tuning"]:,} for the choice and {evaluations["evaluation"]:,} for the test.',
            'limit': (BRACKETS if ' %)' in ''.join([method, *(row['text'] for row in settings)]) else '') + LIMIT}


def blocks(said):
    """(heading or None, lines) in the order in which a person needs them."""
    wide = max(len(row['algorithm']) for row in said['settings'])
    return [(None, [said['title'] + '.', said['why']]), ('How sure is that?', [said['how_sure']]), *([('To use it', [said['command']])] if said['command'] else []),
            ('Settings, chosen on the first workloads and tested on the others', [f'{row["algorithm"]:<{wide}}  {row["text"]}' for row in said['settings']]),
            ('Methods', [said['method']]), ('What it cost', [said['cost'], said['limit']])]


def lines(said, width=110):
    """For a terminal. A command stays in one line, because it is copied."""
    result = []
    for heading, texts in blocks(said):
        result += ([''] if result else []) + ([heading] if heading else [])
        for text in texts:
            result += ['  ' + text] if text == said['command'] else textwrap.wrap(text.replace(' %', '\0%'), width, initial_indent='  ' * bool(heading), subsequent_indent='  ' * bool(heading) + ('    ' if heading and heading.startswith('Settings') else ''),
                                                                                  drop_whitespace=True, replace_whitespace=False)
    return [line.replace('\0', ' ') for line in result]
