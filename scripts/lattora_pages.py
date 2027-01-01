"""The home screen, the choice of an experiment and the list of runs."""
from pathlib import Path
import time

from rich.console import Group
from rich.table import Table
from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical

import cloudsim
from lattora_cases import Scene, waiting
import lattora_commands as commands
from lattora_json import Failure, parsed
from algorithm_table import GIVEN
from lattora_names import ago, called, FIRST, FROZEN, GROUPS, lasted, spoken, TITLES, titled
from lattora_page import contained, Page
import cpu_sharing
import lattora_picture as picture
import lattora_runs as runs
from lattora_run_text import assumed_in, headline, servers, trouble, trouble_text
from lattora_widgets import Choices, Keys, Lattice, Mark, Words


class Home(Page):
    """The last placement, still alive, and the shortest way to the next one."""
    BINDINGS = [Binding('left,right,tab', 'other', show=False, priority=True)]
    scene, found = None, ()         # An app that is ended while it starts never opens this page.

    def compose(self) -> ComposeResult:
        with Horizontal(id='w-hero'):
            yield Mark(id='w-mark')
            yield Words('', classes='state')
        yield Lattice(id='w-lattice')
        yield Words('', id='w-caption')
        with Horizontal(id='w-choices'):
            with Vertical(classes='column'):
                yield Words('Start', classes='heading')
                yield Choices(id='w-start')
            with Vertical(classes='column', id='w-recent-column'):
                yield Words('Recent', classes='heading')
                yield Choices(id='w-recent')
        yield Keys([('enter', 'start', 'enter'), ('n', 'all experiments', 'app.new'), ('r', 'runs', 'app.runs'), ('t', 'theme', 'app.next_theme'), ('?', 'help', 'app.help'), ('q', 'quit', 'app.leave')])

    def opened(self):
        self.scene, self.turn = None, 0
        self.query_one('#w-start').fill([(TITLES[name], '', '', (profile, name)) for profile, name in FIRST] + [('Your own VMs and hosts', '', '', ('own', '')), ('Everything else', '', '', ('all', ''))])
        self.query_one('#w-start').focus()
        self.cycle, self.found = self.set_interval(6, self.next_case, pause=True), []
        self.set_interval(1, self.look)
        self.load()

    def look(self):
        """A run that ends while nobody watches it gets its result in the list."""
        for data in self.found[:20]:
            if runs.works(data) and (now := runs.read(Path(data['output_directory']))) and now['state'] != data['state']:
                if not runs.works(now):
                    self.app.say(f'{titled(now)}: {"finished" if now["state"] == "complete" else self.outcome(now)}', 'high' if now['state'] == 'complete' else 'warm')
                self.load()
                return

    def on_screen_resume(self):
        self.refresh_top()
        if self.scene is not None:
            self.load()

    @work(thread=True, exclusive=True)
    def load(self):
        found = self.app.every_run()
        rows = [(titled(data), '', self.outcome(data), data['output_directory']) for data in found[:8]]
        scene = small = None
        for data in found[:20]:
            if data['state'] == 'complete' and data['profile'] in ('scenario', 'stress'):
                seen = self.scene if self.scene and self.scene.folder == Path(data['output_directory']) else Scene(data)
                if seen.cases and len(next(iter(seen.cases.values())).hosts) >= 8:
                    scene = seen
                    break
                small = small or seen.cases and seen       # A puzzle with four hosts says little as a picture.
        self.hand_over(self.fill, found, rows, scene or small or None)

    @staticmethod
    def outcome(data):
        return ago(data.get('started_at')) if data['state'] == 'complete' else {'failed': 'failed', 'cancelled': 'stopped', 'time_limit': 'out of time', 'lost': 'lost', 'unknown': '?'}.get(data['state'], 'working')

    def fill(self, found, rows, scene):
        self.found = found
        self.query_one('#w-recent').fill(rows or [('Your runs will be listed here.', '', '', None)])
        if scene is None:
            self.empty('18 empty hosts. The first run fills them.')
        elif self.scene is not scene:
            self.scene, best = scene, scene.best()
            self.order = [best] + [key for key in scene.cases if key[:2] == best[:2] and key != best]
            self.turn = 0
            self.show_case()
            if self.app.motion and len(self.order) > 1:
                self.cycle.resume()

    def empty(self, said):
        self.scene, self.said = False, said
        self.show_waiting(said)

    def show_waiting(self, said):
        self.query_one(Lattice).show(waiting(cloudsim.scenario.resolve_config(cloudsim.scenario.preset_config(FIRST[0][1]))))
        self.query_one('#w-caption').update(Text(said, self.app.colours['muted']))

    def redraw(self):
        if self.scene:
            self.show_case()
        elif self.scene is False:
            self.query_one('#w-caption').update(Text(self.said, self.app.colours['muted']))

    def next_case(self):
        """The same VMs as another algorithm of this run placed them. After one round the picture rests."""
        if self.app.screen is not self or not self.scene:
            return
        self.turn += 1
        self.show_case()
        if self.turn >= len(self.order):
            self.cycle.pause()

    def broken(self, error):
        """This run cannot be shown here, so the empty hosts are, as before the first run. Its own page says what is wrong."""
        self.cycle.pause()
        self.show_waiting('Every run is in the list.')

    @contained
    def show_case(self):
        c, key = self.app.colours, self.order[self.turn % len(self.order)]
        case = self.scene.cases[key]
        self.query_one(Lattice).show(case.placement(case.resources()[0]))
        watts = self.scene.power_of(key)
        said = Text.assemble((f'{called(case.algorithm)} ', f'bold {c["text"]}'), (f'{"puts" if case.algorithm == GIVEN else "packs"} {len(case.places):,} VMs onto {case.used:,} of {len(case.hosts):,} hosts', c['text']))
        watts, label = f'   {watts:,.0f} W' if watts else f'   {len(case.worst):,} overloaded' if case.worst else f'   {len(case.full):,} at the limit' if case.full else '', f'   {cpu_sharing.label(self.scene.cpu)}' if self.scene.cpu else ''
        short, room = label and '   ' + label.strip().rpartition(', ')[2], self.size.width - 2 - len(said)
        # What the watts assume stands beside them. If there is no room for both, there are no watts.
        watts, label = next((form for form in ((watts, label), (watts, short), ('', short)) if len(''.join(form)) <= room), ('', '')) if label else (watts, '')
        said.append(watts, c['error' if case.worst else 'warm']).append(label, c['muted'])
        named = f'   {titled(self.scene.data)}, {ago(self.scene.data["started_at"])}'
        if self.size.width > 90 and (not label or len(said) + len(named) <= self.size.width - 2):
            said.append(named, c['muted'])
        self.query_one('#w-caption').update(said)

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


