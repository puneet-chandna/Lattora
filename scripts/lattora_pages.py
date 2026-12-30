"""The home screen, the choice of an experiment, the list of runs and longer texts."""
from pathlib import Path
import time

from rich.table import Table
from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Static

import cloudsim
from lattora_cases import Scene, waiting
import lattora_commands as commands
from lattora_names import ago, FIRST, FROZEN, GROUPS, lasted, spoken, TITLES, titled
import lattora_picture as picture
import lattora_runs as runs
from lattora_run_text import headline, short_text, shortage
from lattora_widgets import Choices, Keys, Lattice, Mark


class Page(Screen):
    """What all screens have in common: a line with the place, and a line with the keys."""
    BINDINGS = [Binding('escape,backspace', 'back', show=False), Binding('n', 'app.new', show=False), Binding('t', 'app.next_theme', show=False),
                Binding('question_mark', 'app.help', show=False), Binding('q', 'app.quit_requested', show=False), Binding('r', 'app.runs', show=False)]
    place = ''

    def top(self):
        with Horizontal(classes='top'):
            yield Static('', classes='where')
            yield Static('', classes='state')

    def on_mount(self):
        self.refresh_top()

    def refresh_top(self):
        c = self.app.colours
        if where := self.query('.where'):
            where.first(Static).update(Text.assemble(('▙ ', c['high']), ('Lattora', f'bold {c["text"]}'), (f'   {self.place}' if self.place else '', c['muted'])))
        if state := self.query('.state'):
            text, tone = self.app.state_line()
            state.first(Static).update(Text(text, c[tone]))

    def on_click(self, event):
        if event.widget and 'where' in event.widget.classes:
            self.app.go_home()

    def action_back(self):
        self.app.go_back()

    def on_resize(self, event):
        self.set_class(event.size.width < 100, 'slim')
        self.set_class(event.size.height < 28, 'low')


