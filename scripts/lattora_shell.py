"""`lattora run` in a terminal: one moving line while the run works, and then its result as a small picture with the comparison.

It has the words and the pictures of the app. A pipe, a file, --plain and --json never come here.
"""
from contextlib import suppress
import os
import re
import shutil
import signal
import sys
import time
from unicodedata import category

from rich.console import Console
from rich.style import Style
from rich.text import Text

import cloudsim
import lattora_ask
from lattora_cases import Scene
from lattora_follow import Following
from lattora_names import at_home, called, TITLES
from lattora_palette import COLOURS, EITHER, SYSTEMS, abilities, few_signs, ground, halves, mix, number, plain
import lattora_picture as picture
from lattora_screen import Terminal
from lattora_run_text import OVER, assumed_in, bar, BEYOND, checked, chosen, comparison, headline, lengths, load_bar, method, overloaded, scale, servers, trouble, trouble_text, working
import lattora_runs as runs
import lattora_terminal as terminal
import recorded_cloud
import tuning_text
import research_runner as shared

THEMES = {'dark': 'cloudsim', 'light': 'cloudsim-paper'}
WIDEST, STEP, MOST = 100, .12, 8      # `MOST`: so many overloaded hosts stand below the picture.
# The same picture with its two colours exchanged, so that the ground of the terminal is never painted.
BLOCKS = '█▀▄▌▐▘▝▖▗▛▜▙▟▚▞ '
OTHER = str.maketrans(BLOCKS, ' ▄▀▐▌▟▙▜▛▗▖▝▘▞▚█')


def in_lines(command, width):
    """A command in as few lines as have room. Each but the last ends with a backslash, so that a copy of them is still one command."""
    lines = ['']
    for part in re.split(' (?=--|run )', command):
        if lines[-1].strip() and len(lines[-1]) + len(part) + 3 > width:
            lines[-1] += ' \\'
            lines.append('  ' + part)
        else:
            lines[-1] += (' ' if lines[-1] else '') + part
    return lines


