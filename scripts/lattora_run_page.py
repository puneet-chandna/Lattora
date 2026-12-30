"""One run on the screen: while it works, and then its result on the same picture."""
from argparse import Namespace
from contextlib import suppress
from pathlib import Path
import textwrap
import time

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Static

from lattora_cases import Scene, waiting
from lattora_follow import Following
from lattora_jobs import clean
from lattora_names import DAMAGED, lasted, spoken, titled
from lattora_page import Log, Page
from lattora_picture import Placement
import lattora_placement
from lattora_run_text import headline, method, plan, trouble, trouble_text
import lattora_runs as runs
from lattora_widgets import bar, Curve, Keys, Lattice, Progress

STAGES = {'preflight': 'Checking this computer', 'build': 'Checking the engine', 'configuration': 'Reading the experiment', 'validation': 'Checking the result a second time'}


class Run(Page):
    """One run: while it works, and then its result, on the same picture."""
    BINDINGS = [Binding('left', 'turn(-1)', show=False), Binding('right', 'turn(1)', show=False), Binding('up', 'workload(-1)', show=False), Binding('down', 'workload(1)', show=False),
                Binding('m', 'resource', show=False), Binding('e', 'evidence', show=False), Binding('l', 'log', show=False), Binding('v', 'validate', show=False), Binding('x', 'export', show=False),
                Binding('o', 'report', show=False), Binding('a', 'again', show=False), Binding('comma', 'host(-1)', show=False), Binding('full_stop', 'host(1)', show=False)]

    def __init__(self, data=None, title='', hosts=None, plan=()):
        super().__init__()
        self.plan, self.calm, self.stopping = plan, 0, False
        self.data, self.place, self.hosts = data, title, hosts
        self.problem, self.came, self.arguments = None, None, ()       # `arguments`: what to start again if the run never got a folder.
        self.scene, self.key, self.resource, self.following, self.drawn, self.shown = None, None, 0, None, None, None
        self.started, self.live = time.monotonic(), data is None or data['state'] in runs.WORKING

    def compose(self) -> ComposeResult:
        yield from self.top()
        yield Static('', id='w-title')
        yield Static('', id='w-text')
        with Horizontal(id='w-body'):
            yield Lattice(id='w-lattice')
            with Vertical(id='w-side'):
                yield Static('', id='w-side-title')
                yield Curve(id='w-curve')
                yield Static('', id='w-side-text')
        yield Static('', id='w-caption')
        yield Progress(id='w-progress')
        yield Keys([])

    def opened(self):
        self.query_one('#w-curve').display = False
        if self.live:
            if self.data:           # It was started elsewhere, or before the app was opened.
                data = self.data
                self.following = Following(data['output_directory'], data['profile'])
                if not self.plan and (data.get('resolved_config') or data['profile'] not in ('scenario', 'dynamic')):
                    with suppress(*DAMAGED):
                        self.plan = plan(Namespace(**{**(data.get('effective_config') or {}), 'profile': data['profile']}), data.get('resolved_config'))
            self.show_empty(self.data)
            self.query_one(Keys).set(('ctrl+c', 'stop the run', 'app.cancel'), ('l', 'log', 'log'), ('esc', 'back, it goes on', 'back'), ('t', 'theme', 'app.next_theme'))
            c = self.app.colours
            self.show_plan(c)
            self.clock = self.set_interval(.12, self.follow)
            self.follow()
        else:
            self.query_one('#w-progress').display = False
            self.draw_trouble(self.app.colours) if self.problem else self.read(self.data)

    def begin(self, data):
        """The run that this page has waited for has its folder."""
        self.data, self.following = data, Following(data['output_directory'], data['profile'])
        if self.stopping:
            self.app.stop_run(data)

    def stop(self):
        """Without a folder there is nothing to stop yet, so the stop waits for it."""
        self.stopping = True
        if self.data and self.live:
            self.app.stop_run(self.data)

    def redraw(self):
        if self.live:
            self.follow()
        elif self.scene:
            self.draw(moved=False)
        elif self.problem:
            self.draw_trouble(self.app.colours)

    # While it works

    def show_plan(self, c):
        self.query_one('#w-side-title').update('')
        self.query_one('#w-side-text').update(Text('\n').join(Text(line, c['text' if line and line[0] != ' ' else 'muted']) for line in self.plan))

    def follow(self):
        if not self.live:
            return
        now = self.following
        if now:
            now.look()
            if self.data and (data := runs.read(now.folder)) and data['state'] not in runs.WORKING:
                self.finish(data)
                return
        self.draw_live(now)

    def draw_live(self, now):
        c = self.app.colours
        stage = (now.stage if now else '') or 'preflight'
        elapsed = runs.seconds({**self.data, 'state': 'running'}) if self.data else time.monotonic() - self.started
        name, _, checking = stage.partition('-validation')
        validating = stage.endswith('validation')
        active, working = ((now.now.get('current_case') or {}) if now else {}), now and now.group == name and not validating
        title = STAGES.get('validation' if validating else name, '')
        if working:
            title = f'{active["algorithm"]} is looking for a better place' if active.get('algorithm') in ('HO', 'GA') else 'Placing the VMs'
            if now.profile == 'dynamic':
                title = f'{active.get("replanner", "The planner")} runs through the day' if active else 'Running through the day'
            elif name.startswith('calibration'):
                title = f'A small trial first, with {name.partition("-")[2]} VMs'
        self.query_one('#w-title').update(Text('Stopping the run' if self.stopping else title or 'Starting the engine', f'bold {c["text"]}'))
        facts = [lasted(elapsed) if elapsed >= 10 else f'{elapsed:.0f} s']
        if working and now.total:
            facts.insert(0, f'{now.done:,} of {now.total:,} cases')
        if working and now.expected and now.evaluations:
            facts.insert(1, f'{now.evaluations:,} of {now.expected:,} placements tried')
        if working and active.get('horizon_ms'):
            facts.insert(1, f'{active["time_ms"] / 3600000:.1f} of {active["horizon_ms"] / 3600000:g} simulated hours')
        self.query_one('#w-text').update(Text('   '.join(facts), c['muted']))
        progress = self.query_one(Progress)
        progress.share = min(1, now.evaluations / now.expected) if working and now.expected else now.done / now.total if working and now.total else 1 if validating else None
        progress.refresh()
        if not working:
            if validating:
                self.query_one('#w-caption').update(Text('An independent program reads the recorded files and computes the result again.', c['muted']))
            return
        self.draw_search(now, c)
        if not self.drawn:
            self.query_one('#w-caption').update(Text(f'{active["algorithm"]} has tried {spoken(now.tried, "placement")}. Its best one appears here when it is finished.' if now.tried else '', c['muted']))
        newest = next((key for key in reversed(now.cases) if key in now.power), None)
        if newest and newest != self.drawn and time.monotonic() >= self.calm and not name.startswith('calibration') and (case := now.case(newest)):
            self.query_one(Lattice).show(case.placement(case.resources()[0]), 'move' if self.drawn and self.drawn[:2] == newest[:2] else 'fall')
            self.drawn, self.shown, self.calm = newest, newest[:2], time.monotonic() + 2.2       # Time to see one placement before the next.
            self.query_one('#w-caption').update(Text.assemble((case.algorithm, f'bold {c["text"]}'), (f' uses {case.used:,} of {len(case.hosts):,} hosts', c['text']), (f'   {now.power[newest]:,.0f} W', c['warm'])))

    def draw_search(self, now, c):
        """The best power of the newest search, and what each algorithm has found for the same VMs."""
        key, curve = now.current, self.query_one('#w-curve')
        curve.display = bool(key and now.series.get(key))
        if not curve.display:
            self.show_plan(c)
            return
        active = now.now.get('current_case') or {}
        n, t = active.get('population'), active.get('iterations')
        curve.values, curve.total = [*now.series[key], (now.at[key], now.series[key][-1][1])], max(now.at[key], n + 3 * n * t if n and t else 1)
        curve.refresh()
        self.query_one('#w-side-title').update(Text.assemble((f'{now.series[key][-1][1]:,.0f} W', f'bold {c["warm"]}'), (f'  best power so far, {key[2]}', c['muted'])))
        rows = []
        for other in dict.fromkeys((*now.power, *(k for k in now.series if k == key))):
            if other[:2] == key[:2]:
                rows.append(Text.assemble((f'{other[2]:<17}', c['text']), (f'{now.power[other]:>8,.0f} W', c['warm']) if other in now.power else (f'{now.at[other]:>8,} tried', c['muted'])))
        self.query_one('#w-side-text').update(Text('\n').join([Text('For these VMs', c['muted']), *rows]))

    # The result

    def finish(self, data):
        """The run has ended: the same picture becomes the result."""
        self.live = False
        self.data = data
        self.query_one('#w-progress').display = False
        self.query_one('#w-curve').display = False
        self.read(data)

    def fail(self, problem):
        """A run that ended before it had a folder."""
        self.live, self.problem = False, problem
        if self.complete:       # Else on_mount shows it.
            self.query_one('#w-progress').display = False
            self.draw_trouble(self.app.colours)

    def draw_trouble(self, c):
        """Why there is no result, and what helps."""
        now, data = self.following, self.scene and self.scene.data
        if self.scene and self.came is None:
            now = now or Following(data['output_directory'], data['profile'])
            now.look()
            self.came = now.done, now.total
        found = trouble(self.problem, data, self.came)
        if self.problem.code.startswith('CONFIG') and '--config' in self.arguments:
            found.said += f' ({runs.shared.sanitize(self.arguments[self.arguments.index("--config") + 1])})'
        self.query_one('#w-side').display = False
        self.show_empty(data)
        self.query_one('#w-title').update(Text(found.title, f'bold {c["text" if found.calm else "error"]}'))
        self.query_one('#w-text').update(trouble_text(found, c, min(92, self.size.width - 6)) + Text.assemble(('\n\nWhat helps\n', c['muted']), (found.help, c['text'])))
        self.query_one('#w-caption').display = False
        self.query_one(Keys).set(*[('a', 'run again', 'again')] if data or self.arguments else (), *[('l', 'log', 'log'), ('e', 'details', 'evidence')] if data else (),
                                 ('n', 'new run', 'app.new'), ('f5', 'this computer', 'app.computer'), ('esc', 'back', 'back'))

    def show_empty(self, data):
        """The hosts of a run without a result are empty."""
        lattice, config = self.query_one(Lattice), (data or {}).get('resolved_config')
        if not self.hosts and data and data['profile'] == 'stress' and 'hosts' in (data.get('effective_config') or {}):
            self.hosts = Placement([1] * data['effective_config']['hosts'], [], None)
        elif config and not self.hosts:
            with suppress(*DAMAGED):
                self.hosts = waiting(config)
        lattice.display = bool(self.hosts)
        self.query_one('#w-body').styles.margin = 1, 0
        if self.hosts and lattice.placement is not self.hosts:
            lattice.show(self.hosts, 'still')

    @work(thread=True, exclusive=True)
    def read(self, data):
        scene = Scene(data)
        self.hand_over(self.show, scene)

    def show(self, scene):
        self.scene, self.place = scene, titled(scene.data)
        self.refresh_top()
        lattice = self.query_one(Lattice)
        if scene.cases:
            self.key = scene.best()
        elif scene.day:
            self.key = 0, scene.day.names[-1]
        else:
            lattice.display = False
        self.draw()

    def draw(self, moved=True):
        c, scene, lattice = self.app.colours, self.scene, self.query_one(Lattice)
        if scene.problem:
            self.problem = scene.problem
            self.draw_trouble(c)
            return
        title, facts = headline(scene, self.key, self.has_class('slim'))
        self.query_one('#w-title').update(Text(title, f'bold {c["text"]}'))
        many = self.workloads() if self.key else ()
        if len(many) > 1:
            facts += f'   {"day" if scene.day else "workload"} {many.index(self.key[0] if scene.day else self.key[:2]) + 1} of {len(many)}'
        self.query_one('#w-text').update(Text(facts, c['muted']))
        if scene.day:
            if moved:
                lattice.show_day(scene.day.rows[self.key], scene.day.horizon)
            self.query_one('#w-caption').update(Text(f'Each line is a host, lit while VMs are on it: the {"darker" if self.app.theme.endswith("paper") else "brighter"}, the more cores.', c['muted']))
        elif scene.cases:
            case = scene.cases[self.key]
            if moved:
                names = case.resources()
                lattice.show(case.placement(names[self.resource % len(names)]), 'move' if self.shown in (None, self.key[:2]) else 'fall')
                self.shown = self.key[:2]
            self.legend()
        self.draw_side(c)
        self.query_one(Keys).set(*[('←→', 'planner' if scene.day else 'algorithm', 'turn(1)')] if len(self.around()) > 1 else (), *[('↑↓', 'day' if scene.day else 'workload', 'workload(1)')] if len(self.workloads()) > 1 else (),
                                 *[('m', 'measure', 'resource')] if scene.cases and next(iter(scene.cases.values())).inputs else (), ('e', 'details', 'evidence'), ('v', 'check again', 'validate'),
                                 *[('o', 'report', 'report')] if scene.profile in ('scenario', 'dynamic') else (), *[('x', 'export', 'export')] if scene.profile == 'scenario' else (),
                                 ('a', 'again', 'again'), ('?', 'keys', 'app.help'), ('esc', 'back', 'back'))

    def legend(self):
        c, case = self.app.colours, self.scene.cases[self.key]
        host, caption = self.query_one(Lattice).marked, self.query_one('#w-caption')
        if host is not None and host < len(case.hosts):
            here = case.on_host(host)
            room = max(1, (self.size.width - 8) // 8)
            caption.update(Text.assemble((case.host(host), c['text']), ('\n' + ', '.join(here[:room]) + (f' and {len(here) - room:,} more' if len(here) > room else ''), c['muted'])))
            return
        names = case.resources()
        name = names[self.resource % len(names)]
        scarce = not self.resource % len(names) and self.size.width >= 100
        first = f'Blocks are VMs, as tall as their {name}{", the scarcest here" if scarce else ""}.' if case.inputs else 'Blocks are VMs, their sizes unknown.' if self.has_class('slim') else 'Blocks are VMs. Their sizes are not recorded here.'
        caption.update(Text(first if self.size.width < 72 else first + f' Warm is power, {"pale" if self.app.theme.endswith("paper") else "dark"} is off.', c['muted']))

    def on_lattice_looked(self, event):
        if self.scene and self.scene.cases:
            self.legend()

    def draw_side(self, c):
        scene, width = self.scene, max(20, self.query_one('#w-side').size.width or 36)
        self.query_one('#w-side').display = True
        if scene.day:
            rows = [(row['name'], row['energy_kj_total'], f'{spoken(row["moves"], "move")}, {spoken(row["boots"], "start")} of a host') for row in scene.result['algorithms']]
            title = f'Energy, {spoken(scene.day.replications, "day")}'
        else:
            here = [row for row in scene.result['algorithms'] if row['workload'] == self.key[0]]
            rows = [(row['name'], row['energy_kj_mean'], self.hosts_text(row['name'])) for row in here if row['energy_kj_mean'] is not None]
            cases = max((row['cases'] for row in here), default=1)
            lost = [(row['name'], row['without_placement'] if row['cases'] else 0) for row in here if row['without_placement']]
            title = 'Energy' + (f', mean of {cases:,} workloads' if cases > 1 else '')
        rows.sort(key=lambda row: row[1])
        lost = lost if scene.cases else []
        least, most, chosen = rows[0][1], rows[-1][1], self.key[-1]
        slim = self.has_class('slim')
        text = [Text(title, c['muted'])] + ([] if slim else [Text('')])
        tight = len(rows) > 5 or self.has_class('low') or self.has_class('slim')
        for name, energy, note in rows:
            more = 'least' if energy <= least * (1 + 1e-12) else f'+{100 * (energy / least - 1):,.{0 if energy > 1.1 * least else 1}f} %'
            if scene.day:
                base = next((row[1] for row in rows if row[0] == 'None'), None)
                more = '' if name == 'None' or not base else f'{100 * (energy / base - 1):+.1f} %'
            elif most <= least * (1 + 1e-12):
                more = 'equal'
            tone, amount = c['text'] if name == chosen else c['muted'], f'{energy:,.1f} kJ' if energy < 1e5 else f'{energy / 1000:,.1f} MJ'
            mark = ('▌' if name == chosen else ' ', c['high'])
            if tight:
                sizes = f'{amount:>11}' if width > 60 else ''        # Next to the picture there is no room for a bar and its number.
                text.append(Text.assemble(mark, (f'{name:<17}', tone), bar(energy / most, width - 26 - len(sizes), c, name == chosen, thin=True), (f'{sizes}{more:>8}', tone)))
            else:
                text += [Text.assemble(mark, (f'{name:<{width - 21}}', f'bold {tone}' if name == chosen else tone), (f'{amount:>11}', c['warm'] if name == chosen else tone), (f'{more:>8}', tone)),
                         Text.assemble(mark, bar(energy / most, width - 2, c, name == chosen)), Text.assemble(mark, (note, c['muted'])), Text('')]
        for name, sets in lost:
            text.append(Text(f' {name}: no placement' + (f' for {spoken(sets, "workload")}' if sets else ''), c['muted']))
        text += [Text('')] if tight and not slim else []
        said = textwrap.wrap(method(scene, self.key), width - 1)
        text += [Text(line, c['text']) for line in said[:1 if self.has_class('low') else 4]] + ([] if slim else [Text('')])
        replay = scene.result['claims'].get('replay')
        text += [Text.assemble(('✓ ', c['high']), ('Checked by a second program', c['text'])), Text(('  Every plan was made again.' if scene.day else '  Every search was repeated.') if replay == 'full' else '  The recorded rows were checked.' if replay == 'partial' else '  The recorded numbers agree.', c['muted']),
                 Text('  A simulation of these VMs only.', c['muted'])][:1 if slim and len(rows) > 6 else 3]
        room = self.query_one('#w-side').size.height
        while not slim and room and len(text) > room and (gaps := [index for index, line in enumerate(text) if not line.plain]):
            del text[gaps[-1]]          # Air goes before words.
        self.query_one('#w-side-title').update('')
        self.query_one('#w-side-title').display = False
        self.query_one('#w-side-text').update(Text('\n').join(text))

    def hosts_text(self, name):
        used = [case.used for (workload, _, algorithm), case in self.scene.cases.items() if workload == self.key[0] and algorithm == name]
        return (f'{min(used):,} to {max(used):,} hosts' if max(used) > min(used) else spoken(max(used), 'host')) + ' in use'

    def around(self):
        """The cases with the same VMs."""
        if self.scene.day:
            return [(self.key[0], name) for name in self.scene.day.names]
        means = {row['name']: row['energy_kj_mean'] or 0 for row in self.scene.result['algorithms'] if row['workload'] == self.key[0]} if self.scene.cases else {}
        return sorted((key for key in self.scene.cases if key[:2] == self.key[:2]), key=lambda key: means.get(key[2], 0))       # As the bars stand.

    def workloads(self):
        if self.scene.day:
            return list(range(self.scene.day.replications))
        return list(dict.fromkeys(key[:2] for key in self.scene.cases))

    def ready(self):
        return self.scene and self.key is not None

    def action_turn(self, by):
        if self.ready():
            keys = self.around()
            self.key = keys[(keys.index(self.key) + by) % len(keys)]
            self.draw()

    def action_workload(self, by):
        if self.ready() and len(self.workloads()) > 1:
            many = self.workloads()
            if self.scene.day:
                self.key = many[(self.key[0] + by) % len(many)], self.key[1]
            else:
                there = many[(many.index(self.key[:2]) + by) % len(many)]
                same = (*there, self.key[2])
                self.key = same if same in self.scene.cases else next(key for key in self.scene.cases if key[:2] == there)
            self.draw()

    def action_resource(self):
        if self.ready() and self.scene.cases:
            self.resource += 1
            self.draw()

    def action_host(self, by):
        if self.ready() and self.scene.cases:
            count, lattice = len(self.scene.cases[self.key].hosts), self.query_one(Lattice)
            lattice.look((lattice.marked + by) % count if lattice.marked is not None else 0 if by > 0 else count - 1)

    def action_log(self):
        folder = self.following.folder if self.following else self.data and Path(self.data['output_directory'])
        if folder:
            self.app.push_screen(Log('Log', lambda: (runs.log(data)[1] if (data := runs.read(folder)) else None) or folder/'console.log', live=self.live))

    def action_evidence(self):
        if self.data and not self.live:
            self.app.details(self.data)

    def action_validate(self):
        if not self.live:
            self.app.validate(self.data)

    def action_again(self):
        if self.data and not self.live:
            self.app.again(self.data)
        elif self.problem and self.arguments:
            self.app.start_arguments(self.arguments, self.place)

    def action_export(self):
        if not self.ready() or self.scene.profile != 'scenario':
            return
        target = Path.cwd()/f'placement-{self.scene.name}-{self.key[2]}.csv'
        try:
            lattora_placement.answer(Namespace(run=str(self.scene.folder), output_dir=None, algorithm=self.key[2], replication=self.key[1], output=target, replace=False))
        except (runs.Failure, OSError, ValueError) as error:
            self.app.notify(clean(error), severity='error')
        else:
            self.app.say(f'Written: {target}')

    def action_report(self):
        if self.ready() and self.scene.profile in ('scenario', 'dynamic'):
            self.app.make_report(self.scene.folder)