class Home(Page):
    """The last placement, still alive, and the shortest way to the next one."""
    BINDINGS = [Binding('left,right,tab', 'other', show=False, priority=True)]

    def compose(self) -> ComposeResult:
        with Horizontal(id='w-hero'):
            yield Mark(id='w-mark')
            yield Static('', classes='state')
        yield Lattice(id='w-lattice')
        yield Static('', id='w-caption')
        with Horizontal(id='w-choices'):
            with Vertical(classes='column'):
                yield Static('Start', classes='heading')
                yield Choices(id='w-start')
            with Vertical(classes='column', id='w-recent-column'):
                yield Static('Recent', classes='heading')
                yield Choices(id='w-recent')
        yield Keys([('enter', 'start', 'enter'), ('n', 'all experiments', 'app.new'), ('r', 'runs', 'app.runs'), ('t', 'theme', 'app.next_theme'), ('?', 'help', 'app.help'), ('q', 'quit', 'app.quit_requested')])

    def on_mount(self):
        self.scene, self.turn = None, 0
        self.query_one('#w-start').fill([(TITLES[name], '', '', (profile, name)) for profile, name in FIRST] + [('Your own VMs and hosts', '', '', ('own', '')), ('Everything else', '', '', ('all', ''))])
        self.query_one('#w-start').focus()
        self.cycle = self.set_interval(6, self.next_case, pause=True)
        self.load()

    def on_screen_resume(self):
        self.refresh_top()
        if self.scene is not None:
            self.load()

    @work(thread=True, exclusive=True)
    def load(self):
        found = runs.every(self.app.output_parent)
        rows = [(titled(data), '', self.outcome(data), data['output_directory']) for data in found[:8] for row in [runs.row(data)]]
        scene = small = None
        for data in found[:20]:
            if data['state'] == 'complete' and data['profile'] in ('scenario', 'stress'):
                seen = self.scene if self.scene and self.scene.folder == Path(data['output_directory']) else Scene(data)
                if seen.cases and len(next(iter(seen.cases.values())).hosts) >= 8:
                    scene = seen
                    break
                small = small or seen.cases and seen       # A puzzle with four hosts says little as a picture.
        self.app.call_from_thread(self.fill, rows, scene or small or None)

    @staticmethod
    def outcome(data):
        return ago(data.get('started_at')) if data['state'] == 'complete' else {'failed': 'failed', 'cancelled': 'stopped', 'time_limit': 'out of time', 'lost': 'lost', 'unknown': '?'}.get(data['state'], 'working')

    def fill(self, rows, scene):
        if not self.is_mounted:
            return
        self.query_one('#w-recent').fill(rows or [('Your runs will be listed here.', '', '', None)])
        if scene is None:
            config = cloudsim.scenario.resolve_config(cloudsim.scenario.preset_config(FIRST[0][1]))
            self.scene = False
            self.query_one(Lattice).show(waiting(config))
            self.query_one('#w-caption').update(Text('18 empty hosts. The first run fills them.', self.app.colours['muted']))
        elif self.scene is not scene:
            self.scene, best = scene, scene.best()
            self.order = [best] + [key for key in scene.cases if key[:2] == best[:2] and key != best]
            self.turn = 0
            self.show_case()
            if self.app.motion and len(self.order) > 1:
                self.cycle.resume()

    def next_case(self):
        """The same VMs as another algorithm of this run placed them. After one round the picture rests."""
        if self.app.screen is not self or not self.scene:
            return
        self.turn += 1
        self.show_case()
        if self.turn >= len(self.order):
            self.cycle.pause()

    def show_case(self):
        c, key = self.app.colours, self.order[self.turn % len(self.order)]
        case = self.scene.cases[key]
        self.query_one(Lattice).show(case.placement(case.resources()[0]))
        watts = self.scene.power_of(key)
        self.query_one('#w-caption').update(Text.assemble((f'{case.algorithm} ', f'bold {c["text"]}'), (f'packs {len(case.places):,} VMs onto {case.used:,} of {len(case.hosts):,} hosts', c['text']),
            (f'   {watts:,.0f} W' if watts else '', c['warm']), (f'   {titled(self.scene.data)}, {ago(self.scene.data["started_at"])}' if self.size.width > 90 else '', c['muted'])))

    def action_other(self):
        start, recent = self.query_one('#w-start'), self.query_one('#w-recent')
        (recent if start.has_focus and recent.value is not None and self.query_one('#w-recent-column').display else start).focus()

    async def action_enter(self):
        self.focused.action_choose() if isinstance(self.focused, Choices) else None

    def on_choices_chosen(self, event):
        if event.choices.id == 'w-recent':
            self.app.open_run(event.value)
        elif event.value[0] == 'all':
            self.app.action_new()
        elif event.value[0] == 'own':
            self.app.action_own()
        else:
            self.app.start_preset(*event.value)

    def on_choices_moved(self, event):
        self.query_one(Keys).set(('enter', 'open' if event.choices.id == 'w-recent' or event.value[0] == 'all' else 'start', 'enter'), *self.query_one(Keys).keys[1:])

    def action_back(self): pass


class Reading(Page):
    """A longer text: the keys, or a log."""
    BINDINGS = [Binding('up', 'move(-1)', show=False), Binding('down', 'move(1)', show=False), Binding('pageup', 'move(-15)', show=False), Binding('pagedown', 'move(15)', show=False)]

    def __init__(self, title, text, end=False):
        super().__init__()
        self.place, self.text, self.end = title, text, end

    def compose(self):
        yield from self.top()
        with VerticalScroll(id='w-paper', can_focus=False):
            yield Static(self.text, markup=False)
        yield Keys([('↑↓', 'scroll', 'move(1)'), ('esc', 'back', 'back')])

    def on_mount(self):
        if self.end:
            self.call_after_refresh(self.query_one('#w-paper').scroll_end, animate=False)

    def action_move(self, by):
        self.query_one('#w-paper').scroll_relative(y=by, animate=False)


