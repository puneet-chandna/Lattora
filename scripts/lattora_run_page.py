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
from textual.containers import Horizontal, Vertical, VerticalScroll

from lattora_cases import Scene, empty_hosts, waiting
from lattora_follow import Following
from lattora_jobs import clean, Order
from algorithm_table import GIVEN
from lattora_names import both_ends, called, DAMAGED, spoken, titled
from lattora_page import contained, Log, NOT_DRAWN, Page
from lattora_picture import apart, missing_sign, towers
import lattora_placement
from lattora_run_text import BEYOND, OVER, assumed_in, bar, checked, chosen, comparison, elsewhere, headline, hosts_text, lengths, load_bar, method, overloaded, plan, servers, trouble, trouble_text, working
import lattora_runs as runs
import recorded_cloud
import tuning_text
from lattora_settings import CHANGES, FIELDS
from lattora_widgets import Curve, Keys, Lattice, Progress, Words


FEW = 4         # So many overloaded hosts stand in a small window, so that it still has the picture.


def gone(folder):
    return runs.Failure('RUN_NOT_FOUND', f'The folder {folder} is gone')


class Side(Vertical):
    """The words beside the picture. They are written for a height, so another one needs others."""
    def on_resize(self):
        if not self.screen.failed:
            self.screen.settle()


