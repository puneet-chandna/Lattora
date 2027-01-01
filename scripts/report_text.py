"""The sections of a report in plain words. Every number in a statement comes from a table cell (see report_tables.say)."""
import report_stats as stats
from report_tables import Block, Report, say

SHORT_LIST = 4
PERCENTILE = ('The 95th percentile is the value that 95 % of the sorted values do not exceed. Between two values it is '
              'interpolated linearly (type 7).')
REASON_CODES = 'The reason codes of the table are explained under "How a claim is decided".'
LLM = ('This report was made without a language model, and it does not need one. `evidence.json` holds its facts in a short, '
       'structured form with the table cell behind every number. You may give that file to a model of your choice. Text from a '
       'model is an interpretation, not evidence and not a second check: compare every number and every conclusion in it with '
       '`evidence.json`, and keep the name of the model, its settings and the file together with the text. Lattora sends nothing '
       'to any service.')


def names(values):
    return ', '.join(values[:-1]) + (' and ' if len(values) > 1 else '') + values[-1]


def comparison_fact(table, key, measure, who):
    """One comparison as one sentence: a claim, or NO_CLAIM with its reason and what was observed."""
    row = table.index[key]
    cells = {name: table.at(key, name) for name in ('mean_percent', 'low_percent', 'high_percent', 'pairs', 'decision', 'workloads')}
    against = f'{who} against {row["baseline"]}, {measure.lower()}'
    work = ''
    if row.get('work_difference_percent') is not None and row['mean_percent'] is not None:
        cells['work'] = table.at(key, 'work_difference_percent')
        work = ' Mean difference in work done: {work} %.'
    if row['decision'] != 'NO_CLAIM':
        return say(f'**{against}: {{decision}}.** {{mean_percent}} % on average, interval {{low_percent}} % to {{high_percent}} %, '
                   'from {pairs} workloads.' + work, **cells)
    observed = ' Observed mean difference: {mean_percent} % over {pairs} of {workloads} workloads.' if row['mean_percent'] is not None else ''
    if not observed:
        cells = {'decision': cells['decision']}
    return say(f'{against}: {{decision}}. {stats.REASONS[row["reason"]]}{observed}{work}', **cells)


def decisions(data, measures):
    """All comparisons in table order, one sentence each."""
    table = data['tables']['comparisons']
    return Block('list', [comparison_fact(table, key, measures[key[0]], key[1]) for key in table.index])


def answer(data, measures):
    """The comparisons in short: each one if there are few, otherwise the names behind each decision and reason."""
    table = data['tables'].get('comparisons')
    if table is None:
        return 'There is nothing to compare: the run contains only one method.'
    if len(table.rows) <= SHORT_LIST:
        return decisions(data, measures)
    lines = []
    for measure, title in measures.items():
        groups = {}
        for key, row in table.index.items():
            if key[0] == measure:
                groups.setdefault((row['decision'], row['reason']), []).append(key[1])
        for decision, start in (('LOWER', ' lower (better) than'), ('HIGHER', ' higher (worse) than'), ('NO_CLAIM', ', NO_CLAIM against')):
            for (_, reason), found in ((group, found) for group, found in groups.items() if group[0] == decision):
                why = ' ' + stats.REASONS[reason] if decision == 'NO_CLAIM' else ''
                lines.append(f'{title}{start} {data["baseline"]}: {names(found)}.{why}')
    return Block('list', lines)


def replay(data):
    return ' --replay' if data.get('replay') else ''


def rules_section(report, data, *more):
    family = len(data['tables']['comparisons'].rows) if 'comparisons' in data['tables'] else 0
    report.settings['comparisons_in_family'] = family
    report.settings['baseline_source'] = 'default' if data['baseline'] == data['default_baseline'] else 'chosen'
    report.section('How a claim is decided',
                   'LOWER and HIGHER compare with the baseline. Lower is better for every measure here. Everything that does not '
                   'meet all rules below is `NO_CLAIM`: this report never picks a winner because one is wanted.',
                   Block('list', [stats.FIXED_BASELINE if data['baseline'] == data['default_baseline']
                                  else stats.CHOSEN_BASELINE.format(default=data['default_baseline']), *stats.RULES, *more]), 'What the methods assume:', Block('list', list(stats.ASSUMPTIONS)),
                   'What the reasons mean:', Block('list', [f'`{code}`: {text}' for code, text in stats.REASONS.items()]))


def closing(report, kind, data, limits, options, command=None):
    """`command`: how to repeat the experiment, if that is not the request of one run."""
    report.section('Limits', Block('list', limits))
    report.section('Repeat this report', 'Use the run directory that this report describes. The first command checks the run with the '
                   'independent validator, the second writes the report again.',
                   Block('code', f'lattora validate RUN_DIRECTORY\nlattora report RUN_DIRECTORY{options} --output NEW_DIRECTORY'),
                   'In a source checkout the second command is also `python3 scripts/run_report.py`, with the same arguments. The same '
                   'input and settings give the same bytes: compare the `outputs` hashes in the two `manifest.json` files.',
                   'To repeat the experiment itself, use the recorded request and the engine version from the table "The run":',
                   Block('code', command or f'lattora run --profile {kind} --config RUN_DIRECTORY/config/requested.json'
                         + (' --placement RUN_DIRECTORY/config/placement.csv' if 'placement' in data['resolved'] else '')),
                   *(['The VMs are the ones of the example `recorded-cloud`, and the request does not have them. To repeat the experiment, copy `config/requested.json` and '
                      '`traces/replication-0.csv` to a new folder, set `trace.file` in the copied request to `replication-0.csv`, and run that request. If no setting was changed, this is the same: `lattora run --profile dynamic --preset recorded-cloud`.'] if data.get('cloud') else
                     ['This run used your own trace, which is not part of the request. Copy `config/requested.json` and '
                      '`traces/replication-0.csv` to a new folder, set `trace.file` in the copied request to `replication-0.csv`, and run that request.']
                     if 'trace' in data['resolved'] else []),
                   'A repeated experiment has another run ID and other measured times. All other results must be equal.')
    report.section('Files', Block('list', [f'`{table.file}`: {table.title}' for table in report.tables.values()]),
                   '`manifest.json` has the SHA-256 of every input and output file, the analysis version and all settings. The tables '
                   'keep all digits; this text rounds. The original run was only read.', LLM)


def start(kind, data):
    report = Report(kind, f'Analysis of {kind} run {data["resolved"]["name"]}', data['manifest']['run_id'])
    for table in data['tables'].values():
        report.add(table)
    return report
