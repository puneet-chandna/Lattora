"""Everything that is known about one run: its numbers, what was checked, what may be said, its files and how to repeat it."""
import json
from pathlib import Path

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
import placement_file
import recorded_cloud

MOST_HOSTS = 200        # So many overloaded hosts are listed. The rest is in a file.


def facts(rows, c):
    table = Table.grid(padding=(0, 2))
    table.add_column(no_wrap=True)
    table.add_column(overflow='fold')
    for name, value in rows:
        table.add_row(Text(name, c['muted']), Text(clean(value), c['text']))
    return table


def numbers(algorithms, c, planners, crowded=''):
    """The means of every algorithm. A run without a value has none: a dash, never a zero. `crowded`: what is said about Given if it has none."""
    shown = lambda value, digits: '–' if value is None else f'{value:,.{digits}f}'
    many = len({row['scenario'] for row in algorithms}) > 1
    timed = any(row['runtime_ms'] is not None for row in algorithms)
    table = Table(box=None, padding=(0, 2, 0, 0), pad_edge=False, show_edge=False, header_style=c['muted'])
    for name in ('Planner' if planners else 'Algorithm', *(['Workload'] if many else []), 'Cases', 'Energy', 'Late', *(['Time'] if timed else [])):
        table.add_column(name, justify='left' if name in ('Planner', 'Algorithm', 'Workload') else 'right', no_wrap=True)
    for row in algorithms:
        late = row.get('sla_text') or shown(None if row['sla'] is None else 100 * row['sla'], 3)
        table.add_row(Text(clean(called(row['algorithm'])), c['text']), *([Text(clean(row['scenario']), c['muted'])] if many else []), Text(f'{row["cases"]:,}', c['text']),
                      Text((crowded if row['algorithm'] == GIVEN and not row['cases'] and crowded else 'no placement') if row['energy_j'] is None else shown(row['energy_j'] / 1000, 2) + ' kJ', c['warm'] if row['energy_j'] is not None else c['muted']),
                      Text(late + (' %' if late != '–' else ''), c['text']), *([Text('–' if row['algorithm'] == GIVEN else shown(row['runtime_ms'], 1) + ' ms', c['text'])] if timed else []))
    return table


def methods(rows, c):
    """What each method of a tuning run reached in the test."""
    table = Table(box=None, padding=(0, 2, 0, 0), pad_edge=False, show_edge=False, header_style=c['muted'])
    for name in ('Method', 'Population', 'Iterations', 'Not placed', 'Mean score'):
        table.add_column(name, justify='left' if name == 'Method' else 'right', no_wrap=True)
    for row in rows:
        table.add_row(Text(row['algorithm'], c['text']), *(Text('–' if value is None else str(value), c['text']) for value in (row['population'], row['iterations'], row['without_placement'])),
                      Text('–' if row['mean_score'] is None else f'{row["mean_score"]:.4f}', c['warm']))
    return table


def hosts_table(crowd, c):
    """What the VMs of each host need of its CPU, and what they get."""
    table = Table(box=None, padding=(0, 2, 0, 0), pad_edge=False, show_edge=False, header_style=c['muted'])
    for name in ('Host', 'VMs need', 'They get of that'):
        table.add_column(name, justify='left' if name == 'Host' else 'right', no_wrap=True)
    hosts = [*crowd.hosts, *crowd.at_limit]
    for host in hosts[:MOST_HOSTS]:
        over = host['cpu_percent'] > 100
        table.add_row(Text(clean(host.get('name') or f'Host {host["id"] + 1} (id {host["id"]})'), c['text']), Text(f'{host["cpu_percent"]:,} %' if over else f'{crowd.real[host["id"]]} %', c['error' if over else 'text']), Text(f'{host["vms_get_percent"]} %' if over else 'at its limit', c['text']))
    return Group(table, *([Text(f'and {len(hosts) - MOST_HOSTS:,} more, in analysis/overloaded_hosts.csv', c['muted'])] if len(hosts) > MOST_HOSTS else []))