class Pick(Page):
    """A list on the left; what it stands for on the right."""
    def compose(self) -> ComposeResult:
        yield from self.top()
        with Horizontal(id='w-pick'):
            yield Choices(id='w-list')
            with Vertical(id='w-preview'):
                yield Words('', id='w-title')
                yield Words('', id='w-text')
                yield Lattice(id='w-lattice')
                yield Words('', id='w-facts')
        yield Keys([])

    def opened(self):
        self.query_one('#w-list').focus()

    def on_choices_moved(self, event):
        self.preview(event.value)

    def redraw(self):
        if self.query('#w-list') and self.query_one('#w-list').value is not None:
            self.preview(self.query_one('#w-list').value)


class New(Pick):
    """Every experiment, and what will happen before it does."""
    BINDINGS = [Binding('e', 'adjust', show=False)]
    place = 'New run'

    def opened(self):
        rows = []
        for title, profile, names in GROUPS:
            rows += ([('', '', '', None)] if rows else []) + [(title, '', '', None)] + [(TITLES[name], '', '', (profile or name, name if profile else '')) for name in names]
        rows += [('', '', '', None), ('Your own', '', '', None), ('A configuration file', '', '', ('own', ''))]
        self.query_one('#w-list').fill(rows)
        self.query_one(Keys).set(('enter', 'start', 'choose'), ('e', 'settings', 'adjust'), ('esc', 'back', 'back'), ('t', 'theme', 'app.next_theme'), ('?', 'help', 'app.help'))
        self.preview(self.query_one('#w-list').value)

    def action_choose(self): self.query_one('#w-list').action_choose()

    def on_choices_chosen(self, event):
        self.app.action_own() if event.value[0] == 'own' else self.app.start_preset(*event.value)

    def action_adjust(self):
        profile, preset = self.query_one('#w-list').value
        if profile in ('dynamic', 'own'):
            self.app.action_own(profile, preset, adjust=profile == 'own')
        else:
            self.app.adjust(profile, preset)

    def preview(self, value):
        profile, preset = value
        c, lattice = self.app.colours, self.query_one(Lattice)
        title, text, facts, hosts = TITLES.get(preset or profile, 'Your own VMs and hosts'), '', [], None
        if profile == 'own':
            text = 'A JSON file with your hosts, your VMs and the algorithms to compare. "lattora inventory" makes one from your CSV lists. With --placement it also gets the hosts on which your VMs are today, and the result says if there is a better place for them.'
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
        table = Table.grid(padding=(0, 2))
        for name, value in rows:
            table.add_row(Text(name if not self.has_class('slim') else name.split()[0], c['muted']), Text(value, c['text']))
        shell = Text(f'\nlattora run --profile {profile}' + (f' --preset {preset}' if preset else ''), c['dim']) if profile != 'own' and not self.has_class('slim') else ''
        self.query_one('#w-facts').update(Group(table, shell))

    @work(thread=True, exclusive=True)
    def estimate(self, value):
        """How long the same experiment took on this computer. Nothing is guessed."""
        if value[0] == 'own':
            return
        try:
            seconds = commands.estimate(parsed(cloudsim.parse_args, self.app.preset_arguments(*value)))['seconds']
        except (Failure, ValueError, OSError, KeyError, TypeError):
            return
        self.hand_over(lambda: self.query_one('#w-list').value == value and self.write_facts(f'{lasted(seconds)} the last time here' if seconds else 'not measured here yet'))


