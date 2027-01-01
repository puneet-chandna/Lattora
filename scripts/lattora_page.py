"""What every screen of the app has, and the screens that only show text."""
from contextlib import suppress
from functools import wraps
import time

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen

from lattora_jobs import tail
from lattora_names import lasted
from lattora_widgets import Keys, Words


NOT_DRAWN = 'This page could not be drawn'


def contained(draw):
    """A method that draws a run, or a key that does. What nobody has thought of ends this drawing, never the app."""
    @wraps(draw)
    def safely(self, *values, **more):
        if self.drawing:        # The method that has called this one says it, once.
            return draw(self, *values, **more)
        self.drawing, again = True, self.failed
        self.mend()
        try:
            if again:           # A key tries it again, and all of the page then: this method may draw only a part.
                self.redraw()
            return draw(self, *values, **more)
        except Exception as error:
            self.give_up(error)
        finally:
            self.drawing = False
    return safely


class Page(Screen):
    """A line with the place at the top, and a line with the keys at the bottom."""
    BINDINGS = [Binding('escape,backspace', 'back', show=False), Binding('n', 'app.new', show=False), Binding('t', 'app.next_theme', show=False),
                Binding('question_mark', 'app.help', show=False), Binding('q', 'app.leave', show=False), Binding('r', 'app.runs', show=False)]
    place = ''
    drawing, failed = False, None       # `failed`: the error that the page could not be drawn with.
    ready_for_keys = False

    def top(self):
        with Horizontal(classes='top'):
            yield Words('', classes='where')
            yield Words('', classes='state')

    def on_mount(self):
        self.refresh_top()
        if self.complete:       # Not if somebody has left before it was there.
            self.opened()
            self.ready_for_keys = True

    def opened(self):
        """The page is there for the first time."""

    def refresh_top(self):
        c = self.app.colours
        if where := self.query('.where'):
            where.first(Words).update(Text.assemble(('▙ ', c['high']), ('Lattora', f'bold {c["text"]}'), (f'   {self.place}' if self.place else '', c['muted']), no_wrap=True, overflow='ellipsis'))
        if state := self.query('.state'):
            text, tone = self.app.state_line()
            state.first(Words).update(Text(text, c[tone]))

    @property
    def is_open(self):
        """Has nobody left it, or the app? A thread can ask this too."""
        return self.app.is_running and self in self.app.screen_stack

    @property
    def complete(self):
        """Is every part there? The parts of a page come after it and go before it."""
        return self.is_open and bool(self.query(Keys))

    def check_action(self, action, parameters):
        """A key that comes before the parts of the page can only leave it."""
        return self.ready_for_keys or action == 'back'

    def hand_over(self, function, *values):
        """From a thread: call this with what it has found, if the page is still there."""
        self.app.hand_over(lambda: self.complete and function(*values))

    def redraw(self):
        """The colours or the size have changed."""

    def give_up(self, error):
        """Something cannot be drawn. The page says so once, and tries again after the next key or change of size."""
        if self.complete and not self.failed:
            self.failed = error
            with suppress(Exception):
                self.broken(error)

    def broken(self, error):
        """What the page shows then."""

    def mend(self):
        if self.failed:
            self.failed = None
            self.uncover()

    def uncover(self):
        """The parts that `broken` has hidden are there again."""

    def try_again(self):
        self.mend()
        self.redraw()

    def on_key(self):
        if self.failed:
            self.try_again()

    def on_click(self, event):
        if event.widget and 'where' in event.widget.classes:
            self.app.go_home()

    def action_back(self):
        self.app.go_back()

    def on_resize(self, event):
        self.set_class(event.size.width < 100, 'slim')
        self.set_class(event.size.height < 28, 'low')
        self.call_after_refresh(lambda: self.complete and self.try_again())        # The new widths are known then.


