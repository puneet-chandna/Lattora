"""This computer: is it ready, where everything is, and the jobs around the runs."""
import argparse
from pathlib import Path

from rich.table import Table
from rich.text import Text
from textual.containers import Horizontal, Vertical
from textual.widgets import Static

from lattora_jobs import clean
from lattora_names import at_home
from lattora_page import Page
from lattora_palette import NAMES
import lattora_runs as runs
from lattora_run_text import trouble, trouble_text
from lattora_widgets import Ask, Choices, Keys
import research_runner as shared

MIB = 1 << 20


class Computer(Page):
    place = 'This computer'

    def compose(self):
        yield from self.top()
        yield Static('', id='w-title')
        yield Static('', id='w-text')
        with Horizontal(id='w-computer'):
            with Vertical(classes='column'):
                yield Choices(id='w-list')
            with Vertical(classes='column', id='w-facts-column'):
                yield Static('', id='w-facts')
        yield Keys([('enter', 'do it', 'choose'), ('↑↓', 'choose', 'next'), ('t', 'theme', 'app.next_theme'), ('esc', 'back', 'back')])

    def opened(self):
        self.query_one('#w-list').focus()
        self.redraw()

    def redraw(self):
        app, c, result = self.app, self.app.colours, self.app.checked
        heap = app.preferences.get('heap_mib', 1024)
        source = [('Build Lattora', '', '', 'build'), ('Build it and run all its tests', '', '', 'test'),
                  ('Install Java 21 for this project', '', '198 MiB', 'setup'), ('Use another Java 21', '', '', 'java')]
        self.query_one('#w-list').fill([('Check this computer again', '', '', 'check'), ('Memory for Java', '', f'{heap:,} MiB', 'heap'), ('Colours', '', NAMES.get(app.theme, ''), 'theme'),
                                        ('Check the files of a run again', '', '', 'validate'), *(source if not app.context.bundled else [])])
        problem = None if result is None or app.ready else runs.problem({'exit_code': 1, 'error': '', **result, 'state': 'failed'})
        title, text = ('Checking this computer', Text('Java and the free memory')) if result is None else ('This computer is ready', Text('Java works, and enough memory is free for a run.'))
        if problem:
            found = trouble(problem)
            title, text = found.title, trouble_text(found, c, min(92, self.size.width - 6)) + Text.assemble(('\n\nWhat helps\n', c['muted']), (found.help.replace('Then press a to try again.', 'Then check again.').replace(', then press a to try again', ', then check again'), c['text']))
        elif app.job and app.job != 'check':
            text = Text('A job works now. It goes on while you are here.')
        text.stylize(c['muted'], 0, 0 if problem else len(text))
        memory, needed = (result or {}).get('usable_memory_bytes'), max(3072, heap + 1024) * MIB
        if memory and not problem:
            room, most = max(8, min(92, self.size.width - 6) - 32), max(memory, needed)
            for name, amount, tone in (('Free memory', memory, 'high'), ('A run needs', needed, 'line')):
                text.append_text(Text.assemble((f'\n{name:<16}' if name[0] == 'A' else f'\n\n{name:<16}', c['muted']), (f'{"▆" * max(1, round(room * amount / most)):<{room}}', c[tone]), (f'  {amount // MIB:,} MiB', c['text'])))
        self.query_one('#w-title').update(Text(title, f'bold {c["error" if problem else "text"]}'))
        self.query_one('#w-text').update(text)
        table = Table.grid(padding=(0, 2))
        table.add_column(no_wrap=True)
        table.add_column(overflow='fold')
        for name, value in (('Lattora', app.context.version + ('' if app.context.bundled else ', from its source')), ('Java', (result or {}).get('java')), ('Results', app.output_parent), ('Settings', app.context.config if app.context.bundled else None), ('Update', 'lattora update, in a shell' if app.context.bundled else None)):
            if value:
                table.add_row(Text(name, c['muted']), Text(clean(at_home(value)), c['text']))
        self.query_one('#w-facts').update(table)

    def action_choose(self): self.query_one('#w-list').action_choose()
    def action_next(self): self.query_one('#w-list').action_go(1)

    def on_choices_chosen(self, event):
        app = self.app
        if event.value == 'theme':
            app.action_next_theme()
        elif event.value == 'check':
            app.check()
            self.redraw()
        elif event.value == 'heap':
            app.push_screen(Ask('Memory for Java', 'How many MiB Java may use for a run: 512 or more. More memory allows more cases at the same time, but it must be free.', 'Save',
                                field=str(app.preferences.get('heap_mib', 1024))), self.heap)
        elif event.value == 'validate':
            app.push_screen(Ask('Check the files of a run again', 'The second program reads the files and computes every number again. Give the folder of the run. In the list of all runs, v does the same.', 'Check',
                                field='/path/to/the/run'), lambda path: path and app.start('validate', Path(path).expanduser()))
        elif event.value == 'java':
            app.push_screen(Ask('Use another Java 21', 'Give the folder of a complete JDK 21, the one with bin/java and bin/javac. It is used for this project only, and only if it works.', 'Use it',
                                field='/usr/lib/jvm/java-21'), lambda path: path and app.check(Path(path).expanduser().resolve()))
        elif event.value == 'setup':
            app.push_screen(Ask('Install Java 21 for this project?', 'It downloads 198 MiB, compares its checksum, and writes only into .cloudsim of this project.', 'Install'),
                            lambda yes: yes and app.start('setup'))
        else:
            app.start(event.value)

    def heap(self, value):
        if value is None:
            return
        try:
            self.app.remember(heap_mib=shared.heap_value(value))
        except argparse.ArgumentTypeError as error:
            self.app.notify(clean(error), severity='error')
        self.redraw()