class Pick(Page):
    """A list on the left; what it stands for on the right."""
    def compose(self) -> ComposeResult:
        yield from self.top()
        with Horizontal(id='w-pick'):
            yield Choices(id='w-list')
            with Vertical(id='w-preview'):
                yield Static('', id='w-title')
                yield Static('', id='w-text')
                yield Lattice(id='w-lattice')
                yield Static('', id='w-facts')
        yield Keys([])

    def on_mount(self):
        self.query_one('#w-list').focus()

    def on_choices_moved(self, event):
        self.preview(event.value)


class New(Pick):
    """Every experiment, and what will happen before it does."""
    BINDINGS = [Binding('e', 'adjust', show=False)]
    place = 'New run'

    def on_mount(self):
        rows = []
        for title, profile, names in GROUPS:
            rows += ([('', '', '', None)] if rows else []) + [(title, '', '', None)] + [(TITLES[name], '', '', (profile or name, name if profile else '')) for name in names]
        rows += [('', '', '', None), ('Your own', '', '', None), ('A configuration file', '', '', ('own', ''))]
        self.query_one('#w-list').fill(rows)
        self.query_one(Keys).set(('enter', 'start', 'choose'), ('e', 'change settings', 'adjust'), ('esc', 'back', 'back'), ('t', 'theme', 'app.next_theme'), ('?', 'help', 'app.help'))
        self.preview(self.query_one('#w-list').value)

    def action_choose(self): self.query_one('#w-list').action_choose()

    def on_choices_chosen(self, event):
        self.app.action_own() if event.value[0] == 'own' else self.app.start_preset(*event.value)

    def action_adjust(self):
        profile, preset = self.query_one('#w-list').value
        if profile in ('scenario', 'dynamic', 'own'):
            self.app.action_own(profile, preset)
        else:
            self.app.adjust(profile, preset)

    def preview(self, value):
        profile, preset = value
        c, lattice = self.app.colours, self.query_one(Lattice)
        title, text, facts, hosts = TITLES.get(preset or profile, 'Your own VMs and hosts'), '', [], None
        if profile == 'own':
            text = 'A JSON file with your hosts, your VMs and the algorithms to compare. "lattora inventory" makes one from your CSV lists, and "lattora config new" from a few options.'
        elif not preset:
            n, t, r, scenarios = cloudsim.FROZEN_SETTINGS[profile]
            text = FROZEN[profile]
            facts = [('Workloads', scenarios.replace(',', ', ')), ('Algorithms', 'HO, GA, FirstFit, BestFit'), ('Cases', f'{cloudsim.shared.profile_total(profile):,}')]
        else:
            row, text = commands.preset_row(profile, preset), commands.PURPOSES[preset] + ('' if commands.PURPOSES[preset].endswith('?') else '.')
            facts = [('VMs and hosts', f'{row["vms"]:,} VMs onto {spoken(row["hosts"], "host")}')]
            if profile == 'stress':
                hosts = picture.Placement([1] * row['hosts'], [], None)
                facts += [('Algorithms', 'HO, GA, FirstFit, BestFit'), ('Cases', f'{row["cases"]:,}, small sizes first')]
            else:
                config = cloudsim.CONFIGURED[profile].preset_config(preset)
                resolved = cloudsim.scenario.resolve_config(config) if profile == 'scenario' else cloudsim.dynamic.model.resolve(config)
                hosts = waiting(resolved)
                names = resolved['algorithms' if profile == 'scenario' else 'replanners']
                facts += [('Algorithms' if profile == 'scenario' else 'Planners', ', '.join(names)),
                          ('Cases', f'{row["cases"]:,}' + (f', {resolved["replications"]:,} different sets of VMs' if resolved['replications'] > 1 else ''))]
        self.facts = facts
        self.query_one('#w-title').update(Text(title, f'bold {c["text"]}'))
        self.query_one('#w-text').update(Text(text, c['muted']))
        lattice.display = hosts is not None
        if hosts:
            lattice.show(hosts)
        self.write_facts('')
        self.estimate(value)

    def write_facts(self, before):
        c = self.app.colours
        rows = self.facts + ([('Time', before)] if before else [])
        profile, preset = self.query_one('#w-list').value
        rows += [('In a shell', 'lattora run --profile ' + profile if not preset else f'lattora run --profile stress --preset {preset}' if profile == 'stress' else f'lattora run --preset {preset}')] if profile != 'own' and not self.has_class('slim') else []
        table = Table.grid(padding=(0, 2))
        for name, value in rows:
            table.add_row(Text(name if not self.has_class('slim') else name.split()[0], c['muted']), Text(value, c['text']))
        self.query_one('#w-facts').update(table)

    @work(thread=True, exclusive=True)
    def estimate(self, value):
        """How long the same experiment took on this computer. Nothing is guessed."""
        if value[0] == 'own':
            return
        try:
            seconds = commands.estimate(self.app.parsed(self.app.preset_arguments(*value)))['seconds']
        except (ValueError, OSError, KeyError, TypeError):
            return
        self.app.call_from_thread(lambda: self.is_mounted and self.query_one('#w-list').value == value and self.write_facts(f'{lasted(seconds)} the last time here' if seconds else 'not measured here yet'))