class Reading(Page):
    """A longer text, such as the keys."""
    BINDINGS = [Binding('up', 'move(-1)', show=False), Binding('down', 'move(1)', show=False), Binding('pageup', 'move(-15)', show=False), Binding('pagedown', 'move(15)', show=False),
                Binding('home', 'edge(False)', show=False), Binding('end', 'edge(True)', show=False)]

    def __init__(self, title, text=''):
        super().__init__()
        self.place, self.text = title, text

    def compose(self) -> ComposeResult:
        yield from self.top()
        with VerticalScroll(id='w-paper', can_focus=False):
            yield Words(self.text, id='w-words', markup=False)
        yield Keys([('↑↓', 'scroll', 'move(1)'), ('esc', 'back', 'back')])

    @property
    def paper(self):
        return self.query_one('#w-paper')

    def action_move(self, by):
        self.paper.scroll_relative(y=by, animate=False)

    def action_edge(self, end):
        (self.paper.scroll_end if end else self.paper.scroll_home)(animate=False)


class Log(Reading):
    """The end of a log. It follows the program that writes it, until somebody scrolls up to read."""
    def __init__(self, title, path, live=False):
        super().__init__(title)
        self.path, self.live, self.text = path, live, None

    def opened(self):
        self.look()
        self.clock = self.set_interval(.5, self.look, pause=not self.live)
        self.redraw()

    def look(self):
        path = self.path() if callable(self.path) else self.path
        text = tail(path) or ('Nothing was written yet.' if self.live else 'This log is empty.')
        if text != self.text:
            at_end = self.text is None or self.paper.scroll_offset.y >= self.paper.max_scroll_y - 1
            self.text = text
            self.query_one('#w-words').update(text)
            if at_end:
                self.call_after_refresh(self.paper.scroll_end, animate=False)


class Job(Log):
    """A validation, a build, the tests or the installation of Java: what it writes, and how it ended."""
    WORDS = {'validate': ('Checking a run again', 'The second program came to the same result', 'It read the recorded files and computed every number again.'),
             'build': ('Building Lattora', 'Lattora is built', 'The engine is ready for the next run.'), 'test': ('Building Lattora and running its tests', 'Every test has passed', 'The engine is ready for the next run.'),
             'setup': ('Installing Java 21 for this project', 'Java 21 is installed', 'It is in .cloudsim of this project. Other programs do not see it.')}
    BINDINGS = [Binding('a', 'again', show=False)]

    def __init__(self, job, start):
        super().__init__(self.WORDS[job][0], lambda: self.app.log_path if self.live else self.ended_log, live=True)
        self.job, self.start, self.began, self.result, self.ended_log = job, start, time.monotonic(), None, None

    def compose(self):
        yield from self.top()
        yield Words('', id='w-title')
        yield Words('', id='w-text')
        with VerticalScroll(id='w-paper', can_focus=False):
            yield Words('', id='w-words', markup=False)
        yield Keys([('ctrl+c', 'stop it', 'app.cancel'), ('esc', 'back, it goes on', 'back')])

    def look(self):
        super().look()
        if self.live:
            c = self.app.colours
            self.query_one('#w-title').update(Text(self.WORDS[self.job][0], f'bold {c["text"]}'))
            self.query_one('#w-text').update(Text('   '.join(filter(None, (lasted(time.monotonic() - self.began), str(self.app.said.get('detail') or '')))), c['muted']))

    def finish(self, result, found=None):
        """`found` is the Trouble of a job that failed."""
        self.live, self.result, self.found, self.ended_log = False, result, found, result.get('log') or self.app.log_path
        if self.complete:
            self.clock.pause()
            self.look()
            self.redraw()

    def redraw(self):
        if self.live:
            return
        c, found = self.app.colours, self.found
        self.query_one('#w-title').update(Text(found.title if found else self.WORDS[self.job][1], f'bold {c["high" if not found else "text" if found.calm else "error"]}'))
        checked = self.result.get('validation_result') or {}
        said = [checked[name] for name in ('scope', 'artifact_binding', 'limitations') if checked.get(name)] if isinstance(checked, dict) else []
        self.query_one('#w-text').update(Text('\n'.join((found.said, found.help) if found else said or [self.WORDS[self.job][2]]), c['muted']))
        self.query_one(Keys).set(('↑↓', 'scroll the log', 'move(1)'), ('a', 'again', 'again'), ('esc', 'back', 'back'))

    def action_again(self):
        if not self.live:
            self.app.go_back()
            self.start()
