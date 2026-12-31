"""Everything that is known about one run: its numbers, what was checked, what may be said, its files and how to repeat it."""
import json

from rich.console import Group
from rich.padding import Padding
from rich.table import Table
from rich.text import Text
from textual import work
from textual.binding import Binding

from cloudsim_results import build_result_summary
import cpu_sharing
from lattora_jobs import clean
from algorithm_table import GIVEN
from lattora_names import at_home, called, DAMAGED, lasted, real, titled
from lattora_page import contained, Log, NOT_DRAWN, Reading
import lattora_runs as runs
import scenario_runner as scenario
from lattora_run_text import trouble
from lattora_widgets import Keys
import lattora_words as words


def facts(rows, c):
    table = Table.grid(padding=(0, 2))
    table.add_column(no_wrap=True)
    table.add_column(overflow='fold')
    for name, value in rows:
        table.add_row(Text(name, c['muted']), Text(clean(value), c['text']))
    return table


def numbers(algorithms, c, planners):
    """The means of every algorithm. A run without a value has none: a dash, never a zero."""
    shown = lambda value, digits: '–' if value is None else f'{value:,.{digits}f}'
    many = len({row['scenario'] for row in algorithms}) > 1
    timed = any(row['runtime_ms'] is not None for row in algorithms)
    table = Table(box=None, padding=(0, 2, 0, 0), pad_edge=False, show_edge=False, header_style=c['muted'])
    for name in ('Planner' if planners else 'Algorithm', *(['Workload'] if many else []), 'Cases', 'Energy', 'Late', *(['Time'] if timed else [])):
        table.add_column(name, justify='left' if name in ('Planner', 'Algorithm', 'Workload') else 'right', no_wrap=True)
    for row in algorithms:
        late = row.get('sla_text') or shown(None if row['sla'] is None else 100 * row['sla'], 3)
        table.add_row(Text(clean(called(row['algorithm'])), c['text']), *([Text(clean(row['scenario']), c['muted'])] if many else []), Text(f'{row["cases"]:,}', c['text']),
                      Text('no placement' if row['energy_j'] is None else shown(row['energy_j'] / 1000, 2) + ' kJ', c['warm'] if row['energy_j'] is not None else c['muted']),
                      Text(late + (' %' if late != '–' else ''), c['text']), *([Text('–' if row['algorithm'] == GIVEN else shown(row['runtime_ms'], 1) + ' ms', c['text'])] if timed else []))
    return table


