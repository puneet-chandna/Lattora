"""A report as Markdown, and its facts as evidence.json."""
import json

MAX_FACTS = 200


def cell(text):
    return text.replace('|', '\\|').replace('\n', ' ')


def table(value, shown=None):
    labels, numeric, rows, left_out = value.printed(shown)
    yield '| ' + ' | '.join(map(cell, labels)) + ' |'
    yield '|' + '|'.join(' ---: ' if right else ' --- ' for right in numeric) + '|'
    for row in rows:
        yield '| ' + ' | '.join(map(cell, row)) + ' |'
    yield ''
    yield source(value, left_out)


def source(value, left_out):
    return f'{value.title}. {f"{left_out:,} more rows are in the file. " if left_out else ""}Data: `{value.file}`'


def fact(value):
    """The statement, followed by the files its numbers come from."""
    files = dict.fromkeys(cell.table for cell in value.cells)
    return value.text + (' (' + ', '.join(f'`{file}`' for file in files) + ')' if files else '')


def entry(value):
    return value if isinstance(value, str) else fact(value)


def blocks(section):
    for kind, value in section.blocks:
        if kind == 'text':
            yield value
        elif kind == 'fact':
            yield fact(value)
        elif kind == 'list':
            yield '\n'.join('- ' + entry(item) for item in value)
        elif kind == 'code':
            yield f'```sh\n{value}\n```'
        elif kind == 'table':
            yield '\n'.join(table(value))
        elif kind == 'columns':
            yield '\n'.join(table(*value))
        elif kind == 'data':
            yield f'{value.title}. Data: `{value.file}`'
        elif kind == 'chart':
            yield f'*Chart in `report.html`: {value.title}. Data: `{value.table.file}`*'


def markdown(report):
    parts = [f'# {report.title}', f'Run `{report.run_id}`']
    for section in report.sections:
        parts.append('## ' + section.title)
        parts.extend(blocks(section))
    return '\n\n'.join(parts) + '\n'


def evidence(report, version):
    """A bounded package of facts: each statement with the exact value, file, row and column of every number in it."""
    # A statement can stand in two sections; it is one fact.
    unique = {value.text: (title, value) for title, value in reversed(list(report.facts()))}
    facts = [{'id': f'F{number}', 'section': title, 'statement': value.text.replace('**', ''),
              'cells': [{'file': cell.table, 'row': cell.row, 'column': cell.column, 'value': cell.value} for cell in value.cells]}
             for number, (title, value) in enumerate(reversed(unique.values()), 1)]
    limits = next(section for section in report.sections if section.title == 'Limits')
    comparisons = report.tables.get('comparisons')
    decisions = [{'id': '/'.join(('comparison', *(str(row[key]) for key in comparisons.keys if row[key] is not None))), **row} for row in comparisons.rows] if comparisons else []
    results = report.tables['algorithms' if 'algorithms' in report.tables else 'replanners']
    return {'evidence_version': 1, 'analysis_version': version, 'kind': report.kind, 'run_id': report.run_id,
            'use': 'Facts for a person or a language model. A text made from them is interpretation, not evidence: every number and '
                   'conclusion in it must be found here. Name the fact ID (F1, F2, ...) for each statement. Do not calculate new numbers '
                   'and do not turn NO_CLAIM into a winner.',
            'settings': report.settings,
            'results': {'file': results.file, 'rows': results.rows}, 'decisions': decisions,
            'limits': [entry if isinstance(entry, str) else entry.text for block in limits.blocks for entry in block.value],
            'facts': facts[:MAX_FACTS], 'facts_left_out': max(0, len(facts) - MAX_FACTS)}


def as_json(value):
    return json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
