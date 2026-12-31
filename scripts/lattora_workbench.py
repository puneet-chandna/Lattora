"""The app: a home screen, the choice of an experiment, a run while it works, and its result as a picture."""
import asyncio
from contextlib import contextmanager, suppress
import fcntl
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from unicodedata import category

from rich.cells import cell_len
from rich.color import Color
from rich.console import COLOR_SYSTEMS
from rich.segment import Segment
from rich.style import Style
from textual import work
from textual.app import App
from textual.binding import Binding
from textual.drivers.linux_driver import LinuxDriver
from textual.filter import LineFilter
from textual.theme import Theme

import cloudsim
import lattora_ask
import lattora_commands as commands
import lattora_context as context
from lattora_cases import waiting
from lattora_computer import Computer
from lattora_details import Details
import lattora_install as install
from lattora_jobs import Jobs, ask_to_stop, cancel, clean, launch, prepare
from lattora_json import Failure, failure, parsed
from lattora_names import TITLES, titled
from lattora_page import Job, Page, Reading
from lattora_pages import Home, New, Runs
from lattora_palette import COLOURS, SYSTEMS, abilities, few_signs, halves, mix, number, plain, theme_for
import lattora_picture as picture
from lattora_run_page import Run
from lattora_run_text import plan, trouble
import lattora_runs as runs
from lattora_settings import Settings
import lattora_splash as splash
from lattora_widgets import Ask, Drawn
from run_validation import campaign_selection_error


@contextmanager
def alone(folder):
    """One app after the other. A file system without locks gives no protection, but it does not stop the app."""
    place = os.open(folder, os.O_RDONLY)
    try:
        with suppress(OSError):
            fcntl.flock(place, fcntl.LOCK_EX)
        yield
    finally:
        os.close(place)


def harmless(text):
    """The same text, as wide as before, without characters that a terminal obeys or that turn the direction of a line."""
    return ''.join(character if category(character)[0] != 'C' else ' ' * cell_len(character) for character in text)


class Terminal(LineFilter):
    """The last look at every line: a terminal with few colours or without UTF-8 gets what it can show, and none gets a control character from a name or a path."""
    def __init__(self, app, depth, signs=None):
        super().__init__()
        self.app, self.depth, self.signs, self.styles = app, depth, signs, {}       # `signs` puts others in the place of those that the terminal does not have.

    def style(self, style):
        theme = self.app.theme
        if (style, theme) not in self.styles:
            seen = lambda colour: colour and Color.from_ansi(number(colour.get_truecolor().hex, self.depth, theme))
            self.styles[style, theme] = style + Style.from_color(seen(style.color), seen(style.bgcolor))
        return self.styles[style, theme]

    def apply(self, segments, background):
        segments = [Segment(text if control or text.isprintable() else harmless(text), style, control) for text, style, control in segments]
        if not self.signs and self.depth == 24:
            return segments
        return [Segment(self.signs(text) if self.signs else text, self.style(style) if style and self.depth < 24 else style, control) for text, style, control in segments]