class Shell(shared.Dashboard):
    """What the runner reports goes to its log as always. The terminal gets a line that this class makes from the files of the run."""
    def __init__(self, options, out):
        super().__init__(terminal.Nowhere(), plain=True, heap_mib=options.heap_mib)
        self.out, self.options, self.now, self.last, self.lines, self.drawn_width = out, options, None, 0, [], 0
        self.woken = self.asked = self.broken = self.noted = self.closed = False
        env = lattora_ask.recalled()
        depth, self.unicode = abilities(out, env)
        self.screen = Console(file=out, highlight=False, no_color='NO_COLOR' in os.environ, color_system=SYSTEMS.get(depth, 'auto'))
        self.instead = plain if not self.unicode else halves if few_signs(env) else None       # For signs that the terminal does not have.
        theme = THEMES.get(ground(env)) or ('cloudsim' if depth < 24 else None)      # With few colours a terminal chooses the tones for its ground itself.
        c = COLOURS.get(theme)
        c = {**c, 'faint': mix(c['ground'], c['warm'], .45), 'text': None, **({'muted': c['dim']} if depth == 4 else {})} if c else EITHER
        self.fit = lambda colour: colour and (f'color({number(colour, depth, theme)})' if depth in (4, 8) else colour)
        self.true, self.c = c, {name: self.fit(colour) or 'default' for name, colour in c.items()}
        self.signs = 'halves' if self.unicode and depth else 'shades' if self.unicode else 'colours' if depth else 'letters'
        self.c['signs'] = self.signs

    @property
    def width(self):
        return min(WIDEST, max(20, shutil.get_terminal_size().columns - 1))

    def say(self, *lines):
        for line in lines:
            line = Text(line) if isinstance(line, str) else line.copy()
            # What comes from a file or a path must not reach the terminal as a command. This changes only what is shown.
            line.plain = ''.join(' ' if character != '\n' and category(character)[0] == 'C' else character for character in line.plain)
            if self.instead:
                line = Text.assemble(*((self.instead(part.text), part.style or '') for part in line.render(self.screen, end='')), style=line.style, no_wrap=line.no_wrap, overflow=line.overflow)
            self.screen.print(line, no_wrap=line.no_wrap, overflow=line.overflow, width=self.width)

    def name(self):
        """The plain name and the real one."""
        options = self.options
        resolved = getattr(getattr(options, f'{options.profile}_options', None), 'resolved', None) or {}
        real = runs.stress_name(options.preset, options.vms, options.hosts) if options.profile == 'stress' else not options.changes and options.preset or resolved.get('name') or options.profile
        ready = options.profile not in cloudsim.RUNNERS or real == options.preset
        title = ('Tuning: ' if options.profile == 'tuning' else '') + (TITLES.get(real, real) if ready else shared.sanitize(real))
        return Text.assemble(('▙ ', self.c['high']), ('Lattora', 'bold'), f'   {title}', (f'   {real}' if real != title else '', self.c['muted']), no_wrap=True, overflow='ellipsis')

    # While it works

    def render(self, stage, progress=None, pid=None, force=False, quiet=False):
        super().render(stage, progress, pid, force, quiet)
        self.poll()

    def poll(self, control=None):
        self.note()
        if self.closed or time.monotonic() - self.last < STEP:
            return
        self.last = time.monotonic()
        self.safely(self.follow)
        if self.asked:
            self.suspend()

    def safely(self, work, *values):
        """The run counts, not its picture: if the terminal has gone away, or something cannot be drawn, the log gets one line and the run goes on without a picture."""
        if self.broken:
            return
        try:
            work(*values)
            if gone := terminal.lost(self.out):
                raise gone
        except (shared.Interrupted, shared.DeadlineExceeded):
            raise
        except Exception as error:
            self.broken, self.warning = True, f'UI_WARNING: the picture of the run was given up: {shared.sanitize(error)}'
            with suppress(OSError, ValueError):
                self.clear()
                self.say('The run goes on, but its picture cannot be drawn. The result comes at the end.')
        self.note()

    def note(self):
        """The log gets the reason once, as soon as there is a log."""
        if self.broken and self.console and not self.noted:
            self.noted = True
            with suppress(OSError, ValueError):
                self.console.write(self.warning + '\n')
                self.console.flush()

    def follow(self):
        if self.now is None and self.console:
            self.now = Following(os.path.dirname(self.console.name), self.options.profile)
        if self.now:
            self.now.look()
        self.draw()

    def draw(self):
        c, width = self.c, self.width
        title, facts, share, _ = working(self.now, time.monotonic() - self.started)
        full = 0 if share is None else round(share * width)
        lines = [Text.assemble((title, 'bold'), ('   ' + '   '.join(facts), c['muted']), no_wrap=True, overflow='ellipsis'),
                 Text.assemble(('━' * full, c['high']), ('─' * (width - full), c['line'])), Text('ctrl+c stops it', c['dim'])]
        if self.woken:
            self.woken, self.lines = False, []         # After Ctrl+Z and `fg`: below what the shell wrote.
        with self.screen.capture() as drawn:
            self.say(*lines)
        # In one piece, and the cursor is there again after each picture, so a stopped run leaves the terminal in order.
        self.out.write('\x1b[?2026h\x1b[?25l' + self.above() + drawn.get() + '\x1b[?25h\x1b[?2026l')
        self.drawn_width = width
        self.lines = [line.cell_len if index != 1 else width for index, line in enumerate(lines)]
        self.out.flush()

    def above(self):
        """The way to the first of the moving lines. What was written above them stays."""
        columns = shutil.get_terminal_size().columns            # A line that no longer fits has become more rows.
        return f'\x1b[{sum(max(1, -(-min(cells, self.drawn_width) // columns)) for cells in self.lines)}F\x1b[J' if self.lines else ''

    # Ctrl+Z, as in lattora_screen: the program stops between two pictures, so that the shell does not write into half of one.
    suspend = Terminal.suspend

    def ctrl_z(self, *_):
        self.asked = True

    def hold(self):
        def woken(*_):
            self.woken = True
        signal.signal(signal.SIGCONT, woken)
        self.usual = signal.getsignal(signal.SIGTSTP)
        if self.usual != signal.SIG_IGN:                   # Somebody can have switched it off.
            signal.signal(signal.SIGTSTP, self.ctrl_z)

    def release(self):
        signal.signal(signal.SIGTSTP, self.usual)
        signal.signal(signal.SIGCONT, signal.SIG_DFL)
        if self.asked:
            signal.raise_signal(signal.SIGTSTP)

    def clear(self):
        self.out.write(('' if self.woken else self.above()) + '\x1b[0m\x1b[?25h')
        self.out.flush()
        self.lines = []

    def close(self):
        """Also after an error: whatever still can be written puts the terminal in order. The runner calls this, and `run` once more."""
        self.note()
        if not self.closed:
            self.closed = True
            with suppress(Exception):
                self.clear()

    # At the end

    def picture(self, scene, key):
        """The placement, or the day, in a few lines without the ground of the app."""
        c = {**self.true, 'signs': self.signs, 'ground': '#000000', 'ink': '#0d171b', 'text': self.true['text'] or '#000001'}
        count = len(scene.day.hosts) if scene.day else len(scene.cases[key].hosts)
        rows = min(12, max(4, count)) if scene.day else 7 if count <= 40 else 9
        if scene.day:
            canvas = picture.Canvas(self.width - 4, rows, c)
            picture.day(canvas, c, scene.day.rows[key], scene.day.horizon, gap=4)
        else:
            case, drawn = scene.cases[key], picture.Picture()
            drawn.floor = 4         # Half a row, so that nothing of the ground has to be painted.
            drawn.show(case.placement(case.resources()[0]), self.width - 4, rows, 0, False)
            canvas = drawn.draw(c, 60)
        for line in canvas.lines():
            found = Text('  ')
            for text, colour, back, bold in line:
                if self.signs in ('shades', 'letters'):
                    found.append(text)
                    continue
                if back == c['ground'] and colour == c['ground']:
                    text, colour, back = ' ' * len(text), None, None
                elif colour == c['ground'] and not text.strip(BLOCKS):
                    text, colour, back = text.translate(OTHER), back, None
                elif back == c['ground']:
                    back = None
                colour = None if colour == '#000001' else colour
                found.append(text, f'{self.fit(colour) or "default"}' + (f' on {self.fit(back)}' if back else '') + (' bold' if bold else ''))
            yield found
        if not scene.day and drawn.now.real and drawn.beside():
            yield Text('  ' + BEYOND, self.c['muted'])
        if not scene.day and case.worst and drawn.towers:
            yield Text.assemble((f'  {picture.missing_sign(self.c)}', self.c['error']), (f' {OVER}', self.c['muted']))
        if scene.day and (each := picture.day_lines(count, canvas.height, canvas.signs)[1]) > 1:
            yield Text(f'  Each line is {each} hosts.', self.c['muted'])
        if scene.day:
            hours, marks = scene.day.horizon / 3600000, ''
            for part in range(5):
                text = f'{hours * part / 4:g} h'
                marks = marks.ljust(min(round((self.width - 4) * part / 4), self.width - 4 - len(text))) + text
            yield Text('  ' + marks, self.c['muted'])

    def days(self, scene, key):
        """How many servers are in use over the days."""
        found, first = picture.servers(self.c, self.width - 2, 16 if self.width >= 100 else 14, *servers(scene, key))
        ground, tones = self.true['ground'], {**self.c, 'saving': self.c['faint']}
        found = (picture.filled(found, None, self.fit(mix(ground, self.true['warm'], .25))) if ground and self.signs == 'halves' else [[(*part, None) for part in line] for line in found])
        for line in found:
            yield Text.assemble('  ', *((text, Style(color=tones[tone], bgcolor=below)) for text, tone, below in line), no_wrap=True, overflow='crop')
        for line in scale(first, self.width - 2):
            yield Text('  ' + line, self.c['muted'])

    def cloud(self, found):
        """Another CPU use, and where the data comes from."""
        if found:
            (why, other), c = recorded_cloud.another(found), self.c
            yield from ('', Text(why, c['muted']), *(Text('  ' + line, c['high']) for line in in_lines(other, self.width - 2)), '', Text(recorded_cloud.credit(), c['muted']))

    def result(self, data):
        scene, c = Scene(data), self.c
        name = os.path.basename(data['output_directory'])
        short = name.rpartition('-')[2]
        if scene.problem:
            found = trouble(scene.problem, data)
            said = trouble_text(found, c, self.width)
            self.say(Text(found.title, f'bold {c["text"] if found.calm else c["error"]}'), said, '', Text.assemble(('What helps  ', c['muted']), 'Give the same command again. It starts from the beginning.' if found.calm else scene.problem.fix), '',
                     Text.assemble(('Why, with the log   ', c['muted']), f'lattora explain {short}'), Text.assemble(('Files               ', c['muted']), at_home(data['output_directory'])))
            return
        if scene.words:
            (_, first), *more = tuning_text.blocks(scene.words)
            self.say(Text(first[0], 'bold'), Text(first[1], c['muted']), *(Text(text, '' if warning else c['muted']) for text, warning in assumed_in(scene)))
            for heading, texts in more:
                self.say('', Text(heading, c['muted']), *(Text('  ' + text, c['high']) if text == scene.words['command'] else text for text in texts))
            self.say('', Text.assemble(('✓ ', c['high']), checked(scene)[0] + '. ', (' '.join(checked(scene)[1:]), c['muted'])), '',
                     Text.assemble(('All numbers   ', c['muted']), f'lattora report {short}'), Text.assemble(('Files         ', c['muted']), at_home(data['output_directory'])))
            return
        key = (0, scene.day.names[-1]) if scene.day else scene.best() if scene.cases else None
        title, facts = headline(scene, key, bool(scene.day))        # A shell has no details to look at, but room for all of a text.
        if key:
            self.say(*(self.days if scene.cloud else self.picture)(scene, key), '')
        heading, rows, lost, warned = comparison(scene, key)
        self.say(Text(title, 'bold'), Text(facts, c['muted']), *(Text(text, '' if warning else c['muted']) for text, warning in assumed_in(scene)), '')
        room = max(10, self.width - 65)
        if key and scene.cases and scene.cases[key].load:
            said, hosts = overloaded(scene.cases[key])
            self.say(Text(said, c['muted']))
            for name_, percent in hosts[:MOST]:
                self.say(Text.assemble(f'{name_[:16]:<17}', load_bar(percent, hosts[0][1], room, c), (f'{percent:>10,} %', f'bold {c["error"]}' if percent > 100 else c['muted']), no_wrap=True, overflow='crop'))
            self.say(*([Text(f'and {len(hosts) - MOST:,} more', c['muted'])] if len(hosts) > MOST else []), '')
        wide = max(17, *(len(called(row[0])) + 2 for row in rows)) if rows else 17
        below = bool(scene.cloud) and self.width < wide + 54           # There a note has no room beside its bar, so it gets its own line.
        room = max(10, room - wide + 17) if not scene.cloud or self.width >= 90 else max(0, self.width - wide - 21) if below else self.width - wide - 48
        self.say(Text(heading, c['muted']))
        for (name_, _, amount, more, note), size in zip(rows, lengths([row[1] for row in rows], room, 2)):
            mine = bool(key) and name_ == chosen(scene, key)
            self.say(Text.assemble((f'{called(name_):<{wide}}', 'bold' if mine else ''), bar(size, room, c, mine, thin=True), (f'{amount:>12}', c['warm'] if mine else ''), f'{more:>8}', (f'   {note}' if self.width >= 90 or scene.cloud and not below else '', c['muted']), no_wrap=True, overflow='crop'),
                     *([Text('  ' + note, c['muted'])] if below and note else []))
        self.say(*(Text(f'{called(name_):<17}{why}', c['muted']) for name_, why in lost), *warned, *self.cloud(scene.cloud), '')
        first, *others = checked(scene, key)
        self.say(*([method(scene, key)] if key else []), Text.assemble(('✓ ', c['high']), first + '. ', (' '.join(others), c['muted'])), '',
                 Text.assemble(('See it move   ', c['muted']), 'lattora'), Text.assemble(('All numbers   ', c['muted']), f'lattora results show {short}'), Text.assemble(('Files         ', c['muted']), at_home(data['output_directory'])))


def run(options):
    shell, ended = Shell(options, sys.stdout), []
    shell.safely(shell.say, shell.name(), '')
    shell.hold()
    try:
        shell.safely(shell.draw)
        code = cloudsim.execute(options, dashboard=shell, on_complete=ended.append)
    finally:
        shell.close()
        shell.release()
    # The code of the run counts, never that of its picture.
    folder = ended and ended[0].get('output_directory')
    try:
        if data := runs.read(cloudsim.Path(folder)) if folder else None:
            shell.result(data)
        elif ended:
            problem = runs.problem({'exit_code': code, 'error': '', **ended[0], 'state': runs.ENDED.get(ended[0].get('status'), 'failed')})
            shell.say(Text(trouble(problem).title, f'bold {shell.c["error"]}'), problem.message, '', Text.assemble(('What helps  ', shell.c['muted']), problem.fix), *(['', *hosts] if (hosts := ended[0].get('your_hosts')) else []))
    except Exception as error:
        with suppress(OSError, ValueError):
            shell.say(f'The result cannot be shown here ({shared.sanitize(error)}). Its files are in {at_home(folder)}.')
    return code
