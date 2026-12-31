"""The answer of a tuning run in words, from its plan, choice and result. For the terminal, the app, JSON and the report.

It must make sense to somebody who knows no statistics: first what to use and how sure that is, then what every algorithm showed. The
interval stands behind each number.
"""
from datetime import datetime
import textwrap

from lattora_json import command

BRACKETS = 'The numbers in brackets say where the real difference most likely is. '
LIMIT = 'This holds for workloads like these. A setting that was not tried can be better.'


def spoken(value, unit):
    return f'{value:,} {unit}' + ('' if value == 1 else 's')


def minutes(seconds):
    return f'{seconds:.0f} s' if seconds < 90 else f'{seconds / 60:.0f} min' if seconds < 5400 else f'{seconds / 3600:.1f} h'


def lasted(data):
    """The seconds from the start to the end of a finished run, or None."""
    try:
        return (datetime.fromisoformat(data['finished_at']) - datetime.fromisoformat(data['started_at'])).total_seconds()
    except (KeyError, TypeError, ValueError):
        return None


def plan_line(work):
    """What a run needs, before its start."""
    return (f'{work["expected_runs"]} runs at most, {work["expected_evaluations"]:,} tries at most, roughly {minutes(work["rough_seconds"])}: {work["workloads_for_the_choice"]} workloads '
            f'for the choice and {work["workloads_for_the_test"]} others for the test')


def named(row, population='population', iterations=None):
    """An algorithm with its setting. A simple rule has none."""
    number = row[population]
    return row['algorithm'] if not number else f'{row["algorithm"]} with population {number} and {spoken(iterations or row["iterations"], "iteration")}'


def amount(percent, objective, digits=1):
    """A difference in words. The score of another objective than power is no amount of power."""
    size, less = f'{abs(percent):.{digits}f} %', percent < 0
    return f'{size} {"less" if less else "more"} power' if objective == 'power' else f'a {size} {"lower" if less else "higher"} objective score'


def needs(objective):
    return 'needs' if objective == 'power' else 'gives'


def between(row):
    """The interval that belongs to a claim, as sizes without a sign."""
    low, high = sorted(abs(row[key]) for key in ('low_percent', 'high_percent'))
    return f'{low:.1f} to {high:.1f} %'


def found(plan, selection, result):
    """What is used in most sentences: (the comparison of each algorithm with its default, that of the best method, that with the best rule)."""
    return result['comparisons'][:-2], result['comparisons'][-2], result['comparisons'][-1]


def iterations(plan, population):
    return next(setting['iterations'] for setting in plan['settings'] if setting['population'] == population)


def why(plan, result, own, method, rule):
    """One sentence: what the recommendation rests on."""
    use, kind, count = result['use'], result['objective'], f'{result["workloads"]} workloads that the choice had not seen'
    first = f'{own[0]["algorithm"]} with its default'
    missing = {(row['algorithm'], row['population']): row['without_placement'] for row in result['methods']}
    left = missing[use['algorithm'], use['population']]
    lower = '' if kind == 'power' else ' Lower is better.'
    if use['because'] == 'BETTER_SETTING':
        return f'On {count} it {needs(kind)} {amount(own[0]["mean_percent"], kind)} than the default.{lower}'
    if use['because'] == 'BETTER_METHOD':
        return f'On {count} it {needs(kind)} {amount(method["mean_percent"], kind)} than {first}.{lower}'
    if use['because'] in ('PLACED_MORE', 'RULE_PLACED_MORE'):
        return f'On {count} it left {left} without a placement, and {first} left {missing[own[0]["baseline"], own[0]["baseline_population"]]}.'
    if use['because'] == 'RULE_BETTER':
        return f'It needs no search, and on {count} the best search {needs(kind)} {amount(rule["mean_percent"], kind)}.{lower}'
    return f'On {count}, neither another population nor another method was reliably better.'


def sure(result, own, method, rule):
    """How far one can rely on it, without words from statistics."""
    use = result['use']
    row = {'BETTER_SETTING': own[0], 'BETTER_METHOD': method, 'RULE_BETTER': rule}.get(use['because'])
    if row:
        better = row['lower'] if row['decision'] == 'LOWER' else row['higher']
        return f'Very sure for workloads like these: it was better on {better} of {row["pairs"]}, and the real difference is most likely {between(row)}.'
    if use['because'] in ('PLACED_MORE', 'RULE_PLACED_MORE'):
        return 'This is a count, not a proof: other workloads can give another count.'
    return f'A small gain can stay hidden with {result["workloads"]} workloads, but nothing here is a reason to change.'