class Workbench(Jobs, App):
    TITLE = 'Lattora'
    ENABLE_COMMAND_PALETTE = False
    CSS = '''
    Page { background: $background; padding: 1 3 0 3; layout: vertical; overflow: hidden; }     /* Its parts scroll. A bar for the whole page would take the room that keeps it there. */
    Page Static { height: auto; }
    Page Keys { dock: bottom; height: 2; margin: 0 0 0 0; padding: 0; }
    Page.low { padding: 0 2; } Page.low Keys { height: 1; }
    .top { height: 1; margin-bottom: 1; }
    .where { width: 1fr; } .state { width: auto; }
    #w-hero { height: 4; margin-bottom: 1; } #w-mark { width: 1fr; height: 4; }
    Home Lattice { height: 1fr; min-height: 5; }
    #w-caption { margin-top: 1; height: 2; }
    Home #w-caption { height: 1; margin: 1 0; }
    #w-choices { height: 6; margin-bottom: 1; } .column { width: 1fr; } #w-recent-column { padding-left: 4; }
    .heading { margin: 0; text-style: none; color: $text-muted; }
    Choices { height: 1fr; }
    #w-pick { height: 1fr; margin-bottom: 1; } #w-list { width: 46; height: 1fr; } #w-preview { width: 1fr; padding-left: 4; }
    Page.slim #w-list { width: 1fr; } Page.slim #w-preview { width: 1fr; padding-left: 2; }
    #w-preview #w-lattice { height: 1fr; margin: 1 0; } #w-facts { height: auto; margin-top: 1; }
    #w-body { height: 1fr; margin-top: 1; } #w-body #w-lattice { width: 1fr; height: 1fr; } #w-side { width: 41; padding-left: 5; height: 1fr; }
    #w-curve { height: 6; margin: 1 0; } #w-progress { height: 1; margin-bottom: 1; }
    Page.slim #w-body { layout: vertical; } Page.slim #w-side { width: 100%; height: auto; max-height: 11; padding: 0; margin: 0 0 1 0; } Page.slim #w-curve { height: 3; margin: 0; }
    Page.low #w-caption { margin-top: 0; height: 1; } Page.low #w-progress { margin: 0; } Home.low #w-caption { margin: 0 0 1 0; } Home.low Lattice { min-height: 3; }
    Ask { align: center middle; background: $background 60%; }
    Ask > Vertical { width: 90%; max-width: 62; height: auto; padding: 1 3; background: $surface; }
    Ask Static { height: auto; } .ask-title { text-style: bold; } .ask-text { color: $text-muted; margin: 1 0; }
    Ask Horizontal { height: 1; align-horizontal: right; } Ask Button { height: 1; min-width: 10; margin-left: 2; padding: 0 2; background: $panel; } Ask Input { margin-bottom: 1; background: $background; }
    Ask Button:focus { background: $primary; color: $background; text-style: bold; } Ask Button.-error { color: $error; } Ask Button.-error:focus { background: $error; color: $background; }
    #w-over { height: 1fr; margin-top: 0; scrollbar-size-vertical: 1; scrollbar-background: $background; scrollbar-color: $panel; }
    #w-paper { height: 1fr; margin-bottom: 1; scrollbar-size-vertical: 1; scrollbar-background: $background; scrollbar-color: $panel; }
    .row { height: 1; } .label { width: 17; } .row Input, .row Option { width: 1fr; height: 1; padding: 0; background: $surface; } .row Option { background: $background; }
    .row Input:focus { background: $panel; } Input > .input--placeholder { color: $text-muted; } Input > .input--cursor { background: $foreground; color: $background; }
    #w-form { height: auto; max-height: 14; } #w-fields { width: 41; height: auto; max-height: 14; scrollbar-size-vertical: 1; } #w-plan { width: 1fr; height: auto; padding-left: 4; }
    #w-computer { height: 1fr; margin-top: 1; } #w-computer .column { height: 1fr; } #w-facts-column { padding-left: 4; } #w-computer #w-facts { margin: 0; }
    Settings #w-form { max-height: 22; } Settings #w-lattice { height: 1fr; margin: 1 0; } Settings.low #w-lattice { margin: 0; } Settings.low #w-form { max-height: 80%; } Settings.slim #w-fields { width: 36; } Settings.slim #w-plan { padding-left: 3; } Settings.low #w-caption { margin: 0 0 1 0; } Settings #w-caption, Settings.low #w-caption { height: auto; min-height: 1; max-height: 6; }
    Toast { background: $surface; color: $foreground; }
    '''
    BINDINGS = [Binding('ctrl+n,f2', 'new', show=False), Binding('f3', 'runs', show=False), Binding('f4,f5', 'computer', show=False), Binding('f1', 'help', show=False),
                Binding('ctrl+q', 'leave', show=False), Binding('ctrl+c', 'cancel', show=False, priority=True),
                Binding('ctrl+z', 'suspend_process', show=False, priority=True)]

    def __init__(self, output_parent=None):
        super().__init__()
        self.context, self.preferences, self.unreadable = context.get_context(cloudsim.ROOT), {}, None
        if self.context.bundled and self.context.config.exists():
            try:
                self.preferences = context.load_json(self.context.config)
            except ValueError as error:
                self.unreadable = str(error)
        self.output_parent = Path(output_parent or self.context.results).resolve()
        chosen = self.preferences.get('folders')
        self.places = dict.fromkeys((self.output_parent, *(Path(place) for place in (chosen if isinstance(chosen, list) else ()) if isinstance(place, str) and os.path.isabs(place))))      # Where runs were started from here, now and before.
        self.closed = set()         # Folders that cannot be read. Each one is told once.
        self.typed, self.palettes = {}, {}
        self.saying = self.silence = None
        for name, c in COLOURS.items():
            self.register_theme(Theme(name=name, primary=c['high'], secondary=c['muted'], accent=c['high'], foreground=c['text'], background=c['ground'],
                                      surface=c['raised'], panel=c['panel'], success=c['high'], warning=c['warm'], error=c['error'],
                                      dark=name != 'cloudsim-paper', variables={'text-muted': c['muted']}))
        self.suit()
        self.motion = os.environ.get('LATTORA_MOTION', '').lower() not in ('off', '0', 'no') and self.animation_level != 'none'

    def suit(self):
        """The colours and the signs that fit the terminal, as far as it has said something about itself."""
        self.theme = theme_for(self.preferences.get('theme'), os.environ)
        depth, self.unicode = abilities(sys.__stderr__, os.environ)
        if self.no_color:
            depth = 24          # Textual has made greys then.
        else:
            self.console._color_system = COLOR_SYSTEMS[SYSTEMS[depth]]
        self.palettes = {}
        self._filters = [*(one for one in self._filters if not isinstance(one, Terminal)), Terminal(self, depth, plain if not self.unicode else halves if few_signs(os.environ) else None)]

    def heard(self, late=True):
        """The terminal has answered, perhaps when the app was there already. `lattora run` and `lattora update` do not ask, so they find it in the settings."""
        if late:
            self.suit()
            self.recolour()
        if name := lattora_ask.heard and lattora_ask.named(os.environ):
            self.remember(terminal={'name': name, 'said': lattora_ask.heard})

    def get_driver_class(self):
        driver = super().get_driver_class()
        driver = splash.attached(driver) if issubclass(driver, LinuxDriver) else driver
        return splash.continued(driver) if splash.shown else driver

    def get_default_screen(self):
        return Home()

    def on_mount(self):
        self.watch_signals()
        self.app_resume_signal.subscribe(self, lambda _: self.screen.refresh(layout=True))       # After Ctrl+Z and `fg` the terminal is empty.
        self.heard(late=False)
        self.check()
        if self.unreadable:
            self.notify(f'The settings cannot be read, so they are not used and stay as they are. {clean(self.unreadable)}', severity='warning')

    @property
    def colours(self):
        if self.theme not in self.palettes:
            c = COLOURS.get(self.theme, COLOURS['cloudsim'])
            self.palettes[self.theme] = {**c, 'faint': mix(c['ground'], c['warm'], .45), 'signs': 'halves' if self.unicode else 'colours', 'grey': self.no_color}
        return self.palettes[self.theme]

    def remember(self, folder=None, **values):
        """Settings that the next start of the app has, too. Another open app can have changed the file, so only what is new here is changed in it.
        `folder`: one more folder with runs. None is ever forgotten, because a drive can come back."""
        path = Path(os.path.realpath(self.context.config))          # A link to it stays a link, and all apps that share the file wait for the same folder.
        if not self.context.bundled or self.unreadable:
            self.preferences.update(values)
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with alone(path.parent):
                found = context.load_json(path) if path.exists() else {}
                if folder:
                    known = found.get('folders')
                    values['folders'] = list(dict.fromkeys((*(known if isinstance(known, list) else ()), str(folder))))
                self.preferences = {**found, **values}
                if self.preferences != found:
                    if path.exists() and not (path.stat().st_mode & 0o222 and os.access(path, os.W_OK)):         # It could be replaced, but somebody does not want that.
                        raise ValueError(f'{path} is read-only.')
                    install._atomic_json(path, self.preferences)
        except (OSError, ValueError) as error:
            self.preferences.update(values)
            if 'terminal' not in values:        # Nobody has set that.
                self.notify('The settings could not be saved: ' + clean(error), severity='warning')

    def hand_over(self, function, *values, **more):
        """From a thread: call this in the app, if it is still open. It can close at any moment, and then `call_from_thread` fails."""
        async def call():
            if self.is_running:
                with self._context():
                    function(*values, **more)
        loop = self._loop       # The app forgets it at its end, but it works until the last thread has ended.
        if self.is_running and loop:
            asyncio.run_coroutine_threadsafe(call(), loop).result()

    def notify(self, message, **more):
        """A message can have words of a file or a program in it, so it is never read as markup."""
        super().notify(clean(message), markup=False, **more)

    # Where the user is

    def go_home(self):
        while len(self.screen_stack) > 1:
            self.pop_screen()

    def go_back(self):
        if len(self.screen_stack) > 1:
            self.pop_screen()

    def open_page(self, page):
        self.go_home()
        self.push_screen(page)

    def action_new(self): self.open_page(New())
    def action_runs(self): self.open_page(Runs())
    def action_computer(self): self.open_page(Computer())

    def pages(self, kind=Page):
        return [page for page in self.screen_stack if isinstance(page, kind)]

    def every_run(self):
        """The runs of the library, of ./lattora-results and of every folder that was chosen here, now or before. A folder that is not there now has none."""
        found = {}
        for place in dict.fromkeys((*self.library(), *self.places)):
            try:
                found.update((data['output_directory'], data) for data in runs.every(place))
            except (OSError, ValueError) as error:
                if place not in self.closed:
                    self.closed.add(place)
                    self.hand_over(self.notify, f'The runs in {place} cannot be listed: {clean(getattr(error, "strerror", None) or error)}', severity='warning')
        return sorted(found.values(), key=lambda data: str(data.get('started_at')), reverse=True)

    @staticmethod
    def library():
        try:
            return runs.folders()
        except OSError:
            return [context.get_context().results]

    def open_run(self, folder):
        if data := runs.read(Path(folder)):
            self.push_screen(Run(data, titled(data)))
        else:
            self.say('This run is gone', 'warm')

    def say(self, text, tone='high', seconds=8):
        """A short message in the top line. It covers nothing."""
        self.saying = text, tone
        self.refresh_tops()
        if self.silence:
            self.silence.stop()
        self.silence = self.set_timer(seconds, self.quiet) if seconds else None

    def quiet(self):
        if self.silence:
            self.silence.stop()
        self.saying = self.silence = None
        self.refresh_tops()

    def refresh_tops(self):
        for page in self.pages():
            page.refresh_top()

    def state_line(self):
        if self.saying:
            return self.saying
        if self.checked is None:
            return 'checking this computer', 'muted'
        return (self.context.version, 'muted') if self.ready else ('this computer is not ready, press F5', 'warm')

    def action_next_theme(self):
        names = list(COLOURS)
        self.theme = names[(names.index(self.theme) + 1) % len(names)]
        self.remember(theme=self.theme)
        self.recolour()

    def recolour(self):
        for page in self.pages():
            page.refresh_top()
            page.redraw()
            for widget in page.query(Drawn):
                widget.refresh()

    def action_help(self):
        self.push_screen(Reading('Keys',
            'Everywhere\n  n    a new run\n  r    all runs\n  F5   this computer: Java, memory, folders, colours, checks\n  t    the next theme\n  ?    this page\n  q    quit; a run goes on\n  ctrl+z  back to the shell; fg brings it back\n  esc  back\n\n'
            'In "New run"\n  e    the settings of an experiment\n\n'
            'In a result\n  ← →  the next algorithm: the VMs move to where it put them\n  ↑ ↓  the next workload\n  , .  one host after another, or point at it\n'
            '  m    the height of a block: network, cores, CPU use, memory or disk\n  e    all numbers, checks and files\n  l    the log\n  v    check the run again\n  o    write a report\n  x    write the placement to a CSV file\n  a    run it again\n\n'
            'While a run works\n  ctrl+c  stop it, after a question\n  esc     go back; the run goes on, also when you quit\n\n'
            'LATTORA_MOTION=off shows every picture without movement. In a shell, \n"lattora --help" lists all commands.'))

    def action_leave(self):
        working = [page for page in self.pages(Run) if page.live] or [data for data in getattr(self.screen_stack[0], 'found', ()) if runs.works(data)]
        if self.job and self.job != 'check':
            self.push_screen(Ask('Stop this job and leave?', 'It works only while Lattora is open. What it checks stays as it is.', 'Stop and leave', 'Stay', danger=True), lambda yes: yes and self.exit(0))
        elif working:
            self.push_screen(Ask('Leave Lattora?', 'The run goes on without this window. You find it here again, or with "lattora status".', 'Leave', 'Stay'), lambda yes: yes and self.exit(0))
        else:
            self.exit(0)

    # Runs

    def preset_arguments(self, profile, preset):
        arguments = ['--profile', profile, '--heap-mib', str(self.preferences.get('heap_mib', 1024)), '--output-dir', str(self.output_parent)]
        return arguments + (['--preset', preset] if preset else []) + ([] if profile == 'dynamic' else ['--workers', 'auto'])

    def start_preset(self, profile, preset):
        self.start_arguments(self.preset_arguments(profile, preset), TITLES[preset or profile])

    def start_arguments(self, arguments, title):
        """Show the page of the run at once. The run itself follows, or the reason why it cannot start."""
        page = Run(None, title)
        page.arguments = arguments
        self.quiet()            # What was said is about something older.
        try:
            options = parsed(cloudsim.parse_args, arguments)
        except (Failure, ValueError, OSError) as error:
            page.fail(failure(error))
            self.open_page(page)
            return
        resolved = options.scenario_options.resolved if options.profile == 'scenario' else options.dynamic_options.resolved if options.profile == 'dynamic' else None
        page.hosts = waiting(resolved) if resolved else picture.Placement([1] * options.hosts, [], None) if options.profile == 'stress' else None
        page.plan = plan(options, resolved)
        place = options.output_dir.resolve()
        if place not in self.places:
            self.places[place] = None
        if place != self.context.results.resolve():
            self.remember(place)
        self.open_page(page)
        page.was_open = True
        self.prepare_run(page, options)

    @work(thread=True, group='start')
    def prepare_run(self, page, options, agreed=False):
        """Everything that can stop a run or needs a question comes before it writes anything."""
        try:
            reasons = [] if agreed else prepare(options)[1]
            folder = None if reasons else launch(options, page.arguments, page.order)
        except (Failure, ValueError, OSError) as error:
            self.hand_over(page.fail, failure(error))
            return
        if folder:
            self.hand_over(page.begin, folder)
        else:
            self.hand_over(self.ask_first, page, options, reasons)

    def ask_first(self, page, options, reasons):
        """The question belongs to the page of the run. Somebody who has left that page is not asked on another one, and nothing starts."""
        def answer(yes):
            if yes:
                self.prepare_run(page, options, True)
                return
            while page in self.screen_stack:
                self.pop_screen()
        if page.stopping:
            self.prepare_run(page, options, True)       # It has been answered already: this starts nothing, and says so.
        elif page in self.screen_stack:
            self.push_screen(Ask(page.place, ' '.join(reasons) + ' You can stop it at any time.', 'Start'), answer)
        else:
            self.notify(f'{page.place} was not started, because you left before its question. {" ".join(reasons)}', severity='warning', timeout=20)

    def action_own(self, profile='own', preset='', adjust=False):
        def start(path):
            if not path:
                return
            path = Path(path).expanduser()
            if adjust and self.adjust_file(path):
                return
            try:
                chosen = 'dynamic' if 'replanners' in json.loads(path.read_text(encoding='utf-8')) else 'scenario'
            except (OSError, ValueError, TypeError):
                chosen = 'scenario'         # Its reader says what is wrong.
            self.start_arguments([*self.preset_arguments(chosen, ''), '--config', str(path)], path.stem)
        text = 'Give the path of a JSON file with hosts, VMs and algorithms.'
        if preset:
            text += f' To change this example, first save it: lattora config new {profile} --preset {preset} --output my-datacenter.json'
        self.push_screen(Ask('Your own VMs and hosts', text, 'Show its settings' if adjust else 'Start', field='/path/to/my-datacenter.json'), start)

    def adjust_file(self, path):
        """The settings of a scenario of the user. Anything else, and a file that cannot be read, has none."""
        with suppress(OSError, ValueError, RecursionError):
            own = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(own, dict) and 'replanners' not in own:
                self.push_screen(Settings('scenario', '', path, own))
                return True

    def adjust(self, profile, preset):
        self.push_screen(Settings(profile, preset))

    def again(self, data):
        again, why = runs.repeat(data)
        if again is None:
            self.notify(clean(why), severity='warning')
            return
        self.start_arguments([argument for argument in shlex.split(again)[2:] if argument != '--json'], titled(data))      # Without the program and "run".

    def action_cancel(self):
        page = self.screen
        text = 'What it has written so far is kept, but it gives no result.'
        if isinstance(page, Run) and page.live:
            self.push_screen(Ask('Stop this run?', text, 'Stop the run', 'Keep going', danger=True), lambda yes: yes and page.stop())
        elif self.job and self.job != 'check' and isinstance(page, (Job, Computer)):
            self.push_screen(Ask('Stop this job?', 'It has to start again from its beginning.', 'Stop it', 'Keep going', danger=True), lambda yes: yes and self.interrupt_job())
        elif isinstance(page, Home):
            self.action_leave()
        elif isinstance(page, Page):
            self.say('Nothing to stop here. q leaves Lattora', 'muted')
        else:
            page.dismiss(None)

    def stop_run(self, data, page):
        ask_to_stop(data)
        self.follow_stop(data, page)

    @work(thread=True, group='stop')
    def follow_stop(self, data, page):
        try:
            cancel(data['output_directory'])
        except (Failure, OSError, ValueError) as error:
            self.hand_over(self.notify, clean(error), severity='error')
            self.hand_over(page.not_stopped)

    # Jobs

    def start(self, job, folder=None):
        """A job with its own page."""
        if self.job:
            self.say('One job after the other: wait for the one that works now', 'warm')
            return
        arguments = [f'--{job}', *([str(folder)] if folder else []), '--plain', '--output-dir', str(self.output_parent)]
        if job in ('build', 'test'):
            arguments += ['--heap-mib', str(self.preferences.get('heap_mib', 1024))]
        page = Job(job, lambda: self.start(job, folder))
        try:
            parsed(cloudsim.parse_args, arguments)
        except (Failure, ValueError, OSError) as error:
            problem = failure(error)
            page.finish({}, trouble(problem))
            self.push_screen(page)
            return
        self.push_screen(page)
        self.start_job(job, arguments)

    def validate(self, data):
        """The second program reads the files again. The result stays on the screen; a page comes only if it finds something."""
        reason = campaign_selection_error(data) if data else 'Nothing is selected'
        if reason or self.job:
            self.say(reason.partition('.')[0] if reason else 'One job after the other: wait for the one that works now', 'warm')
            return
        self.say('Checking this run again…', 'muted', 0)
        self.start_job('validate', ['--validate', data['output_directory'], '--plain', '--output-dir', str(self.output_parent)])

    def job_ended(self, job, result, java):
        if job == 'check':
            if java:
                self.say('This Java is used from now on' if self.ready else 'This Java does not work, so nothing has changed', 'high' if self.ready else 'warm')
                if not self.ready:
                    self.check()
            self.refresh_tops()
            for page in self.pages(Computer):
                page.redraw()
            return
        passed = result.get('exit_code') == 0 and result.get('status') == 'complete' and (job != 'validate' or result.get('validation') == 'PASS')
        found = None if passed else trouble(runs.problem({'exit_code': 1, 'error': '', **result, 'profile': None, 'state': runs.ENDED.get(result.get('status'), 'failed')}))
        page = next((page for page in self.pages(Job) if page.live), None)
        if page:
            page.finish(result, found)
        elif found:
            page = Job(job, lambda: None)
            page.finish(result, found)
            self.push_screen(page)
            self.quiet()
        else:
            self.say(Job.WORDS[job][1])
        if job == 'setup' and passed:
            self.check(cloudsim.ROOT/'.cloudsim/jdk')
        for page in self.pages(Computer):
            page.redraw()

    # What can be done with a result

    def details(self, data):
        self.push_screen(Details(data))

    @work(thread=True, exclusive=True, group='report')
    def make_report(self, folder):
        target = Path.cwd()/f'report-{folder.name}'
        self.hand_over(self.say, 'Writing the report…', 'muted', 0)
        done = subprocess.run([sys.executable, '-B', str(commands.PROGRAM), 'report', str(folder), '--output', str(target)],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if done.returncode:
            self.hand_over(self.quiet)
            self.hand_over(self.notify, clean(done.stdout.decode('utf-8', 'replace').strip().rpartition('\n')[2]) or 'The report could not be written.', severity='error')
        else:
            self.hand_over(self.say, f'Written: {target.name}/report.html', seconds=12)


def run():
    if os.environ.get('TERM', 'dumb') in ('', 'dumb'):
        print('A capable terminal is required. Use "lattora run --help" without one.', file=sys.stderr)
        return 2
    app = Workbench()
    splash.owner = app          # From here on the app itself ends when a signal comes.
    if not splash.asked:
        app.run()
    return 128 + splash.asked if splash.asked else app.return_code or 0