class Details(Reading):
    BINDINGS = [Binding('m', 'record', show=False), Binding('l', 'log', show=False), Binding('v', 'validate', show=False)]

    def __init__(self, data):
        super().__init__(f'{titled(data)} / Details')
        self.data, self.found, self.whole = data, None, False

    def opened(self):
        self.collect()

    @work(thread=True, exclusive=True)
    def collect(self):
        """Reading and comparing the files of a large run takes a moment."""
        try:
            files = runs.files(self.data)
        except DAMAGED:
            files = {'log': f'{self.data["output_directory"]}/console.log', 'run_directory': None, 'tables': []}
        try:
            found = build_result_summary(self.data), runs.repeat(self.data), files
        except Exception as error:
            self.hand_over(self.changed, error)
        else:
            self.hand_over(self.show, found)

    def broken(self, error):
        c = self.app.colours
        self.query_one('#w-words').update(Text.assemble((NOT_DRAWN + '\n', f'bold {c["error"]}'), (f'Something in it cannot be shown in this window ({clean(error)[:120] or type(error).__name__}). Another key or another size of the window tries it again.', c['text'])))

    def changed(self, error):
        """The record cannot be shown as numbers. What is known for sure is where its files are."""
        c, self.found = self.app.colours, None
        self.query_one(Keys).set(('l', 'log', 'log'), ('esc', 'back', 'back'))
        self.query_one('#w-words').update(Group(Text('The files of this run have changed', f'bold {c["error"]}'), Text(clean(runs.damaged(self.data, error).message) + ' Do not use its numbers.', c['text']),
                                                Text('\nFiles', f'bold {c["text"]}'), Text(clean(self.data['output_directory']), c['text'])))

    def show(self, found):
        self.found = found
        self.redraw()

    @contained
    def redraw(self):
        if not self.found:
            return
        c, data, (summary, (again, why), files) = self.app.colours, self.data, self.found
        self.query_one(Keys).set(('↑↓', 'scroll', 'move(1)'), ('m', 'less' if self.whole else 'everything recorded', 'record'), ('l', 'log', 'log'),
                                 *[('v', 'check again', 'validate')] if data['state'] == 'complete' else (), ('esc', 'back', 'back'))
        if self.whole:
            exact = [f'{name}: {value}' for name, value in summary['overview']] + [f'{check["label"]} [{check["status"]}]: {check.get("detail", "")}' for check in summary['checks']] + [str(note) for note in summary['notes']]
            record = json.dumps({key: value for key, value in data.items() if key not in ('damaged', 'abandoned')}, indent=2, ensure_ascii=False)
            self.query_one('#w-words').update(Group(*([Text('In exact terms', f'bold {c["text"]}'), Text(clean('\n'.join(exact)) + '\n', c['text'])] if exact else []),
                                                    Text('The record of the run', f'bold {c["text"]}'), Text(clean(record), c['text'])))
            return
        heading = lambda text: Text('\n' + text, f'bold {c["text"]}')
        problem, parts = runs.problem(data), []
        if problem:
            failed = trouble(problem, data)
            parts += [Text(failed.title, f'bold {c["text" if failed.calm else "error"]}'), Text(clean(problem.message), c['text']), Text(clean(problem.fix), c['muted'])]
        elif summary['error']:
            parts += [Text('The files of this run were changed or are missing, so no number is shown', f'bold {c["error"]}'), Text(clean(summary['error']), c['text'])]
        told = [words.fact(*entry) for entry in summary['overview']]
        parts.append(facts([('Name', real(data)), ('Run', files['log'].rpartition('/')[0].rpartition('/')[2]), ('Started', str(data.get('started_at', '')).replace('T', ' ')[:19] + ' UTC'),
                            *([] if any(name == 'Took' for name, _ in told) else [('Took', lasted(runs.seconds(data)) or 'unknown')]), *told], c))
        unplaced = any('found no feasible placement' in str(note) for note in summary['notes'])
        if summary['algorithms'] and not summary['error']:
            parts += [heading('Averages of all cases'), numbers(summary['algorithms'], c, data['profile'] == 'dynamic'), Text('Energy is simulated. ' + ('"Late" are the VMs that needed more than 1.1 times their time since they came. It is a range, because some VMs still ran at the end.' if data['profile'] == 'dynamic'
                                                         else '"Late" are the VMs that failed, or needed more than 1.1 times as long as alone.'), c['muted'])]
            if unplaced:
                parts.append(Text('Not every algorithm placed every set of VMs. These averages are over different VMs, so do not compare them.', c['text']))
        if summary['checks'] and not summary['error']:
            parts.append(heading('What was checked'))
            for title, text, passed in map(words.check, summary['checks']):
                parts += [Text.assemble(('✓ ' if passed else '  ', c['high']), (clean(title), c['text'])), Padding(Text(clean(text), c['muted']), (0, 0, 0, 2))]
        if summary['notes'] and not summary['error']:
            parts += [heading('What it means'), *(Text(clean(words.note(note, unplaced)), c['text']) for note in summary['notes']),
                      *(Text(text, c['text']) for text in cpu_sharing.warnings(scenario.cpu_of(data['resolved_config']) if data['profile'] == 'scenario' and data.get('resolved_config') else None))]
        parts += [heading('Files'), facts([('Folder', at_home(data['output_directory'])), ('Log', at_home(files['log'])), *([('Tables', f'{at_home(files["run_directory"])}:\n' + '\n'.join(files['tables']))] if files['tables'] else [])], c),
                  heading('Again in a shell'), Text(clean(again.removesuffix(' --json') if again else why), c['text']), Text('')]
        self.query_one('#w-words').update(Group(*parts))

    def action_record(self):
        if self.found:
            self.whole = not self.whole
            self.redraw()
            self.action_edge(False)

    def action_log(self):
        self.app.push_screen(Log('Log', runs.log(self.data)[1] or str(self.data['output_directory']) + '/console.log'))

    def action_validate(self):
        self.app.validate(self.data)