class Details(Reading):
    BINDINGS = [Binding('m', 'record', show=False), Binding('l', 'log', show=False), Binding('v', 'validate', show=False)]

    def __init__(self, data):
        super().__init__(f'{titled(data)} / Details')
        self.data, self.found, self.whole, self.lost = data, None, False, None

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
        c, self.found, self.lost = self.app.colours, None, error
        self.query_one(Keys).set(('l', 'log', 'log'), ('esc', 'back', 'back'))
        self.query_one('#w-words').update(Group(Text('The files of this run have changed', f'bold {c["error"]}'), Text(clean(runs.damaged(self.data, error).message) + ' Do not use its numbers.', c['text']),
                                                Text('\nFiles', f'bold {c["text"]}'), Text(clean(self.data['output_directory']), c['text'])))

    def show(self, found):
        self.found, self.lost = found, None
        self.redraw()

    @contained
    def redraw(self):
        if not self.found:
            if self.lost:
                self.changed(self.lost)
            return
        c, data, (summary, (again, why), files) = self.app.colours, self.data, self.found
        self.query_one(Keys).set(('↑↓', 'scroll', 'move(1)'), ('m', 'less' if self.whole else 'everything recorded', 'record'), ('l', 'log', 'log'),
                                 *[('v', 'check again', 'validate')] if data['state'] == 'complete' else (), ('esc', 'back', 'back'))
        if self.whole:
            exact = [f'{name}: {value}' for name, value in summary['overview']] + [f'{check["label"]} [{check["status"]}]: {check.get("detail", "")}' for check in summary['checks']] + [str(note) for note in summary['notes']]
            record = json.dumps({key: value for key, value in data.items() if key not in ('damaged', 'abandoned', 'made_in')}, indent=2, ensure_ascii=False)
            self.query_one('#w-words').update(Group(*([Text('In exact terms', f'bold {c["text"]}'), Text(clean('\n'.join(exact)) + '\n', c['text'])] if exact else []),
                                                    Text('The record of the run', f'bold {c["text"]}'), Text(clean(record), c['text'])))
            return
        heading = lambda text: Text('\n' + text, f'bold {c["text"]}')
        problem, parts = runs.moved(data) if data['state'] == 'complete' and not data['damaged'] else runs.problem(data), []
        if problem:
            failed = trouble(problem, data)
            parts += [Text(failed.title, f'bold {c["text" if failed.calm else "error"]}'), Text(clean(problem.message), c['text']), Text(clean(problem.fix), c['muted'])]
        elif summary['error']:
            parts += [Text('The files of this run were changed or are missing, so no number is shown', f'bold {c["error"]}'), Text(clean(summary['error']), c['text'])]
        told = [words.fact(*entry) for entry in summary['overview']]
        parts.append(facts([('Name', real(data)), ('Run', files['log'].rpartition('/')[0].rpartition('/')[2]), ('Started', str(data.get('started_at', '')).replace('T', ' ')[:19] + ' UTC'),
                            *([] if any(name == 'Took' for name, _ in told) else [('Took', lasted(runs.seconds(data)) or 'unknown')]), *told], c))
        crowd = placement_file.recorded_overload(Path(data['run_directory'])) if 'overloaded_hosts' in summary.get('your_placement', {}) and not summary['error'] else None
        unplaced = any('found no feasible placement' in str(note) for note in summary['notes'])
        if 'tuning' in summary:
            parts += [heading('Every method in the test'), methods(summary['tuning']['result']['methods'], c), Text('The score is what the searches make small. These workloads were not used for the choice.', c['muted'])]
        elif summary['algorithms'] and not summary['error']:
            parts += [heading('Averages of all cases'), numbers(summary['algorithms'], c, data['profile'] == 'dynamic', placement_file.called(summary['your_placement']) if crowd else ''), Text('Energy is simulated. ' + ('"Late" are the VMs that needed more than 1.1 times their time since they came. It is a range, because some VMs still ran at the end.' if data['profile'] == 'dynamic'
                                                         else '"Late" are the VMs that failed, or needed more than 1.1 times as long as alone.'), c['muted'])]
            if unplaced:
                parts.append(Text('Not every algorithm placed every set of VMs. These averages are over different VMs, so do not compare them.', c['text']))
        if crowd:
            parts += [heading('Overloaded hosts of your placement, the worst first' if crowd.hosts else 'Hosts of your placement at their limit, only through the rounding'), hosts_table(crowd, c)]
        if recorded_cloud.known([data]) and not summary['error']:
            parts += [heading('Where the data comes from'), *(Text(clean(text), c['text']) for text in recorded_cloud.sources())]
        if summary['checks'] and not summary['error']:
            parts.append(heading('What was checked'))
            for title, text, passed in map(words.check, summary['checks']):
                parts += [Text.assemble(('✓ ' if passed else '  ', c['high']), (clean(title), c['text'])), Padding(Text(clean(text), c['muted']), (0, 0, 0, 2))]
        if summary['notes'] and not summary['error']:
            parts += [heading('What it means'), *(Text(clean(words.note(note, unplaced)), c['text']) for note in summary['notes']),
                      *(Text(text, c['text']) for text in cpu_sharing.warnings(scenario.cpu_of(data['resolved_config']) if data['profile'] in ('scenario', 'tuning') and data.get('resolved_config') else None))]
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
