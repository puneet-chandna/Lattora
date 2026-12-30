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
from algorithm_table import GIVEN
from lattora_names import called, DAMAGED, spoken, titled
from lattora_page import Log, Page
from lattora_picture import Placement, towers
import lattora_placement
from lattora_run_text import bar, checked, comparison, headline, lengths, method, plan, trouble, trouble_text, working
import lattora_runs as runs
from lattora_widgets import Curve, Keys, Lattice, Progress


def gone(folder):
    return runs.Failure('RUN_NOT_FOUND', f'The folder {folder} is gone')


class Run(Page):
    """One run: while it works, and then its result, on the same picture."""
    BINDINGS = [Binding('left', 'turn(-1)', show=False), Binding('right', 'turn(1)', show=False), Binding('up', 'workload(-1)', show=False), Binding('down', 'workload(1)', show=False),
                Binding('m', 'resource', show=False), Binding('e', 'evidence', show=False), Binding('l', 'log', show=False), Binding('v', 'validate', show=False), Binding('x', 'export', show=False),
                Binding('o', 'report', show=False), Binding('a', 'again', show=False), Binding('comma', 'host(-1)', show=False), Binding('full_stop', 'host(1)', show=False)]

    def __init__(self, data=None, title='', hosts=None, plan=()):
        super().__init__()
        self.plan, self.calm, self.stopping, self.was_open = plan, 0, False, False
        self.data, self.place, self.hosts = data, title, hosts
        self.problem, self.came, self.arguments = None, None, ()       # `arguments`: what to start again if the run never got a folder.
        self.scene, self.key, self.resource, self.following, self.drawn, self.shown = None, None, 0, None, None, None
        self.started, self.live = time.monotonic(), data is None or runs.works(data)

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

    def begin(self, folder):
        """The run that this page has waited for has its folder."""
        data = runs.read(folder)
        if data is None:
            self.fail(gone(folder))
            return
        self.data, self.following = data, Following(data['output_directory'], data['profile'])
        if self.stopping:
            self.app.stop_run(data, self)

    def stop(self):
        """Without a folder there is nothing to stop yet, so the stop waits for it."""
        self.stopping = True
        if self.data and self.live:
            self.app.stop_run(self.data, self)

    def not_stopped(self):
        """It works on, and it can be asked again."""
        self.stopping = False
        self.redraw()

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
            data = runs.read(now.folder)
            if data is None:
                self.fail(gone(now.folder))
                return
            if not runs.works(data):
                self.finish(data)
                return
        self.draw_live(now)

    def draw_live(self, now):
        c = self.app.colours
        elapsed = runs.seconds({**self.data, 'state': 'running'}) if self.data else time.monotonic() - self.started
        title, facts, share, step = working(now, elapsed)
        self.query_one('#w-title').update(Text('Stopping the run' if self.stopping else title, f'bold {c["text"]}'))
        self.query_one('#w-text').update(Text('   '.join(facts), c['muted']))
        progress = self.query_one(Progress)
        progress.share = share
        progress.refresh()
        if step != 'search':
            if step == 'check':
                self.query_one('#w-caption').update(Text('An independent program reads the recorded files and computes the result again.', c['muted']))
            return
        active = now.now.get('current_case') or {}
        self.draw_search(now, c)
        if not self.drawn:
            self.query_one('#w-caption').update(Text(f'{active.get("algorithm", "The algorithm")} has tried {spoken(now.tried, "placement")}. Its best one appears here when it is finished.' if now.tried else '', c['muted']))
        newest = next((key for key in reversed(now.cases) if key in now.power), None)
        if newest and newest != self.drawn and time.monotonic() >= self.calm and not now.group.startswith('calibration') and (case := now.case(newest)):
            try:
                placed = case.placement(case.resources()[0])
            except DAMAGED:
                return
            self.query_one(Lattice).show(placed, 'move' if self.drawn and self.drawn[:2] == newest[:2] else 'fall')
            self.drawn, self.shown, self.calm = newest, newest[:2], time.monotonic() + 2.2       # Time to see one placement before the next.
            self.query_one('#w-caption').update(Text.assemble((called(case.algorithm), f'bold {c["text"]}'), (f' uses {case.used:,} of {len(case.hosts):,} hosts', c['text']), (f'   {now.power[newest]:,.0f} W', c['warm'])))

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
        """A run that ended before it had a folder, or whose folder is gone."""
        self.live, self.problem = False, problem
        if self.complete:       # Else on_mount shows it.
            self.query_one('#w-progress').display = self.query_one('#w-curve').display = False
            self.draw_trouble(self.app.colours)
        elif self.was_open and self not in self.app.screen_stack:           # Somebody has pressed Esc, and must not believe that it works.
            found = trouble(problem)
            self.app.notify(f'{self.place}: {found.title}. {found.said} {found.help}', severity='error', timeout=20)

    def draw_trouble(self, c):
        """Why there is no result, and what helps."""
        now, data = self.following, self.scene.data if self.scene else self.data
        lost = self.problem.code == 'RUN_NOT_FOUND'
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
        self.query_one(Keys).set(*[('a', 'run again', 'again')] if data or self.arguments else (), *[('l', 'log', 'log'), ('e', 'details', 'evidence')] if data and not lost else (),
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
            self.call_after_refresh(lambda: self.complete and self.scene is scene and self.legend())        # The room for the picture is known then.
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
        names, lattice = case.resources(), self.query_one(Lattice)
        name = names[self.resource % len(names)]
        if lattice.size.width and towers(case.placement(name).capacity, *lattice.size) is None:
            caption.update(Text(f'Each tile is a host: the {"darker" if self.app.theme.endswith("paper") else "brighter"}, the fuller. The {"palest" if self.app.theme.endswith("paper") else "dark"} ones are off.', c['muted']))
            return
        scarce = not self.resource % len(names) and self.size.width >= 100
        first = f'Blocks are VMs, as tall as their {name}{", the scarcest here" if scarce else ""}.' if case.inputs else 'Blocks are VMs, their sizes unknown.' if self.has_class('slim') else 'Blocks are VMs. Their sizes are not recorded here.'
        caption.update(Text(first if self.size.width < 72 else first + f' Warm is power, {"pale" if self.app.theme.endswith("paper") else "dark"} is off.', c['muted']))

    def on_lattice_looked(self, event):
        if self.scene and self.scene.cases:
            self.legend()

    def draw_side(self, c):
        scene, width = self.scene, max(20, self.query_one('#w-side').size.width or 36)
        self.query_one('#w-side').display = True
        title, rows, lost, warned = comparison(scene, self.key)
        chosen, slim = self.key[-1] if self.key else None, self.has_class('slim')
        text = [Text(title, c['muted'])] + ([] if slim else [Text('')])
        high = self.query_one('#w-side').size.height
        tight = len(rows) > 5 or self.has_class('low') or slim or high and 3 * len(rows) + 7 > high
        room = width - 26 - (11 if width > 60 else 0) if tight else width - 2          # Next to the picture there is no room for a thin bar and its number.
        sizes = lengths([row[1] for row in rows], room, 2 if tight else 8)
        for (name, _, amount, more, note), size in zip(rows, sizes):
            tone = c['text'] if name == chosen else c['muted']
            mark = ('▌' if name == chosen else ' ', c['high'])
            if tight:
                text.append(Text.assemble(mark, (f'{called(name):<17}', tone), bar(size, room, c, name == chosen, thin=True), ((f'{amount:>11}' if width > 60 else '') + f'{more:>8}', tone)))
            else:
                text += [Text.assemble(mark, (f'{called(name):<{width - 21}}', f'bold {tone}' if name == chosen else tone), (f'{amount:>11}', c['warm'] if name == chosen else tone), (f'{more:>8}', tone)),
                         Text.assemble(mark, bar(size, room, c, name == chosen)), Text.assemble(mark, (note, c['muted'])), Text('', end='gap')]
        text += [Text(line, c['muted']) for name, why in lost for line in textwrap.wrap(f'{called(name)}: {why}', width - 1, initial_indent=' ', subsequent_indent='   ')]
        text += [Text(line, c['text']) for line in textwrap.wrap(' '.join(warned), width - 1)]
        text += [Text('')] if tight and not slim else []
        said = textwrap.wrap(method(scene, self.key), width - 1) if self.key and not (slim and self.key[-1] == GIVEN) else []
        text += [Text(line, c['text']) for line in said[:1 if self.has_class('low') else 4]] + ([] if slim else [Text('')])
        first, *others = checked(scene)
        text += [Text.assemble(('✓ ', c['high']), (first, c['text'])), *(Text('  ' + line, c['muted']) for line in others)][:1 if slim and len(rows) > 6 else 3]
        if high and not slim and len(text) > high:         # Air goes before words, and between the bars all of it or none.
            last = max((index for index, line in enumerate(text) if line.end == 'gap'), default=0)
            text = [line for index, line in enumerate(text) if line.end != 'gap' or index == last]
            while len(text) > high and (gaps := [index for index, line in enumerate(text) if not line.plain]):
                del text[gaps[-1]]
        self.query_one('#w-side-title').update('')
        self.query_one('#w-side-title').display = False
        self.query_one('#w-side-text').update(Text('\n').join(text))

    def around(self):
        """The cases with the same VMs."""
        if self.scene.day:
            return [(self.key[0], name) for name in self.scene.day.names]
        place = {name: number for number, (name, *_) in enumerate(self.scene.fair(self.key[0]).rows if self.key else ())}
        return sorted((key for key in self.scene.cases if key[:2] == self.key[:2]), key=lambda key: place.get(key[2], 0))       # As the bars stand.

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
        if self.data and not self.live and not (self.problem and self.problem.code == 'RUN_NOT_FOUND'):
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