class Runs(Pick):
    """Every run, with its picture."""
    BINDINGS = [Binding('v', 'validate', show=False)]
    place = 'Runs'
    scene = wanted = None        # The last run that was read, and the folder of the one that the list stands on.

    def opened(self):
        self.data = {}
        self.query_one(Keys).set(('enter', 'open', 'choose'), ('v', 'check again', 'validate'), ('n', 'new run', 'app.new'), ('esc', 'back', 'back'))
        self.load()

    @work(thread=True, exclusive=True, group='list')
    def load(self):
        found = self.app.every_run()
        self.data = {data['output_directory']: data for data in found}
        self.hand_over(self.fill, [(titled(data), '', Home.outcome(data), data['output_directory']) for data in found])

    def fill(self, rows):
        self.query_one('#w-list').fill(rows or [('No runs yet. Press n to start one.', '', '', None)])
        if rows:
            self.preview(self.query_one('#w-list').value)

    def action_choose(self): self.query_one('#w-list').action_choose()
    def on_choices_chosen(self, event): self.app.open_run(event.value)
    def action_validate(self): self.app.validate(self.data.get(self.query_one('#w-list').value))

    def preview(self, folder):
        self.wanted = folder
        self.read(self.data[folder])

    @work(thread=True, exclusive=True, group='preview')
    def read(self, data):
        time.sleep(.06)        # Holding a key down passes many runs; only the one where it stops is read.
        if self.wanted == data['output_directory'] and self.is_open:        # A thread never asks the list itself: that may be gone.
            self.hand_over(self.show_run, Scene(data))

    def show_run(self, scene):
        self.scene = scene
        self.draw()

    def redraw(self):
        """Without reading: a run that cannot be drawn would be read again and again. Only another run on the list is read."""
        if self.scene:
            self.draw()

    def broken(self, error):
        self.query_one(Lattice).display = False
        self.query_one('#w-title').update(Text('This run could not be drawn', f'bold {self.app.colours["error"]}'))
        self.query_one('#w-text').update(Text('Its own page says more: press Enter.', self.app.colours['muted']))
        self.query_one('#w-facts').update('')

    @contained
    def draw(self):
        scene = self.scene
        if self.query_one('#w-list').value != scene.data['output_directory']:
            return
        c, lattice = self.app.colours, self.query_one(Lattice)
        room = self.query_one('#w-text').size.width
        title, facts = headline(scene, None, room <= 40)
        self.query_one('#w-title').update(Text(title, f'bold {c["error"] if scene.problem and scene.problem.code not in ("CANCELLED", "RUN_NOT_COMPLETE") else c["text"]}'))
        cpu, narrow = None if scene.problem else scene.cpu, room <= 40
        said = [Text(text, c['text' if warning else 'muted']) for text, warning in assumed_in(scene, True)] if not narrow or scene.cloud else [Text(cpu_sharing.label(cpu), c['text'])] if cpu else []
        self.query_one('#w-text').update(trouble_text(trouble(scene.problem, scene.data), c, room) if scene.problem and not narrow else
                                         Text('\n').join([*(said if narrow else []), Text(facts, c['muted']), *(said if not narrow else [])]))         # In a narrow window the end is cut.
        lattice.display = bool(scene.cases or scene.day)
        if scene.cases:
            case = scene.cases[scene.best()]
            lattice.show(case.placement(case.resources()[0]), 'still')
        elif scene.day:
            lattice.show_servers(servers(scene, (0, scene.day.names[-1])), still=True) if scene.cloud else lattice.show_day(scene.day.rows[0, scene.day.names[-1]], scene.day.horizon, still=True)
        self.query_one('#w-facts').update(Text(f'{scene.folder.name}\n{lasted(runs.seconds(scene.data))}', c['dim']))
