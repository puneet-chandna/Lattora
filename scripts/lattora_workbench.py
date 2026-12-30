"""The workbench: a home screen, the choice of an experiment, a run while it works, and its result as a picture.

The screens lie on top of CloudSimApp. That application keeps what must not change: the worker process, its protocol, the setup, every
option of the frozen form and the raw evidence. Its own view is one key away (F2 to F5).
"""
import asyncio
import json
import os
from pathlib import Path
import sys

from textual import work
from textual.binding import Binding
from textual.theme import Theme

import cloudsim
from cloudsim_tui import CloudSimApp, clean
from lattora_cases import waiting
from lattora_names import TITLES, titled
from lattora_json import Failure, failure, parsed
from lattora_pages import Home, New, Page, Pick, Reading, Runs
from lattora_palette import COLOURS, fit, mix
import lattora_picture as picture
from lattora_run_page import Run
from lattora_run_text import plan
import lattora_runs as runs
import lattora_splash as splash
from lattora_widgets import Ask, Drawn


class Workbench(CloudSimApp):
    CSS = CloudSimApp.CSS + '''
    Page { background: $background; padding: 1 3 0 3; layout: vertical; }
    Page Static { height: auto; }
    Page Keys { dock: bottom; height: 2; margin: 0 0 0 0; padding: 0; }
    Page.low { padding: 0 2; } Page.low Keys { height: 1; }
    .top { height: 1; margin-bottom: 1; }
    .where { width: 1fr; } .state { width: auto; }
    #w-hero { height: 3; margin-bottom: 1; } #w-mark { width: 1fr; height: 3; }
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
    Page.low #w-caption { margin-top: 0; height: 1; } Page.low #w-progress { margin: 0; } Home.low #w-caption { margin: 0 0 1 0; }
    Ask { align: center middle; background: $background 60%; }
    Ask > Vertical { width: 90%; max-width: 62; height: auto; padding: 1 3; background: $surface; }
    Ask Static { height: auto; } .ask-title { text-style: bold; } .ask-text { color: $text-muted; margin: 1 0; }
    Ask Horizontal { height: 1; align-horizontal: right; } Ask Button { height: 1; min-width: 10; margin-left: 2; padding: 0 2; background: $panel; } Ask Input { margin-bottom: 1; background: $background; }
    Ask Button:focus { background: $primary; color: $background; text-style: bold; } Ask Button.-error { color: $error; } Ask Button.-error:focus { background: $error; color: $background; }
    #w-paper { height: 1fr; margin-bottom: 1; scrollbar-size-vertical: 1; scrollbar-background: $background; scrollbar-color: $panel; }
    Toast { background: $surface; }
    '''
    BINDINGS = [Binding('ctrl+n', 'new', 'New run'), Binding('f2', 'new', 'New run', show=False), Binding('f3', 'runs', 'Runs', show=False), Binding('f4', "forms('tools')", show=False), Binding('f5', "forms('setup')", show=False),
                Binding('escape', 'leave_forms', 'Back', show=False)]

    def __init__(self, output_parent=None):
        super().__init__(output_parent)
        self.palettes, self.few_colours = {}, self.console.color_system in ('256', 'standard')
        for name, c in COLOURS.items():
            c = {key: fit(value) for key, value in c.items()} if self.few_colours else c
            self.register_theme(Theme(name=name, primary=c['high'], secondary=c['muted'], accent=c['high'], foreground=c['text'], background=c['ground'],
                                      surface=c['raised'], panel=c['panel'], success=c['high'], warning=c['warm'], error=c['error'],
                                      dark=name != 'cloudsim-paper', variables={'text-muted': c['muted']}))
        chosen = self.preferences.get('theme')
        self.theme = chosen if chosen in COLOURS else 'cloudsim'
        self.motion = os.environ.get('LATTORA_MOTION', '').lower() not in ('off', '0', 'no') and self.animation_level != 'none'
        self.running_profile, self.checked, self.saying, self.silence, self.came_from, self.not_ready = None, None, None, None, None, None

    def get_driver_class(self):
        driver = super().get_driver_class()
        return splash.continued(driver) if splash.shown else driver

    def on_mount(self):
        self.push_screen(Home())

    @property
    def colours(self):
        if self.theme not in self.palettes:
            c = COLOURS.get(self.theme, COLOURS['cloudsim'])
            c = {**c, 'faint': mix(c['ground'], c['warm'], .45)}
            if self.few_colours:
                light = self.theme == 'cloudsim-paper'
                c = {name: fit(colour) for name, colour in c.items()} | dict(low='#87d7af' if light else '#5faf87', high='#005f5f' if light else '#87d7af', faint='#d7af87' if light else '#87875f')
            self.palettes[self.theme] = c
        return self.palettes[self.theme]

    # Where the user is

    def go_home(self):
        while len(self.screen_stack) > 2:
            self.pop_screen()
        if len(self.screen_stack) == 1:
            self.push_screen(Home())

    def go_back(self):
        if len(self.screen_stack) > 2:
            self.pop_screen()

    def open_page(self, page):
        self.go_home()
        self.push_screen(page)

    def action_new(self): self.open_page(New())
    def action_runs(self): self.open_page(Runs())

    def action_leave_forms(self):
        if len(self.screen_stack) == 1:
            self.go_home()
            if self.came_from:
                self.open_run(self.came_from)
            self.came_from = None

    def action_forms(self, tab):
        """The forms of the present application."""
        while len(self.screen_stack) > 1:
            self.pop_screen()
        self.action_tab(tab)

    def open_run(self, folder):
        if data := runs.read(Path(folder)):
            self.push_screen(Run(data, titled(data)))

    def say(self, text, tone='high', seconds=8):
        """A short message in the top line. It covers nothing."""
        self.saying = text, tone
        self.settled(checked=False)
        if self.silence:
            self.silence.stop()
        self.silence = self.set_timer(seconds, self.quiet) if seconds else None

    def quiet(self):
        self.saying = None
        self.settled(checked=False)

    def state_line(self):
        if self.saying:
            return self.saying
        if self.checked is None:
            return 'checking this computer', 'muted'
        return (self.context.version, 'muted') if self.ready else ('setup needs attention, press F5', 'warm')

    def action_next_theme(self):
        names = list(COLOURS)
        self.theme = names[(names.index(self.theme) + 1) % len(names)]
        self.query_one('#theme').value = self.theme
        for page in self.screen_stack:
            if isinstance(page, Page):
                page.refresh_top()
                for widget in page.query(Drawn):
                    widget.refresh()
                if isinstance(page, Run):
                    page.redraw()
                elif isinstance(page, Home) and page.scene:
                    page.show_case()
                elif isinstance(page, Pick) and page.query_one('#w-list').value is not None:
                    page.preview(page.query_one('#w-list').value)

    def action_help(self):
        self.push_screen(Reading('Keys',
            'Everywhere\n  n    a new run\n  r    all runs\n  t    the next theme\n  ?    this page\n  q    quit\n  esc  back\n\n'
            'In a result\n  ← →  the next algorithm: the VMs move to where it put them\n  ↑ ↓  the next workload\n  , .  one host after another, or point at it\n'
            '  m    the height of a block: network, cores, memory or disk\n  e    all numbers, checks and files\n  v    check the run again\n  o    write a report\n  x    write the placement to a CSV file\n  a    run it again\n\n'
            'While a run works\n  ctrl+c  stop it, after a question\n  esc     go back; the run goes on\n\n'
            'Forms with every option\n  F4   build, check and test\n  F5   setup, Java and settings\n  e    in "New run": the settings of an experiment\n\n'
            'LATTORA_MOTION=off shows every picture without movement. In a shell, \n"lattora --help" lists all commands.'))

    # Starting

    def preset_arguments(self, profile, preset):
        arguments = ['--profile', profile, '--heap-mib', str(self.preferences.get('heap_mib', 1024)), '--output-dir', str(self.output_parent), '--plain']
        return arguments + (['--preset', preset] if preset else []) + ([] if profile == 'dynamic' else ['--workers', 'auto'])

    def start_preset(self, profile, preset):
        arguments = self.preset_arguments(profile, preset)
        title = TITLES[preset or profile]
        if profile == 'research' or preset in ('large', 'xlarge'):
            self.push_screen(Ask(title, 'This is a big run. It can take hours, keeps all processors busy and needs much disk space. You can stop it at any time.', 'Start'),
                             lambda yes: yes and self.start_arguments(arguments, title))
        else:
            self.start_arguments(arguments, title)

    def start_arguments(self, arguments, title):
        if self.busy and self.running_profile:
            self.say('Another run still works. It is the first one under "Recent".', 'warm')
            return
        try:
            options = parsed(cloudsim.parse_args, arguments)
        except (Failure, ValueError, OSError) as error:
            page = Run(None, title)
            page.arguments = arguments
            self.go_home()
            self.push_screen(page)
            page.fail(failure(error))
            return
        if self.checked is not None and not self.ready:
            self.check_readiness()      # Memory may be free by now.
        resolved = options.scenario_options.resolved if options.profile == 'scenario' else options.dynamic_options.resolved if options.profile == 'dynamic' else None
        hosts = waiting(resolved) if resolved else picture.Placement([1] * options.hosts, [], None) if options.profile == 'stress' else None
        page = Run(None, title, hosts, plan(options, resolved))
        page.arguments = arguments
        self.go_home()
        self.push_screen(page)
        self.last_args, self.last_action, self.running_profile = arguments, 'profile', options.profile
        self.when_checked(arguments)

    def when_checked(self, arguments):
        """A run can be chosen while this computer is still being checked. It starts right after that."""
        if self.checked is None:
            self.set_timer(.05, lambda: self.when_checked(arguments))
        elif self.ready:
            CloudSimApp.begin(self, arguments)
        else:
            self.running_profile = None
            self.finish_run({'error': self.not_ready or 'This computer is not ready.'})

    def begin(self, arguments):
        self.running_profile = arguments[arguments.index('--profile') + 1] if '--profile' in arguments else None
        self.go_home()
        self.push_screen(Run(None, TITLES.get(arguments[arguments.index('--preset') + 1], '') if '--preset' in arguments else self.running_profile or arguments[0].strip('-').title()))
        super().begin(arguments)

    def action_own(self, profile='own', preset=''):
        def start(path):
            if not path:
                return
            path = Path(path).expanduser()
            try:
                chosen = 'dynamic' if 'replanners' in json.loads(path.read_text(encoding='utf-8')) else 'scenario'
            except (OSError, ValueError, TypeError):
                chosen = 'scenario'         # Its reader says what is wrong.
            self.start_arguments([*self.preset_arguments(chosen, ''), '--config', str(path)], path.stem)
        text = 'Give the path of a JSON file with hosts, VMs and algorithms.'
        if preset:
            text += f' To change this example, first save it: lattora config new {profile} --preset {preset} --output my-datacenter.json'
        self.push_screen(Ask('Your own VMs and hosts', text, 'Start', field='/path/to/my-datacenter.json'), start)

    def adjust(self, profile, preset):
        self.action_forms('run')
        self.query_one('#flow').current = 'configure'
        self.query_one('#profile').value = profile
        if preset:
            self.call_later(lambda: setattr(self.query_one('#preset'), 'value', preset))
        self.query_one('#profile').focus()

    def action_cancel(self):
        page = self.screen
        text = 'What it has written so far is kept, but it gives no result.'
        if isinstance(page, Run) and page.live and page.data:       # A run that another terminal or "lattora start" began.
            self.push_screen(Ask('Stop this run?', text, 'Stop the run', 'Keep going', danger=True), lambda yes: yes and self.stop_run(page.data))
        elif self.busy and self.process and self.running_profile:
            self.push_screen(Ask('Stop this run?', text, 'Stop the run', 'Keep going', danger=True),
                             lambda yes: self.process.send_signal(2) if yes and self.process and self.process.returncode is None else None)
        elif not self.running_profile and self.busy and self.process and not isinstance(page, Page):
            super().action_cancel()         # A build or a setup in the forms.
        elif isinstance(page, Home):
            self.action_quit_requested()
        else:
            self.say('Nothing to stop here. q leaves Lattora', 'muted')

    @work(exclusive=True, group='report')
    async def stop_run(self, data):
        code, said = await self.command('cancel', data['output_directory'])
        if code:
            self.notify(said, severity='error')

    async def command(self, *arguments):
        """(exit code, last line) of a lattora command."""
        process = await asyncio.create_subprocess_exec(sys.executable, '-B', str(cloudsim.ROOT/'scripts/lattora.py'), *arguments,
                                                       stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        said = (await process.communicate())[0].decode('utf-8', 'replace').strip().splitlines()
        return process.returncode, clean(said[-1] if said else 'The command ended without a reason.')

    # What the worker says

    def record_result(self, metadata):
        if metadata.get('action') == 'check':
            self.not_ready = metadata.get('error')
        super().record_result(metadata)

    def check_readiness(self):
        self.checked = None
        super().check_readiness()

    def set_busy(self, busy):
        super().set_busy(busy)
        if not busy:
            self.call_later(self.settled)

    def settled(self, checked=True):
        if checked and self.checked is None:
            self.checked = True
        for page in self.screen_stack:
            if isinstance(page, Page):
                page.refresh_top()

    def show_result(self, metadata, recorded=False):
        super().show_result(metadata, recorded)
        if not recorded:
            self.finish_run(metadata)
            self.running_profile = None

    def finish_run(self, metadata):
        if metadata.get('action') == 'validate':
            passed = metadata.get('exit_code') == 0
            self.say('The second program came to the same result' if passed else 'The check failed. The details are in the setup and run forms, F2', 'high' if passed else 'error')
            return
        page = next((page for page in self.screen_stack if isinstance(page, Run) and page.live and page.data is None), None)
        if page is None:
            return
        folder = metadata.get('output_directory')
        data = runs.read(Path(folder)) if folder else None
        if data:
            page.finish(data)
        else:
            page.fail(runs.problem({'exit_code': 1, 'error': 'The program that runs experiments ended without a reason.', **metadata, 'state': 'failed'}))

    # What can be done with a run

    def evidence(self, data):
        while len(self.screen_stack) > 1:
            self.pop_screen()
        self.action_tab('run')
        CloudSimApp.show_result(self, data, recorded=True)
        self.came_from = data['output_directory']
        self.query_one('#edit').focus()

    def validate(self, data):
        """The second program reads the files again; the result stays on the screen."""
        if not data or self.busy or not self.ready:
            return
        self.say('Checking this run again…', 'muted', 0)
        self.last_args, self.last_action = ['--validate', data['output_directory'], '--plain', '--output-dir', str(self.output_parent)], 'validate'
        CloudSimApp.begin(self, self.last_args)

    def again(self, data):
        again, why = runs.repeat(data)
        if again is None:
            self.notify(why, severity='warning')
            return
        arguments = [argument for argument in data.get('arguments') or [] if argument != '--plain']
        self.start_arguments(['--profile', data['profile'], *arguments, '--plain'], titled(data))

    @work(exclusive=True, group='report')
    async def make_report(self, folder):
        target = Path.cwd()/f'report-{folder.name}'
        self.say('Writing the report…', 'muted', 0)
        code, said = await self.command('report', str(folder), '--output', str(target))
        if code:
            self.quiet()
            self.notify(said, severity='error')
        else:
            self.say(f'Written: {target.name}/report.html', seconds=12)


def run():
    if os.environ.get('TERM', 'dumb') in ('', 'dumb'):
        print('A capable terminal is required. Use "lattora run --help" without one.', file=sys.stderr)
        return 2
    return Workbench().run() or 0