class Run(Page):
    """One run: while it works, and then its result, on the same picture."""
    BINDINGS = [Binding('left', 'turn(-1)', show=False), Binding('right', 'turn(1)', show=False), Binding('up', 'workload(-1)', show=False), Binding('down', 'workload(1)', show=False),
                Binding('pageup', 'page(-1)', show=False), Binding('pagedown', 'page(1)', show=False), Binding('home', 'page(-9999)', show=False), Binding('end', 'page(9999)', show=False),
                Binding('m', 'resource', show=False), Binding('e', 'evidence', show=False), Binding('l', 'log', show=False), Binding('v', 'validate', show=False), Binding('x', 'export', show=False),
                Binding('o', 'report', show=False), Binding('a', 'again', show=False), Binding('comma', 'host(-1)', show=False), Binding('full_stop', 'host(1)', show=False)]

    def __init__(self, data=None, title='', hosts=None, plan=()):
        super().__init__()
        self.plan, self.calm, self.stopping, self.was_open = plan, 0, False, False
        self.data, self.place, self.hosts = data, title, hosts
        self.problem, self.came, self.arguments = None, None, ()       # `arguments`: what to start again if the run never got a folder.
        self.order = Order()        # The run until it has one.
        self.scene, self.key, self.resource, self.following, self.drawn, self.shown = None, None, 0, None, None, None
        self.started, self.live = time.monotonic(), data is None or runs.works(data)

    def compose(self) -> ComposeResult:
        yield from self.top()
        yield Words('', id='w-title')
        yield Words('', id='w-text')
        with Horizontal(id='w-body'):
            yield Lattice(id='w-lattice')
            with Side(id='w-side'):
                yield Words('', id='w-side-title')
                yield Curve(id='w-curve')
                yield Words('', id='w-side-text')
            with VerticalScroll(id='w-over', can_focus=False):
                yield Words('', id='w-over-text')
        yield Words('', id='w-caption')
        yield Progress(id='w-progress')
        yield Keys([])

    def opened(self):
        self.query_one('#w-curve').display = self.query_one('#w-over').display = False
        if self.live:
            if self.data:           # It was started elsewhere, or before the app was opened.
                data = self.data
                self.following = Following(data['output_directory'], data['profile'])
                if not self.plan and (data.get('resolved_config') or data['profile'] not in ('scenario', 'dynamic', 'tuning')):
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
        self.stopping = True
        if not self.data:
            self.order.stop()
        elif self.live:
            self.app.stop_run(self.data, self)

    def not_stopped(self):
        """It works on, and it can be asked again."""
        self.stopping = False
        if self.complete:       # Somebody can leave while it is asked.
            self.redraw()

    def redraw(self):
        if self.live:
            self.follow(again=True)
        elif self.scene:
            self.draw(moved=False)
        elif self.problem:
            self.draw_trouble(self.app.colours)

    # While it works

    def show_plan(self, c):
        self.query_one('#w-side-title').update('')
        self.query_one('#w-side-text').update(Text('\n').join(Text(line, c['text' if line and line[0] != ' ' else 'muted']) for line in self.plan))

    def follow(self, again=False):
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
        self.draw_live(now, again)

    def draw_live(self, now, again=False):
        """A record that is damaged, or that is written at this moment, changes nothing."""
        with suppress(Exception):
            self.draw_work(now, again)

    def draw_work(self, now, again):
        """`again`: also what usually stays until there is something new, because the colours are others now."""
        c = self.app.colours
        elapsed = runs.seconds({**self.data, 'state': 'running'}) or 0 if self.data else time.monotonic() - self.started
        title, facts, share, step = working(now, elapsed)
        self.query_one('#w-title').update(Text('Stopping the run' if self.stopping else title, f'bold {c["text"]}'))
        self.query_one('#w-text').update(Text('   '.join(facts), c['muted']))
        progress = self.query_one(Progress)
        progress.share = share
        progress.refresh()
        if again:
            self.draw_search(now, c) if now else self.show_plan(c)
            if self.drawn:
                self.say_newest(c)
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
            self.newest = case, now.power[newest]
            self.drawn, self.shown, self.calm = newest, newest[:2], time.monotonic() + 2.2       # Time to see one placement before the next.
            self.say_newest(c)

    def say_newest(self, c):
        case, watts = self.newest
        self.query_one('#w-caption').update(Text.assemble((called(case.algorithm), f'bold {c["text"]}'), (f' uses {case.used:,} of {len(case.hosts):,} hosts', c['text']), (f'   {watts:,.0f} W', c['warm']) if watts is not None else (f'   {spoken(len(case.worst), "host")} overloaded', c['error']) if case.worst else ''))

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
                rows.append(Text.assemble((f'{called(other[2]):<17}', c['text']), (f'{now.power[other]:>8,.0f} W', c['warm']) if now.power.get(other) is not None else ('   no watts', c['muted']) if other in now.power else (f'{max(now.at[other], now.tried if other == now.active[1:] else 0):>8,} tried', c['muted'])))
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
            self.app.notify(f'{self.place}: {found.title}. {found.said} {elsewhere(found.help)}', severity='error', timeout=20)

    def broken(self, error):
        """The page says so, and keeps the keys that need no picture. This says nothing about the files: whoever reads them does that. While a run works, only its picture goes."""
        c, complete = self.app.colours, bool(self.data) and self.data['state'] == 'complete'
        self.query_one('#w-body').display = False
        if self.live:
            return
        self.query_one('#w-caption').display = self.query_one('#w-progress').display = False
        self.query_one('#w-title').update(Text(NOT_DRAWN, f'bold {c["error"]}'))
        self.query_one('#w-text').update(Text.assemble((f'Something in it cannot be shown in this window ({clean(error)[:120] or type(error).__name__}).', c['muted']), ('\n\nWhat helps\n', c['muted']),
                                                       ('Another key or another size of the window tries it again.' + ('\nv checks the files of the run.' if complete else ''), c['text'])))
        self.query_one(Keys).set(*[('v', 'check again', 'validate')] if complete else (), ('l', 'log', 'log'), ('e', 'details', 'evidence'), ('n', 'new run', 'app.new'), ('esc', 'back', 'back'))

    def uncover(self):
        self.query_one('#w-body').display = self.query_one('#w-caption').display = True

    @contained
    def draw_trouble(self, c):
        """Why there is no result, and what helps."""
        now, data = self.following, self.scene.data if self.scene else self.data
        lost = self.problem.code == 'RUN_NOT_FOUND'
        if self.scene and self.came is None:
            now = now or Following(data['output_directory'], data['profile'])
            now.look()
            self.came = now.counts()[:2]
        found = trouble(self.problem, data, self.came)
        if self.problem.code.startswith('CONFIG') and '--config' in self.arguments:
            found.said += f' ({runs.shared.sanitize(self.arguments[self.arguments.index("--config") + 1])})'
        if self.adjustable():
            found.help += ' Or press e to set it for one run.'
        self.query_one('#w-side').display = False
        self.show_empty(data)
        self.query_one('#w-title').update(Text(found.title, f'bold {c["text" if found.calm else "error"]}'))
        width, over = max(1, min(92, self.size.width - 6)), self.query_one('#w-over')
        gap = '\n\n'
        if found.hosts and self.size.height < 22:       # The hosts say more than the sum of them, and need the room.
            found.bars, gap = [], '\n'
        self.query_one('#w-text').update(trouble_text(found, c, width) + Text.assemble((f'{gap}What helps\n', c['muted']), (found.help, c['text']),
                                                                                       (f'{gap}CPU that the VMs of each host need, and get of that' if found.hosts else '', c['muted'])))
        self.query_one('#w-caption').display = False
        over.display = bool(found.hosts)
        if found.hosts:
            self.query_one(Lattice).display = False
            self.query_one('#w-over-text').update(hosts_text(found, c, width))
            self.call_after_refresh(self.trouble_keys, data, lost)
        self.trouble_keys(data, lost)

    @contained
    def trouble_keys(self, data, lost):
        self.query_one(Keys).set(*[('↑↓', 'all hosts', 'workload(1)')] if self.query_one('#w-over').max_scroll_y else (), *[('a', 'run again', 'again')] if data or self.arguments else (), *[('l', 'log', 'log'), ('e', 'details', 'evidence')] if data and not lost else (),
                                 *[('e', 'settings', 'evidence')] if self.adjustable() else (), ('n', 'new run', 'app.new'), ('f5', 'this computer', 'app.computer'), ('esc', 'back', 'back'))

    def show_empty(self, data):
        """The hosts of a run without a result are empty."""
        lattice, config = self.query_one(Lattice), (data or {}).get('resolved_config')
        if not self.hosts and data and data['profile'] == 'stress' and 'hosts' in (data.get('effective_config') or {}):
            with suppress(*DAMAGED):
                self.hosts = empty_hosts(data['effective_config']['hosts'])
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

    @contained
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

    @contained
    def draw(self, moved=True):
        c, scene, lattice = self.app.colours, self.scene, self.query_one(Lattice)
        if scene.problem:
            self.problem = scene.problem
            self.draw_trouble(c)
            return
        if scene.words:
            self.draw_words(c)
            return
        title, facts = headline(scene, self.key, self.has_class('slim'))
        if self.without_words():
            less = recorded_cloud.fullness_text(scene.cloud), recorded_cloud.spare(scene.cloud), *[recorded_cloud.SAMPLE] * (self.size.height < 22)         # What is assumed must stay.
            facts = '\n'.join(line for line in facts.split('\n') if line not in less)
        title, facts, many, room = Text(title, f'bold {c["text"]}'), Text(facts, c['muted']), self.workloads() if self.key else (), self.room()
        if len(many) > 1:
            which = f'   {"day" if scene.day else "workload"} {many.index(self.key[0] if scene.day else self.key[:2]) + 1} of {len(many)}'
            (title if len(facts.plain.splitlines()[-1] + which) > room >= len(title.plain + which) else facts).append(which, f'not bold {c["muted"]}')
        facts = self.with_assumed(facts, room)
        self.query_one('#w-title').update(title)
        self.query_one('#w-text').update(facts)
        self.above = sum(len(text.wrap(self.app.console, room)) for text in (title, facts))        # The lines that these two will have.
        if scene.day:
            if moved:
                lattice.show_servers(servers(scene, self.key)) if scene.cloud else lattice.show_day(scene.day.rows[self.key], scene.day.horizon)
            self.legend()
        elif scene.cases:
            case = scene.cases[self.key]
            if moved:
                names = case.resources()
                lattice.show(case.placement(names[self.resource % len(names)]), 'move' if self.shown in (None, self.key[:2]) else 'fall')
                self.shown = self.key[:2]
            self.legend()
        self.draw_side(c)
        more = [('m', 'measure', 'resource'), ('e', 'details', 'evidence')][0 if scene.cases and lattice.display and next(iter(scene.cases.values())).inputs else 1:]
        self.query_one(Keys).set(*[('←→', 'planner' if scene.day else 'algorithm', 'turn(1)')] if len(self.around()) > 1 else (), *[('↑↓', 'day' if scene.day else 'workload', 'workload(1)')] if len(self.workloads()) > 1 else (),
                                 *more[::-1 if self.has_class('slim') else 1], ('v', 'check again', 'validate'),
                                 *[('o', 'report', 'report')] if scene.profile in ('scenario', 'dynamic') else (), *[('x', 'export', 'export')] if scene.profile == 'scenario' else (),
                                 ('a', 'again', 'again'), ('?', 'keys', 'app.help'), ('esc', 'back', 'back'))

    @contained
    def draw_words(self, c):
        """The answer of a tuning run. It has no single placement that could be shown."""
        (_, (title, why)), *more = tuning_text.blocks(self.scene.words)
        self.query_one('#w-side').display = self.query_one(Lattice).display = self.query_one('#w-caption').display = False
        over = self.query_one('#w-over')
        over.display = True
        self.query_one('#w-title').update(Text(title, f'bold {c["text"]}'))
        self.query_one('#w-text').update(Text(why, c['muted']))
        parts = [Text.assemble((text, 'bold' if warning else c['muted'])) for text, warning in assumed_in(self.scene)]
        for heading, texts in more:
            parts += [Text(heading, f'bold {c["text"]}'), *(Text(text, c['high'] if text == self.scene.words['command'] else c['text']) for text in texts), Text('')]
        self.query_one('#w-over-text').update(Text('\n').join(parts))
        self.words_keys()
        self.call_after_refresh(self.words_keys)        # Only then it is known if all of it fits.

    @contained
    def words_keys(self):
        self.query_one(Keys).set(*[('↑↓', 'scroll', 'workload(1)')] if self.query_one('#w-over').max_scroll_y else (), ('e', 'details', 'evidence'), ('v', 'check again', 'validate'),
                                 ('o', 'report', 'report'), ('a', 'again', 'again'), ('?', 'keys', 'app.help'), ('esc', 'back', 'back'))

    @contained
    def settle(self):
        """The words beside the picture have another height, for example because the text above has other lines now: they are written again."""
        if self.complete and self.scene and not self.scene.problem and not self.scene.words and not self.has_class('slim') and self.query_one('#w-side').size.height != self.high:
            self.draw_side(self.app.colours)

    def with_assumed(self, facts, room):
        """What the numbers assume stands directly below them. In fewer words, where all of them would take the place of the picture; never less than that."""
        c = self.app.colours
        high = sum(len(Text(text).wrap(self.app.console, room)) for text, _ in assumed_in(self.scene))
        said = assumed_in(self.scene, self.has_class('slim') or 12 * high > self.size.height)
        return Text('\n').join([facts, *(Text(text, c['text' if warning else 'muted']) for text, warning in said)])

    def without_words(self):
        """The smallest windows leave out some words for the energy table of `recorded-cloud`: without it nobody sees that one number is calculated."""
        return bool(self.scene.cloud) and self.has_class('low') and self.room() < 60

    def room(self):
        return max(1, self.size.width)          # Without the edges of the page.

    def caption(self, *texts):
        """The first text that fits in the window: a sentence never ends in the middle."""
        c, said = self.app.colours, next((text for text in texts if len(text) <= self.room()), texts[-1])
        said = Text(said, c['muted'])
        said.highlight_words('▒', c['error'])       # As in the picture.
        self.query_one('#w-caption').update(said)

    @contained
    def legend(self):
        c, lattice, caption = self.app.colours, self.query_one(Lattice), self.query_one('#w-caption')
        light, each = self.app.theme.endswith('paper'), lattice.shared() if lattice.size.width else 1
        if self.scene.cloud:
            self.caption(*recorded_cloud.captions())         # What the lines are is said in the picture.
            return
        if self.scene.day:
            first = 'Each line is a host, lit while VMs are on it' if each == 1 else f'Each line is {each} hosts, lit while VMs are on one'
            self.caption(f'{first}: the {"darker" if light else "brighter"}, the more cores.', first + '.')
            return
        case, host = self.scene.cases[self.key], lattice.marked
        if host is not None and host < len(case.hosts):
            here = case.on_host(host)
            room = max(1, (self.size.width - 8) // 8)
            caption.update(Text.assemble((case.host(host), c['text']), ('\n' + ', '.join(here[:room]) + (f' and {len(here) - room:,} more' if len(here) > room else ''), c['muted']), no_wrap=True, overflow='ellipsis'))
            return
        names = case.resources()
        name = names[self.resource % len(names)]
        found = towers(case.placement(name).capacity, *lattice.size)
        if case.worst and not self.resource % len(names):
            said, red = f'{missing_sign(c)} {OVER}', '!' if c['grey'] else 'red'
            self.caption(*((f'Each tile is a host, the {red} ones are overloaded.' if each == 1 else f'Each tile is {each} hosts. In a {red} one at least one is overloaded.',) if found is None else (f'Blocks are VMs, as tall as the CPU that they use. {said}', f'Blocks are VMs. {said}', said)))
            return
        if lattice.size.width and found is None:
            (fuller, off), what = ('darker', 'palest') if light else ('brighter', 'dark'), 'a host' if each == 1 else f'{each} hosts'
            self.caption(f'Each tile is {what}: the {fuller}, the fuller. The {off} ones are off.', f'A tile is {what}: {fuller} is fuller, {off} is off.')
            return
        scarce = not self.resource % len(names) and not self.scene.crowded and self.size.width >= 100
        off = 'pale' if light else 'dark'
        warm = f' {off.capitalize()} is off.' if case.load else f' Warm is power, {off} is off.'
        if name == 'cores' and case.overcommitted() and apart(found):
            self.caption(*(f'Blocks are VMs, as tall as their cores{which}. {BEYOND}{more}' for which, more in ((', the scarcest here' * scarce, warm), (', the scarcest here' * scarce, ''), ('', ''))), f'Blocks are VMs. {BEYOND}', BEYOND)
            return
        first = [f'Blocks are VMs, as tall as their {name}{", the scarcest here" if scarce else ""}.'] if case.inputs else ['Blocks are VMs. Their sizes are not recorded here.', 'Blocks are VMs, their sizes unknown.']
        self.caption(*(text + warm for text in first), *first)

    def on_lattice_looked(self, event):
        """The mouse is on another host, or the picture has another size."""
        if self.scene and self.key and not self.problem and not self.failed:
            self.legend()

    def draw_side(self, c):
        """The numbers and the words that belong to them. What the result means is never cut: before that it is said in fewer words, then the air goes, then the picture, then rows of other algorithms."""
        scene, side, slim = self.scene, self.query_one('#w-side'), self.has_class('slim')
        side.display, self.query_one('#w-side-title').display = True, False
        width, high = max(20, side.size.width or 36), side.size.height
        self.high = high
        title, rows, lost, warned = comparison(scene, self.key)
        picked, there = chosen(scene, self.key), bool(scene.cases or scene.day)
        case = scene.cases.get(self.key) if scene.cases else None
        crowd, rest = case and case.load and overloaded(case), 0
        if crowd:                       # The other algorithms are one key away, and the text above names the best of them.
            title, rows, lost, warned = *crowd, [], []
            rows, rest = (rows[:FEW], len(rows[FEW:])) if slim else (rows, 0)
        tight = crowd or len(rows) > 5 or self.has_class('low') or slim or high and 3 * len(rows) + 7 > high
        wide, spare = (19, 2) if scene.cloud else (17, 0)               # The steps of a run with real VMs have longer names than the planners.
        room = width - 9 - wide - (11 if width > 60 else 0) if tight else width - 2          # Next to the picture there is no room for a thin bar and its number.
        bars = [[Text.assemble((f' {both_ends(name, 16):<17}', c['text']), load_bar(percent, rows[0][1], room, c), (f'{percent:>6,} %', f'bold {c["error"]}' if percent > 100 else c['muted']))] for name, percent in rows] if crowd else []
        for (name, _, amount, more, note), size in zip([] if crowd else rows, lengths([row[1] for row in rows], room, 2 if tight else 8)):
            tone = c['text'] if name == picked else c['muted']
            mark = ('▌' if name == picked else ' ', c['high'])
            if tight:
                bars.append([Text.assemble(mark, (f'{called(name):<{wide}}', tone), bar(size, room, c, name == picked, thin=True), ((f'{amount:>11}' if width > 60 else '') + f'{more:>8}', tone))])
            else:
                bars.append([Text.assemble(mark, (f'{called(name):<{width - 21 + spare}}', f'bold {tone}' if name == picked else tone), (f'{amount:>{11 - spare // 2}}', c['warm'] if name == picked else tone), (f'{more:>{8 - spare // 2}}', tone)),
                             Text.assemble(mark, bar(size, room, c, name == picked)), Text.assemble(mark, (note, c['muted'])), Text('', end='gap')])
        cut = Text(f' {rest:,} more: see the details', c['muted'])
        without = [cut] * bool(rest) + [Text(line, c['muted']) for name, why in lost for line in textwrap.wrap(f'{called(name)}: {why}', width - 1, initial_indent=' ', subsequent_indent='   ')]
        warning = [Text(line, c['text']) for line in textwrap.wrap(' '.join(warned), width - 1)]
        first, *others = checked(scene, self.key)
        proof = [Text.assemble(('✓ ', c['high']), (first, c['text'])), *(Text('  ' + line, c['muted']) for line in others)]

        head = '' if not (scene.cloud and tight and rows[0][0] == recorded_cloud.ALL_ON) else f'   {recorded_cloud.ALL_ON}: {recorded_cloud.CALCULATED}' if width > 60 else f'\n {recorded_cloud.ALL_ON}: calculated'

        def said(key, short):
            return textwrap.wrap(method(scene, key, short), width - 1) if key and not (slim and key[-1] == GIVEN or self.without_words()) else []

        def lines(short, proofs, air):
            space = [Text('')] if air else []
            words = [Text(line, c['text']) for line in said(self.key, short)]
            if slim:            # The picture keeps its size from one algorithm to the next.
                words += [Text('')] * (max(len(said(key, short)) for key in self.around()) - len(words)) if self.key else []
            return [*(Text(line, c['muted']) for line in (title + head).split('\n')), *space, *(line for lines_ in bars for line in lines_), *without, *warning, *(space if tight else []), *words, *space, *proof[:proofs]]

        if slim:
            body, low = self.query_one('#w-body'), self.has_class('low')
            whole = self.query_one(Keys).region.y - self.query_one('#w-title').region.y - self.above
            for short, proofs, picture, air in [way for way in (*[(False, 3, 8, 1), (True, 1, 8, 1)] * bool(scene.cloud), (False, 3, 5, 1), *[(True, 1, 5, 1)] * bool(scene.cpu), (True, 3, 3, 1), (True, 1, 2, 1), (True, 3, 0, 1), (True, 1, 0, 1), (True, 1, 0, 0)) if (there or not way[2]) and not (scene.cloud and 0 < way[2] < 8)]:
                text, high = lines(short, proofs, False), whole - air - picture - (1 if low else 4) * bool(picture)
                if len(text) <= high:
                    break
            while len(text) > high and (gaps := [index for index, line in enumerate(text) if not line.plain]):         # The words of another algorithm have no right to a place before a bar.
                del text[gaps[-1]]
            there, body.styles.margin = bool(picture), (air, 0, 0, 0)
            side.styles.margin, side.styles.max_height = (0, 0, 0 if low or not picture else 1, 0), len(text)
        else:
            for short, proofs, dense in (False, 3, False), (True, 3, False), (True, 3, True), (True, 1, True):
                text = lines(short, proofs, True)
                gaps = [index for index, line in enumerate(text) if line.end == 'gap']         # Air goes before words, and between the bars all of it or none.
                if len(text) > high:
                    text = [line for index, line in enumerate(text) if index not in gaps[:-1]]
                while dense and len(text) > high and (gaps := [index for index, line in enumerate(text) if not line.plain]):
                    del text[gaps[-1]]
                if len(text) <= high:
                    break
            side.styles.margin, side.styles.max_height = 0, None
        self.query_one(Lattice).display = there
        self.query_one('#w-caption').display = there
        if high > 0 and len(text) > high and len(without) > 2:
            text = [line for line in text if line not in without[1:]]
            text[text.index(without[0])] = Text(f' {len(lost)} did not {"end the same way" if scene.day else "place all of it"}: see the details', c['muted'])
        if high > 0 and len(text) > high and tight:
            text = [line for line in text if line is not cut]
            over = [line for (line,), row in zip(bars, rows) if row[0] != picked][-(len(text) - high) - 1:]
            text = [line for line in text if not any(line is other for other in over[1:])]
            text = [Text(f' {len(over) + rest:,} more: see the details', c['muted']) if over and line is over[0] else line for line in text]
        if slim and bars and not any(line is row for line in text[:max(0, high)] for row, *_ in bars):        # A heading without a row says nothing.
            side.display = False
        self.query_one('#w-side-text').update(Text('\n').join(text))

    def around(self):
        """The cases with the same VMs."""
        if self.scene.day:
            return [(self.key[0], name) for name in self.scene.day.names]
        place = {name: number for number, (name, *_) in enumerate(self.scene.fair(self.key[0]).rows if self.key else ())}
        return sorted((key for key in self.scene.cases if key[:2] == self.key[:2]), key=lambda key: place.get(key[2], -1))       # As the bars stand.

    def workloads(self):
        if self.scene.day:
            return list(range(self.scene.day.replications))
        return list(dict.fromkeys(key[:2] for key in self.scene.cases))

    def ready(self):
        return self.scene and self.key is not None

    @contained
    def action_turn(self, by):
        if self.ready():
            keys = self.around()
            self.key = keys[(keys.index(self.key) + by) % len(keys)]
            self.draw()

    @contained
    def action_workload(self, by):
        if self.problem or self.scene and self.scene.words:
            self.query_one('#w-over').scroll_relative(y=by, animate=False)
        elif self.ready() and len(self.workloads()) > 1:
            many = self.workloads()
            if self.scene.day:
                self.key = many[(self.key[0] + by) % len(many)], self.key[1]
            else:
                there = many[(many.index(self.key[:2]) + by) % len(many)]
                same = (*there, self.key[2])
                self.key = same if same in self.scene.cases else next(key for key in self.scene.cases if key[:2] == there)
            self.draw()

    def action_page(self, by):
        over = self.query_one('#w-over')
        over.scroll_relative(y=by * max(1, over.size.height - 1), animate=False)

    @contained
    def action_resource(self):
        if self.ready() and self.scene.cases:
            self.resource += 1
            self.draw()

    @contained
    def action_host(self, by):
        if self.ready() and self.scene.cases and self.query_one(Lattice).display:
            count, lattice = len(self.scene.cases[self.key].hosts), self.query_one(Lattice)
            lattice.look((lattice.marked + by) % count if lattice.marked is not None else 0 if by > 0 else count - 1)

    def action_log(self):
        folder = self.following.folder if self.following else self.data and Path(self.data['output_directory'])
        if folder:
            self.app.push_screen(Log('Log', lambda: (runs.log(data)[1] if (data := runs.read(folder)) else None) or folder/'console.log', live=self.live))

    def adjustable(self):
        """The path of a file whose problem a field of the settings can solve."""
        if not self.data and self.problem and '--config' in self.arguments and any(FIELDS[name][1] in self.problem.message for name in CHANGES):
            return Path(self.arguments[self.arguments.index('--config') + 1])

    def action_evidence(self):
        if path := self.adjustable():
            self.app.adjust_file(path)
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
        except (runs.Failure, *DAMAGED) as error:
            self.app.notify(clean(error), severity='error')
        else:
            self.app.say(f'Written: {target}')

    def action_report(self):
        if self.ready() and self.scene.profile in ('scenario', 'dynamic') or self.scene and self.scene.words:
            self.app.make_report(self.scene.folder)
