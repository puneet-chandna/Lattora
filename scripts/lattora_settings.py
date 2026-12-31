"""The settings of one experiment, and what they lead to before it starts."""
from rich.console import Group
from rich.table import Table
from rich.text import Text
from textual import work
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Input

import cloudsim
import cpu_sharing
from lattora_cases import waiting
import lattora_commands as commands
from lattora_jobs import clean
from lattora_json import Failure, failure, parsed
from lattora_names import FROZEN, TITLES, lasted, spoken
from lattora_page import Page
from lattora_run_text import assumed
from lattora_picture import Placement
from lattora_widgets import Keys, Lattice, Option, Words
import stress_runner as stress

FIELDS = {      # name: (label, option, what it does)
    'vms': ('VMs', '--vms', 'How many VMs need a place.'),
    'hosts': ('Hosts', '--hosts', 'How many hosts there are for them.'),
    'population': ('Population', '--population', 'How many placements a search improves at the same time.'),
    'iterations': ('Iterations', '--iterations', 'How often a search improves all of them. More need more time and can find better placements.'),
    'replications': ('Sets of VMs', '--replications', 'So many different sets of VMs are drawn and placed. More make the mean more reliable.'),
    'overcommit': ('CPU overcommit', 'overcommit.cpu', 'How many cores a host may promise for each core that it has: 1 to 16. With 1 it promises only what it has.'),
    'use': ('CPU use of a VM', 'workload.utilization', 'The part of its CPU that every VM uses all the time: 0.01 to 1. With 1 it uses all of it.'),
    'overload': ('CPU overload', 'placement.cpu_overload', 'How many times its CPU your VMs may need from a host: 1 to 4. An overloaded host is only calculated, never simulated.'),
    'seed': ('Seed', '--seed', 'The same seed draws the same VMs and makes the same searches again.'),
    'limit': ('Time limit', '--time-limit', 'The run stops after this time: 30m, 2h or none. A stopped run has no result.'),
    'config': ('Properties file', '--config', 'A file that sets master.seed and log.level. Nothing else of the protocol can be changed. Empty: as it is.'),
    'workers': ('Cases at once', '--workers', 'auto, or 1 to 32. It changes how fast the run is, never what it finds.'),
    'heap': ('Memory for Java', '--heap-mib', 'In MiB. More memory allows more cases at once.'),
    'output': ('Results folder', '--output-dir', 'The run gets its own folder in there.')}
CHANGES = ('overcommit', 'use', 'overload')         # Values of the configuration, given with --set.
BUILDS = (('if it has changed', None), ('always', '--force-build'), ('never, diagnostic only', '--skip-build'))


class Plan(Vertical):
    """What will happen. Its words are chosen for its width."""
    wrapped = None

    def on_resize(self):
        if self.content_size.width != self.wrapped and self.screen.plan:
            self.screen.redraw()


