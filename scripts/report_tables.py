"""Tables, statements and sections of a report (stdlib only).

A statement never contains a number typed by hand: `say` fills its text from table cells and remembers them, so
every number in the report names the CSV file, row and column it came from. Markdown and HTML show the same sections.
"""
import csv
from collections import namedtuple
import io

SHOWN_ROWS = 40

# digits: decimals for reading, or AUTO by size. names: how the report spells the text values of a column.
Column = namedtuple('Column', 'key label digits names', defaults=(None, None))
AUTO = 'auto'
Cell = namedtuple('Cell', 'table row column value text')
Fact = namedtuple('Fact', 'text cells')
# Kinds: text, fact, list, code, table, columns (a table and the keys to print), data (a table only as a file), chart.
Block = namedtuple('Block', 'kind value')
Section = namedtuple('Section', 'title blocks')


def show(value, digits=None):
    """A value for reading; the CSV file keeps every digit."""
    if value is None:
        return '–'
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if isinstance(value, int):
        return f'{value:,}'
    if isinstance(value, float):
        if digits is None and value.is_integer():
            digits = 0
        if digits == AUTO:
            digits = 0 if abs(value) >= 1000 else 2 if abs(value) >= 10 else 4
        digits = 2 if digits is None else digits
        text = f'{value:,.{digits}f}'
        if value and not float(text.replace(',', '')):
            limit = f'{10 ** -digits:.{digits}f}'
            return f'under {limit}' if value > 0 else f'above -{limit}'
        return text.replace('-0.' + '0' * digits, '0.' + '0' * digits) if not value else text
    return str(value)


class Table:
    """One CSV file. `keys` are the columns that identify a row; `shown` are those printed in the report."""

    def __init__(self, name, title, keys, columns, rows, shown=None):
        self.name, self.title, self.keys, self.columns = name, title, tuple(keys), tuple(columns)
        self.by_key = {column.key: column for column in self.columns}
        self.rows = [{column.key: row[column.key] for column in self.columns} for row in rows]
        self.shown = tuple(shown or self.by_key)
        self.index = {tuple(row[key] for key in self.keys): row for row in self.rows}
        if len(self.index) != len(self.rows):
            raise ValueError(f'{name}: two rows have the same key')

    @property
    def file(self):
        return f'tables/{self.name}.csv'

    def at(self, key, column):
        """The cell of the row with this key (one value, or a tuple in the order of `keys`)."""
        key = key if isinstance(key, tuple) else (key,)
        value = self.index[key][column]
        return Cell(self.file, dict(zip(self.keys, key)), column, value, show(value, self.by_key[column].digits))

    def csv(self):
        stream = io.StringIO()
        writer = csv.writer(stream, lineterminator='\n')
        writer.writerow(self.by_key)
        for row in self.rows:
            writer.writerow('' if value is None else str(value).lower() if isinstance(value, bool) else value for value in row.values())
        return stream.getvalue()

    def printed(self, shown=None):
        """(labels, which columns are numbers, rows of text, number of rows left out)."""
        columns = [self.by_key[key] for key in shown or self.shown]
        # A column of numbers may have gaps; yes and no are text.
        numeric = [{type(row[column.key]) for row in self.rows} <= {int, float, type(None)} for column in columns]
        rows = [[(column.names or {}).get(row[column.key]) or show(row[column.key], column.digits) for column in columns]
                for row in self.rows[:SHOWN_ROWS]]
        return [column.label for column in columns], numeric, rows, max(0, len(self.rows) - SHOWN_ROWS)


def say(template, **cells):
    """A statement whose numbers are table cells: say('{a} VMs', a=table.at(...))."""
    return Fact(template.format(**{name: cell.text for name, cell in cells.items()}), tuple(cells.values()))


class Report:
    """What both output formats show. `tables` keeps the order in which they were added."""

    def __init__(self, kind, title, run_id):
        self.kind, self.title, self.run_id = kind, title, run_id
        self.tables, self.sections, self.settings = {}, [], {}

    def add(self, table):
        self.tables[table.name] = table
        return table

    def section(self, title, *blocks):
        """Plain strings become text, facts and tables their own block; None is left out."""
        made = []
        for block in blocks:
            if block is None:
                continue
            kind = ('text' if isinstance(block, str) else 'fact' if isinstance(block, Fact) else 'table' if isinstance(block, Table)
                    else 'list' if isinstance(block, (list, tuple)) and not isinstance(block, Block) else None)
            made.append(block if kind is None else Block(kind, block))
        self.sections.append(Section(title, made))

    def facts(self):
        """(section title, fact) in reading order, also those inside lists."""
        for section in self.sections:
            for block in section.blocks:
                for entry in block.value if block.kind == 'list' else (block.value,):
                    if isinstance(entry, Fact):
                        yield section.title, entry
