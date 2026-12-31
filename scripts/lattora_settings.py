"""The settings of one experiment, and what they lead to before it starts."""
from rich.console import Group
from rich.table import Table
from rich.text import Text
from textual import work
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Input, Static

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
from lattora_widgets import Keys, Lattice, Option
import stress_runner as stress

FIELDS = {      # name: (label, option, what it does)
    'vms': ('VMs', '--vms', 'How many VMs need a place.'),
    'hosts': ('Hosts', '--hosts', 'How many hosts there are for them.'),
    'population': ('Population', '--population', 'How many placements a search improves at the same time.'),
    'iterations': ('Iterations', '--iterations', 'How often a search improves all of them. More need more time and can find better placements.'),
    'replications': ('Sets of VMs', '--replications', 'So many different sets of VMs are drawn and placed. More make the mean more reliable.'),
    'overcommit': ('CPU overcommit', 'overcommit.cpu', 'How many cores a host may promise for each core that it has: 1 to 16. With 1 it promises only what it has.'),
    'use': ('CPU use of a VM', 'workload.utilization', 'The part of its CPU that every VM uses all the time: 0.01 to 1. With 1 it uses all of it.'),
    'seed': ('Seed', '--seed', 'The same seed draws the same VMs and makes the same searches again.'),
    'limit': ('Time limit', '--time-limit', 'The run stops after this time: 30m, 2h or none. A stopped run has no result.'),
    'config': ('Properties file', '--config', 'A file that sets master.seed and log.level. Nothing else of the protocol can be changed. Empty: as it is.'),
    'workers': ('Cases at once', '--workers', 'auto, or 1 to 32. It changes how fast the run is, never what it finds.'),
    'heap': ('Memory for Java', '--heap-mib', 'In MiB. More memory allows more cases at once.'),
    'output': ('Results folder', '--output-dir', 'The run gets its own folder in there.')}
CHANGES = ('overcommit', 'use')         # Values of the configuration, given with --set.
BUILDS = (('if it has changed', None), ('always', '--force-build'), ('never, diagnostic only', '--skip-build'))


def accepted(arguments):
    try:
        return bool(parsed(cloudsim.parse_args, arguments))
    except (Failure, ValueError, OSError):
        return False


def trouble(error, arguments):
    """The Failure. If the speed of the VMs does not fit their CPU use, it names the closest uses that fit, because the speed cannot be changed here."""
    problem, key = failure(error), f'{FIELDS["use"][1]}='
    use = next((value.removeprefix(key) for value in arguments if value.startswith(key)), None)
    if not use or 'at utilization' not in problem.message or 'must be a multiple of' not in problem.message:
        return problem
    percent = round(100 * float(use))
    near = [next((cpu_sharing.text(other) for other in others if accepted([key + cpu_sharing.text(other) if value.startswith(key) else value for value in arguments])), None)
            for others in (range(percent - 1, 0, -1), range(percent + 1, 101))]
    return Failure(problem.code, f'{key[:-1]} cannot be {use} here, because the simulated times must stay exact with the speed of these VMs. Use {" or ".join(filter(None, near))}')


class Settings(Page):
    """`profile` is stress, scenario or a frozen one. The values stay until the app ends."""
    BINDINGS = [Binding('down,tab', 'app.focus_next', show=False, priority=True), Binding('up,shift+tab', 'app.focus_previous', show=False, priority=True), Binding('ctrl+r,enter', 'start', show=False)]

    def __init__(self, profile, preset=''):
        super().__init__()
        self.profile, self.preset, self.place = profile, preset, f'New run / {TITLES[preset or profile]}'
        self.options = self.plan = self.problem = None

    def names(self):
        own = ('vms', 'hosts', 'population', 'iterations', 'replications', 'seed', 'limit') if self.profile == 'stress' else (*CHANGES, 'limit') if self.profile == 'scenario' else ('config',)
        return *own, 'workers', 'heap', 'output'

    def values(self):
        """What was typed here before, or what the experiment starts with."""
        size = stress.PRESETS.get(self.preset, ('', ''))
        given = {'vms': size[0], 'hosts': size[1], 'population': 30, 'iterations': 40, 'replications': 5, 'seed': 123456, 'overcommit': 1, 'use': 1, 'limit': '2h', 'workers': 'auto',
                 'heap': self.app.preferences.get('heap_mib', 1024), 'output': self.app.output_parent}
        return {**given, **self.app.typed.get((self.profile, self.preset), {})}

    def compose(self):
        values = self.values()
        yield from self.top()
        with Horizontal(id='w-form'):
            with VerticalScroll(id='w-fields', can_focus=False):
                for name in self.names():
                    with Horizontal(classes='row'):
                        yield Static(FIELDS[name][0], classes='label', id=f'label-{name}')
                        yield Input(str(values.get(name, '')), id=f'field-{name}', compact=True)
                if not self.app.context.bundled:
                    with Horizontal(classes='row'):
                        yield Static('Build first', classes='label')
                        yield Option([text for text, _ in BUILDS], values.get('build', 0), id='field-build')
            with Vertical(id='w-plan'):
                yield Static('', id='w-title')
                yield Static('', id='w-text')
        yield Static('', id='w-caption')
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
                found += ['--set', f'{FIELDS[name][1]}={value}'] if value not in ('', '1') else []
            elif value:
                found += [FIELDS[name][1], value]
        if self.preset:
            found += ['--preset', self.preset]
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
                lines += [Text(text, c['warm' if warning else 'text']) for text, warning in assumed(self.cpu(), True)]
        self.query_one('#w-caption').update(Text('\n').join(lines))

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
        self.app.typed[self.profile, self.preset] = {name: self.query_one(f'#field-{name}', Input).value for name in self.names()} | {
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
            problem = trouble(error, arguments)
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
        table = Table.grid(padding=(0, 2))
        table.add_column(no_wrap=True)
        for name, value in rows:
            table.add_row(Text(name, c['muted']), Text(str(value), c['text']))
        self.query_one('#w-title').update(Text('What will happen', f'bold {c["text"]}'))
        parts = [Text(FROZEN[self.profile] + '\n', c['muted'])] if self.profile in FROZEN else [Text(f'{works["vms"]:,} VMs on {works["hosts"]:,} hosts, then a second program checks every result.\n', c['muted'])]
        cpu, low = self.cpu(), self.size.height < 40
        said = [Text(('' if warning else '\n') + text, c['warm' if warning else 'text']) for text, warning in assumed(cpu, low)]
        if self.profile == 'scenario' and not self.has_class('low'):
            said.append(Text(f'\nTo change more, save it as a file: lattora config new scenario --preset {self.preset} --output my-datacenter.json', c['dim']))
        self.query_one('#w-text').update(Group(*parts, table, *said, *(Text('\n' + clean(text), c['warm']) for text in self.plan['warnings'] if text not in cpu_sharing.warnings(cpu))))

    def action_start(self):
        arguments = self.arguments()
        try:
            options = parsed(cloudsim.parse_args, arguments)
        except (Failure, ValueError, OSError) as error:
            self.problem = trouble(error, arguments)
            self.redraw()
            self.query_one(f'#field-{self.wrong()}').focus()
            return
        self.app.remember(heap_mib=options.heap_mib)
        size = self.profile == 'stress' and stress.PRESETS.get(self.preset) != (options.vms, options.hosts)
        self.app.start_arguments(arguments, f'{options.vms:,} VMs on {options.hosts:,} hosts' if size else TITLES[self.preset or self.profile])