def own_line(plan, result, row):
    """What came out for the setting of one algorithm."""
    chosen, kind = row['population'], result['objective']
    if chosen == row['baseline_population']:
        return 'the default was the best of its settings'
    setting = f'population {chosen} with {spoken(iterations(plan, chosen), "iteration")}'
    if row['decision'] == 'LOWER':
        return f'{setting} {needs(kind)} {amount(row["mean_percent"], kind)} than its default ({between(row)})'
    if row['decision'] == 'HIGHER':
        return f'keep the default, because {setting} looked best but was then reliably worse'
    if row['reason'] == 'MISSING_PAIRS':
        return f'keep the default, because not every workload got a placement, so {setting} cannot be compared'
    return f'keep the default, because {setting} was not reliably better'


def method_line(plan, result, method, rule):
    """The best method against the default of the first algorithm and against the best simple rule."""
    kind, name = result['objective'], named(method, iterations=iterations(plan, method['population']))

    def against(row, other, place=''):
        if row['decision'] in ('LOWER', 'HIGHER'):
            return f'{needs(kind)} {amount(row["mean_percent"], kind)} than {other}{place} ({between(row)})'
        return f'cannot be compared with {other}{place}, because not every workload got a placement' if row['reason'] in ('MISSING_PAIRS', 'NO_PAIRS') else f'is not reliably better than {other}{place}'
    tests = [] if (method['algorithm'], method['population']) == (method['baseline'], method['baseline_population']) else [against(method, f'{method["baseline"]} with its default')]
    return f'{name} was the best in the choice. On the other workloads it {" and ".join((*tests, against(rule, rule["baseline"], ", the best simple rule")))}.'


def use_command(data, use):
    """The scenario run with what is recommended, or None if the run has no folder."""
    arguments = data.get('arguments') or []
    if '--preset' in arguments[:-1]:
        given = ['--preset', arguments[arguments.index('--preset') + 1], *(part for change in data.get('changes') or () if not change.startswith(('algorithms', 'optimizer')) for part in ('--set', change))]
    elif data.get('request_file'):
        given = ['--config', data['request_file']]
    else:
        return None
    setting = ['--set', f'optimizer.population={use["population"]}', '--set', f'optimizer.iterations={use["iterations"]}'] if use['population'] else ['--set', 'optimizer=null']
    return command('run', '--profile', 'scenario', *given, '--set', f'algorithms=["{use["algorithm"]}"]', *setting)


def answer(plan, selection, result, data=None):
    """All sentences, by what they are about."""
    own, method, rule = found(plan, selection, result)
    use, count, evaluations = result['use'], result['workloads'], result['evaluations']
    left = next(row['without_placement'] for row in result['methods'] if (row['algorithm'], row['population']) == (use['algorithm'], use['population']))
    if left == count:
        title = 'No method found a place for all VMs'
        reason, trust = f'All {count} workloads of the test ended without a placement.', 'Use more or larger hosts, or a longer search.'
    else:
        title = f'Use {named(use)}' + (', the default' if use['default'] else '')
        reason, trust = why(plan, result, own, method, rule), sure(result, own, method, rule)
        if left:
            trust += f' It found no placement for {left} of the {count} workloads.'
    took = data and lasted(data)
    return {'title': title, 'why': reason, 'how_sure': trust, 'command': use_command(data, use) if data and left < count else None,
            'settings': [{'algorithm': row['algorithm'], 'text': own_line(plan, result, row)} for row in own],
            'method': method_line(plan, result, method, rule),
            'cost': f'{sum(evaluations.values()):,} tries' + (f' in {minutes(took)}' if took else '') + f': {evaluations["tuning"]:,} for the choice and {evaluations["evaluation"]:,} for the test.',
            'limit': (BRACKETS if any(row['decision'] in ('LOWER', 'HIGHER') for row in result['comparisons']) else '') + LIMIT}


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