class Runs(Pick):
    """Every run, with its picture."""
    BINDINGS = [Binding('v', 'validate', show=False)]
    place = 'Runs'

    def on_mount(self):
        self.data = {}
        self.query_one(Keys).set(('enter', 'open', 'choose'), ('v', 'check again', 'validate'), ('n', 'new run', 'app.new'), ('esc', 'back', 'back'))
        self.load()

    @work(thread=True, exclusive=True, group='list')
    def load(self):
        found = runs.every(self.app.output_parent)
        self.data = {data['output_directory']: data for data in found}
        self.app.call_from_thread(self.fill, [(titled(data), '', Home.outcome(data), data['output_directory']) for data in found])

    def fill(self, rows):
        if self.is_mounted:
            self.query_one('#w-list').fill(rows or [('No runs yet. Press n to start one.', '', '', None)])
            if rows:
                self.preview(self.query_one('#w-list').value)

    def action_choose(self): self.query_one('#w-list').action_choose()
    def on_choices_chosen(self, event): self.app.open_run(event.value)
    def action_validate(self): self.app.validate(self.data.get(self.query_one('#w-list').value))

    def preview(self, folder):
        self.read(self.data[folder])

    @work(thread=True, exclusive=True, group='preview')
    def read(self, data):
        time.sleep(.06)        # Holding a key down passes many runs; only the one where it stops is read.
        scene = Scene(data) if self.query_one('#w-list').value == data['output_directory'] else None
        if scene:
            self.app.call_from_thread(self.draw, scene)

    def draw(self, scene):
        if not self.is_mounted or self.query_one('#w-list').value != scene.data['output_directory']:
            return
        c, lattice = self.app.colours, self.query_one(Lattice)
        title, facts = headline(scene)
        self.query_one('#w-title').update(Text(title, f'bold {c["error"] if scene.problem else c["text"]}'))
        short = scene.problem and shortage(scene.problem.message)
        room = self.query_one('#w-text').size.width - 28
        self.query_one('#w-text').update(short_text(short, c, room) if short and room > 10 else Text(facts, c['muted']))
        lattice.display = bool(scene.cases or scene.day)
        if scene.cases:
            case = scene.cases[scene.best()]
            lattice.show(case.placement(case.resources()[0]), 'still')
        elif scene.day:
            lattice.show_day(scene.day.rows[0, scene.day.names[-1]], scene.day.horizon, still=True)
        self.query_one('#w-facts').update(Text(f'{scene.folder.name}\n{lasted(runs.seconds(scene.data))}', c['dim']))