class Settings(Page):
    """`profile` is stress, scenario or a frozen one. `file` is the path of a scenario of the user, and `own` what is in it. The values stay until the app ends."""
    BINDINGS = [Binding('down,tab', 'app.focus_next', show=False, priority=True), Binding('up,shift+tab', 'app.focus_previous', show=False, priority=True), Binding('ctrl+r,enter', 'start', show=False)]

    def __init__(self, profile, preset='', file=None, own=None):
        super().__init__()
        self.profile, self.preset, self.file, self.what = profile, preset, file, file.stem if file else TITLES[preset or profile]
        self.place, self.changes = f'New run / {self.what}', {'overcommit': 1, 'use': 1}
        if own:                 # Only a placement of the user can overload a host.
            inside = lambda key, name: own[key].get(name, 1) if isinstance(own.get(key), dict) else 1
            self.changes = {'overcommit': inside('overcommit', 'cpu'), 'use': inside('workload', 'utilization'), **({'overload': inside('placement', 'cpu_overload')} if own.get('placement') else {})}
        self.options = self.plan = self.problem = None

    def names(self):
        own = ('vms', 'hosts', 'population', 'iterations', 'replications', 'seed', 'limit') if self.profile == 'stress' else (*self.changes, 'limit') if self.profile == 'scenario' else ('config',)
        return *own, 'workers', 'heap', 'output'

    def values(self):
        """What was typed here before, or what the experiment starts with."""
        size = stress.PRESETS.get(self.preset, ('', ''))
        given = {'vms': size[0], 'hosts': size[1], 'population': 30, 'iterations': 40, 'replications': 5, 'seed': 123456, **self.changes, 'limit': '2h', 'workers': 'auto',
                 'heap': self.app.preferences.get('heap_mib', 1024), 'output': self.app.output_parent}
        return {**given, **self.app.typed.get((self.profile, self.preset or self.file), {})}

    def compose(self):
        values = self.values()
        yield from self.top()
        with Horizontal(id='w-form'):
            with VerticalScroll(id='w-fields', can_focus=False):
                for name in self.names():
                    with Horizontal(classes='row'):
                        yield Words(FIELDS[name][0], classes='label', id=f'label-{name}')
                        yield Input(str(values.get(name, '')), id=f'field-{name}', compact=True)
                if not self.app.context.bundled:
                    with Horizontal(classes='row'):
                        yield Words('Build first', classes='label')
                        yield Option([text for text, _ in BUILDS], values.get('build', 0), id='field-build')
            with Plan(id='w-plan'):
                yield Words('', id='w-title')
                yield Words('', id='w-text')
        yield Words('', id='w-caption')
        yield Lattice(id='w-lattice')
        yield Keys([('enter', 'start', 'start'), ('↑↓', 'next field', 'app.focus_next'), ('esc', 'back', 'back')])

    def opened(self):
        self.query_one(f'#field-{self.names()[0]}').focus()
        self.changed()

    def arguments(self):
        found = ['--profile', self.profile]
        for name in self.names():
            value = self.query_one(f'#field-{name}', Input).value.strip()
            if name in CHANGES:
                found += ['--set', f'{FIELDS[name][1]}={value}'] if value not in ('', str(self.changes[name])) else []
            elif value:
                found += [FIELDS[name][1], value]
        if self.preset or self.file:
            found += ['--preset', self.preset] if self.preset else ['--config', str(self.file)]
        build = self.query('#field-build')
        return found + ([option] if build and (option := BUILDS[build.first(Option).at][1]) else [])

    def on_input_changed(self): self.changed()
    def on_option_changed(self): self.changed()
    async def on_input_submitted(self): self.action_start()

    def on_descendant_focus(self, event):
        self.explain()

    def explain(self):
        """What the field does. Without room for the plan also what is wrong, or what the numbers will assume."""
        c, name, lines = self.app.colours, ((self.focused and self.focused.id) or '').removeprefix('field-'), []
        if self.size.width < 70 and self.problem:
            lines = [Text(self.said(), c['error'])]
        else:
            lines = [Text(FIELDS[name][2] if name in FIELDS else '← → change it. A run without a build is no clean evidence.' if name == 'build' else '', c['muted'])]
            if self.size.width < 70:
                more = [*(Text(text, c['error']) for text in self.over()), *(Text(text, c['warm']) for text in self.short()), *(Text(text, c['warm' if warning else 'text']) for text, warning in assumed(self.cpu(), True))]
                lines = [*lines, *more] if self.high(Group(*lines, *more), self.size.width) <= 6 else more
        self.query_one('#w-caption').update(Text('\n').join(lines))

    def high(self, what, width):
        """The lines that this text has in so many columns."""
        return len(self.app.console.render_lines(what, self.app.console.options.update(width=max(1, width), height=None), pad=False))

    def short(self):
        """What this computer does not have for the run, in one short sentence each."""
        needs = self.plan['data']['needs'] if self.plan and not self.problem else {}
        return [f'Too little {what}: {free:,} of {need:,} MiB are free.' for what in ('memory', 'disk') if (free := needs.get(f'{what}_free_mib')) is not None and free < (need := needs[f'{what}_mib'])]

    def over(self):
        """How many hosts the placement of the user overloads, and the worst of them."""
        data = self.plan['data'] if self.plan and not self.problem else {}
        if 'overloaded_hosts' not in data:
            return []
        worst = data['overloaded_hosts'][:1]
        return [f'Your placement overloads {data["overloaded_hosts_total"]:,} of {data["work"]["hosts"]:,} hosts' + (', the worst is ' if data['overloaded_hosts_total'] > 1 else ': ') + f'{worst[0].get("name", "host " + str(worst[0]["id"]))} with {worst[0]["cpu_percent"]:,} %.'
                if worst else f'Your placement has {data["hosts_at_limit_total"]:,} of {data["work"]["hosts"]:,} hosts at {"its" if data["hosts_at_limit_total"] == 1 else "their"} limit, only through the rounding, so it cannot be simulated.']

    def cpu(self):
        return cloudsim.scenario.cpu_of(self.options.scenario_options.resolved) if self.profile == 'scenario' and self.options else None

    def said(self):
        """The problem with the names of the fields."""
        said = self.problem.message
        for name in self.names():
            said = said.replace(f'argument {FIELDS[name][1]}', FIELDS[name][0]).replace(FIELDS[name][1], FIELDS[name][0])
        return clean(said)

    def changed(self):
        if not self.query('#w-caption'):
            return          # The fields report their first values before the page is complete.
        self.app.typed[self.profile, self.preset or self.file] = {name: self.query_one(f'#field-{name}', Input).value for name in self.names()} | {
            'build': build.first(Option).at for build in [self.query('#field-build')] if build}
        self.look(self.arguments())

    @work(thread=True, exclusive=True, group='plan')
    def look(self, arguments):
        """What these settings lead to. The same functions decide it as for `lattora run --dry-run`."""
        problem = plan = took = options = None
        try:
            options = parsed(cloudsim.parse_args, arguments)
            plan = commands.planned(options)[0]
            took = commands.estimate(options)['seconds']
        except (Failure, ValueError, OSError) as error:
            problem = failure(error)
        self.hand_over(self.show, arguments, options, plan, took, problem)

    def show(self, arguments, options, plan, took, problem):
        if arguments == self.arguments():
            self.options, self.plan, self.took, self.problem = options, plan, took, problem
            self.redraw()

    def wrong(self):
        """The field that the problem is about."""
        said = self.problem.message
        if 'config' in self.names() and self.query_one('#field-config', Input).value and not said.startswith('argument --'):
            return 'config'
        return next((name for name in self.names() if FIELDS[name][1] in said), 'use' if self.profile == 'scenario' and 'at utilization' in said else self.names()[0])

    def redraw(self):
        c, wrong, wide = self.app.colours, self.wrong() if self.problem else None, self.size.width >= 70
        self.query_one('#w-plan').display = wide
        self.explain()
        for name in self.names():
            self.query_one(f'#label-{name}').update(Text(FIELDS[name][0], c['error' if name == wrong else 'muted']))
        if self.problem:
            self.query_one('#w-title').update(Text('One value does not work yet', f'bold {c["text"]}'))
            self.query_one('#w-text').update(Text(self.said(), c['muted']))
            return
        if not self.plan:
            return
        data, options, lattice = self.plan['data'], self.options, self.query_one(Lattice)
        if self.profile == 'stress' and (not lattice.placement or len(lattice.placement.capacity) != options.hosts):
            lattice.show(Placement([1] * options.hosts, [], None), 'still')
        elif self.profile == 'scenario' and not lattice.placement:
            lattice.show(waiting(options.scenario_options.resolved), 'still')
        works, needs = data['work'], data['needs']
        rows = [('Cases', f'{works["cases"]:,}'), ('Placements', f'{works["evaluations"]:,} are tried')]
        if self.profile == 'stress':
            trials = ' and '.join(f'{trial.vms:,}' for trial in stress.calibrations(options.stress_options))
            rows += [('First', f'small trials with {trials} VMs')]
        elif self.profile != 'scenario':
            n, t, r, scenarios = cloudsim.FROZEN_SETTINGS[self.profile]
            rows += [('Fixed', f'population {n}, iterations {t}, {spoken(r, "set")} of VMs'), ('Workloads', scenarios.replace(',', ', ')), ('Seed', options.frozen[1]['master.seed'])]
        found = cloudsim.shared.execution_settings(options.workers, options.heap_mib)['workers']
        rows += [('At once', spoken(found, 'case')), ('Needs', f'{needs["memory_mib"]:,} MiB of memory, {needs["disk_mib"]:,} MiB of disk'),
                 ('Time', f'{lasted(self.took)} the last time here' if self.took else 'not measured here yet')]
        self.query_one('#w-title').update(Text('What will happen', f'bold {c["text"]}'))
        cpu, few = self.cpu(), self.size.height < 40
        size = f'{works["vms"]:,} VMs on {works["hosts"]:,} hosts' if works['vms'] else ''
        others = [clean(text) for text in self.plan['warnings'] if text not in cpu_sharing.warnings(cpu) and not text.startswith('Your placement (Given)')]

        def text(hint, brief, air, all_rows):
            """What the numbers assume and what is missing here is in all of them, in fewer words where there is little room."""
            table, space = Table.grid(padding=(0, 2)), '\n' if air else ''
            table.add_column(no_wrap=True)
            for name, value in rows if all_rows else rows[:2]:
                table.add_row(Text(name, c['muted']), Text(str(value), c['text']))
            missing = [*self.short(), *(text for text in others if 'MEMORY_LOW' not in text and 'DISK_LOW' not in text)] if brief else others
            first = FROZEN[self.profile] if self.profile in FROZEN else f'{size}.' if not all_rows else f'{size}, then a second program checks every result.'
            return Group(Text(first + space, c['muted']), table, *(Text(space + said, c['error']) for said in self.over()), *(Text(('' if warning else space) + said, c['warm' if warning else 'text']) for said, warning in assumed(cpu, few or brief)),
                         *([Text(f'\nTo change more, save it as a file: lattora config new scenario --preset {self.preset} --output my-datacenter.json', c['dim'])] if hint else []), *(Text(space + said, c['warm']) for said in missing))

        plan, words = self.query_one('#w-plan'), self.query_one('#w-text')
        plan.wrapped = width = plan.content_size.width
        low, caption = self.has_class('low'), min(6, self.high(self.query_one('#w-caption').content, self.size.width))
        room = min(22, self.size.height - caption - (4 if low else 8)) - 1           # Without the lines above and below, and the title.
        ways = (bool(self.preset) and self.profile == 'scenario' and not low, False, True, True), (False, False, True, True), (False, True, True, True), (False, True, False, True), (False, True, False, False)
        words.update(next((found for way in ways if self.high(found := text(*way), width) <= room), text(*ways[-1])))

    def action_start(self):
        arguments = self.arguments()
        try:
            options = parsed(cloudsim.parse_args, arguments)
        except (Failure, ValueError, OSError) as error:
            self.problem = failure(error)
            self.redraw()
            self.query_one(f'#field-{self.wrong()}').focus()
            return
        self.app.remember(heap_mib=options.heap_mib)
        size = self.profile == 'stress' and stress.PRESETS.get(self.preset) != (options.vms, options.hosts)
        self.app.start_arguments(arguments, f'{options.vms:,} VMs on {options.hosts:,} hosts' if size else self.what)
