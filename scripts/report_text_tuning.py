"""The report of a `tuning` run."""
import cpu_sharing
import report_stats as stats
from report_tables import Block, say
import report_text as text
import scenario_runner as scenario


def build(data):
    tables, answer, plan = data['tables'], data['answer'], data['plan']
    report = text.start('tuning', data)
    at = lambda fact: tables['run'].at(fact, 'value')
    report.section('Short answer', f'**{answer["title"]}.** {answer["why"]}', f'How sure is that? {answer["how_sure"]}',
                   Block('list', [f'{row["algorithm"]}: {row["text"]}.' for row in answer['settings']]), answer['method'],
                   say('It cost {choice} tries for the choice and {test} for the test.', choice=at('evaluations_for_the_choice'), test=at('evaluations_for_the_test')), shared_cpu(data), answer['limit'])
    report.section('The run', say('Each setting was tried on the same {choice} workloads. The best population of each tuned algorithm and the best simple rule there were then tested on {test} other workloads. No workload is in both sets.',
                                  choice=at('workloads_for_the_choice'), test=at('workloads_for_the_test')),
                   say('The independent validator checked the run before this analysis: {check}.', check=at('independent_check')), tables['run'])
    report.section('The test', ('The choice did not know these workloads, but the test is not new, so these numbers count less. ' + data['warning'] if data['warning'] else
                                'The choice did not know these workloads, but it is not known if the test is new.' if data['unknown'] else
                                'These numbers count, because the choice did not know these workloads.') + ''.join(' ' + words for words in (data['unknown'], data['same']) if words) + ' A negative difference is a lower objective score, which is better.',
                   Block('list', [fact(tables['comparisons'], key, data['words']) for key in tables['comparisons'].index]), tables['comparisons'], text.REASON_CODES, tables['algorithms'],
                   'Means cover placed workloads only, so two methods with different counts of workloads without a placement are not directly comparable in the last table.')
    report.section('The choice', 'These numbers only made the choice. They look too good, because the best of several settings is partly the luckiest one, so they are not a result.', tables['choice'])
    report.settings['comparisons_in_family'] = len(tables['comparisons'].rows)
    report.section('How a claim is decided', 'All of this was written to `plan.json` before the first run, together with all workloads.', 'The choice:', Block('list', plan['rules_of_choice']),
                   'The test:', Block('list', plan['rules_of_test']), 'What to use:', Block('list', plan['rules_of_use']), 'What the methods assume:', Block('list', list(stats.ASSUMPTIONS)),
                   'What the reasons mean:', Block('list', [f'`{code}`: {meaning}' for code, meaning in stats.REASONS.items()]))
    given = ' --populations ' + ','.join(map(str, plan['populations'])) if plan['populations'] else ''
    text.closing(report, 'tuning', data, limits(data), text.replay(data), f'lattora run --profile tuning --config RUN_DIRECTORY/tuning-request.json{given}')
    return report


def fact(table, key, words):
    """One comparison as one sentence, as text.comparison_fact does it, but with the setting."""
    row = table.index[key]
    who, base = words.called(key[:2]), words.called(key[2:])
    cells = {name: table.at(key, name) for name in ('mean_percent', 'low_percent', 'high_percent', 'pairs', 'decision', 'workloads')}
    if row['decision'] != 'NO_CLAIM':
        return say(f'**{who} against {base}: {{decision}}.** {{mean_percent}} % on average, interval {{low_percent}} % to {{high_percent}} %, from {{pairs}} workloads.', **cells)
    seen = ' Observed mean difference: {mean_percent} % over {pairs} of {workloads} workloads.' if row['mean_percent'] is not None else ''
    return say(f'{who} against {base}: {{decision}}. {stats.REASONS[row["reason"]]}{seen}', **(cells if seen else {'decision': cells['decision']}))


def shared_cpu(data):
    cpu = scenario.cpu_of(data['resolved'])
    return f'**{" ".join((cpu_sharing.sentence(cpu), *cpu_sharing.warnings(cpu)))}**' if cpu else None


def limits(data):
    result = ['The recommendation holds for workloads from this configuration, for these hosts and for about this number of tries. Other tries need another tuning run.',
              'Only the listed populations were tried, and nothing else about the searches was changed. A setting that was not tried can be better.',
              *filter(None, [data['same'], data['unknown']]), data['warning'] or 'The files show that no workload is in both sets. They cannot show that nobody has tried other seeds before.',
              'The model is static: all VMs start together, none moves and none waits. Power is predicted with a linear curve and is not measured in a real datacenter.']
    if data['plan']['objective'] != 'power':
        result.append(f'The objective is {data["plan"]["objective"]}, so a lower score need not mean less power.')
    return result
