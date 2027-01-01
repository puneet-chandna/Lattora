"""The first thing on the screen: the ground and the mark of the app, drawn before its libraries are loaded, at the place where the home screen has them.

It needs the terminal only, so it is there at once also on a slow computer. The app draws over it and does not clear the screen again.
"""
from codecs import getincrementaldecoder
from contextlib import contextmanager, suppress
import os
import select
import shutil
import signal
import sys
import termios
import threading
import time

import lattora_ask
from lattora_palette import COLOURS, MARK_ROWS, NAME_ROWS, abilities, number, theme_for
import lattora_terminal as terminal

ENTER, LEAVE = '\x1b[?1049h', '\x1b[0m\x1b[?25h\x1b[?1049l'
PAUSE = .4          # Seconds after which the rest of a key, or of an answer, does not come any more.
STUCK = 5           # Seconds: a whole picture of a big window can take some of them on a slow line.
shown = False
owner = None        # The app, as soon as there is one.
before = None       # What the terminal was set to when the app came.
asked = 0           # The signal that came when the app was there but did not listen yet.


def painted(colour, layer, theme, depth):
    """The code that sets a colour; `layer` is 38 for the text and 48 for the ground. Empty if the terminal has less than 256 colours."""
    if depth == 24:
        return f'\x1b[{layer};2;{";".join(str(int(colour[at:at + 2], 16)) for at in (1, 3, 5))}m'
    return f'\x1b[{layer};5;{number(colour, depth, theme)}m' if depth == 8 else ''


def show(theme, out=None):
    global shown
    columns, rows = shutil.get_terminal_size()
    out = out or sys.__stderr__          # Where the app will draw.
    if not out.isatty() or os.environ.get('TERM', 'dumb') in ('', 'dumb'):
        return
    lattora_ask.look(out)           # Also for the app in a window that is too small for the mark.
    if columns < 50 or rows < 14:
        return
    depth, unicode = abilities(out, os.environ)
    if not unicode:
        return
    theme = theme_for(theme, os.environ)
    c, (x, y) = COLOURS[theme], (3, 1) if rows >= 28 else (2, 0)
    left, right = painted(c['high'], 38, theme, depth), painted(c['text'], 38, theme, depth)
    lines = [f'\x1b[{y + row + 1};{x + 1}H{left}{mark:<8}{right}   {word}' for row, (mark, word) in enumerate(zip(MARK_ROWS, NAME_ROWS))]
    shown = True            # First, so that a signal in the middle of the next line puts the terminal in order, too.
    out.write(ENTER + '\x1b[?25l' + painted(c['ground'], 48, theme, depth) + '\x1b[2J' + ''.join(lines))
    out.flush()


def leave_quickly(out):
    """Give the terminal its first screen back, but do not wait for one that stands still, for example after Ctrl+S."""
    text, end, own = LEAVE.encode(), time.monotonic() + PAUSE, os.open(os.ttyname(out.fileno()), os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        while text and (left := end - time.monotonic()) > 0 and select.select([], [own], [], left)[1]:
            try:
                text = text[os.write(own, text):]
            except BlockingIOError:         # macOS says that it takes text, also when it stands still.
                time.sleep(.01)
    finally:
        os.close(own)


def hung_up(app):
    """SIGHUP must always end the app, but in its own order it would wait for ever for a terminal that stands still. When one write has taken longer than
    `STUCK` seconds, the app ends without the rest, and only its job is told to end, too. Only for SIGHUP: with any other signal a slow terminal gets the
    time that it needs."""
    def wait():
        while terminal.stuck(sys.__stderr__) < STUCK:
            time.sleep(.1)
        with suppress(OSError):
            app.drop_job()
        with suppress(OSError, termios.error, TypeError):
            termios.tcsetattr(sys.__stderr__.fileno(), termios.TCSANOW, lattora_ask.usual or before)
        with suppress(OSError):
            leave_quickly(sys.__stderr__)
        os._exit(128 + signal.SIGHUP)
    threading.Thread(target=wait, daemon=True).start()


def ended(number, frame):
    """A signal between the start of the program and the moment when the app listens itself. Before there is an app, the program ends at once by that
    signal, whatever it is loading; after that the app ends in its own order, because it may have changed the terminal already."""
    global asked
    asked = number
    if owner is None:
        if shown:
            with suppress(OSError):
                leave_quickly(sys.__stderr__)
        lattora_ask.tidy(sys.__stderr__)
        signal.signal(number, signal.SIG_DFL)
        signal.raise_signal(number)
    elif number == signal.SIGHUP:
        hung_up(owner)


@contextmanager
def guarded():
    """While this is open, SIGTERM, SIGHUP and Ctrl+C leave the terminal as it was. SIGHUP can be switched off, as with `nohup`."""
    global owner, asked
    asked, before = 0, {number: signal.signal(number, ended) for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP) if number != signal.SIGHUP or signal.getsignal(number) == signal.SIG_DFL}
    try:
        yield
    finally:
        owner = None
        for number, handler in before.items():
            signal.signal(number, handler)


def hide(out=None):
    """For an app that did not start."""
    global shown
    if shown:
        out = out or sys.__stderr__
        out.write(LEAVE)
        out.flush()
        shown = False


def continued(driver):
    """A driver that does not open the second screen again, because that would clear it."""
    class Continued(driver):
        opened = False

        def write(self, data):
            if data == ENTER and not self.opened:
                self.opened = True
                return
            super().write(data)
    return Continued


class Watched(threading.Event):
    """The sign that ends the thread which reads the keys. That thread asks for it before it reads, and also hears here that its window is gone."""
    def __init__(self, driver):
        super().__init__()
        self.driver = driver

    def is_set(self):
        return super().is_set() or threading.current_thread() is self.driver._key_thread and self.driver.gone()


def attached(driver):
    """A driver that ends the app when its window is gone. SIGHUP usually does that, but with `nohup` or `trap "" HUP` nobody gets it, and Textual
    would try to read for ever, with all of a core. The runs go on, as after every other end of the app."""
    from textual._xterm_parser import XTermParser

    # `disable_input` and `run_input_thread` replace those of LinuxDriver in Textual 8.2.8. With another version of Textual they must be compared again.
    class Attached(driver):
        over = False

        def __init__(self, *given, **more):
            super().__init__(*given, **more)
            self.exit_event = Watched(self)

        def gone(self, sure=False):
            if not self.over and (sure or terminal.lost(self._file) or terminal.ended(self.fileno)):
                self.over = True
                self._app.call_later(self._app.leave, signal.SIGHUP)
            return self.over

        def start_application_mode(self):
            global before
            super().start_application_mode()
            self.attrs_before = before = lattora_ask.handed_over(self.attrs_before)

        def stop_application_mode(self):
            self.attrs_before = lattora_ask.taken_back(self.attrs_before)
            super().stop_application_mode()
            lattora_ask.tidy(self._file)
            if lattora_ask.answer and lattora_ask.learn():          # It came after Ctrl+Z, and the app goes on.
                self._app.call_later(self._app.heard)

        def disable_input(self):
            """At the end Textual throws away what has come and was not read. An answer that is still missing can be in it, so then it stays for `tidy`."""
            if not lattora_ask.missing:
                super().disable_input()
            elif not self.exit_event.is_set():
                signal.signal(signal.SIGWINCH, signal.SIG_DFL)
                self._disable_mouse_support()
                self.exit_event.set()
                if self._key_thread:
                    self._key_thread.join()
                self.exit_event.clear()

        def run_input_thread(self):
            """Every key, from the first one that came while the app was loaded. As long as a part of the answer to `lattora_ask` is missing, this takes it
            out. A character can come in two pieces, also with an answer between them, and no byte ends the app."""
            decode, last = getincrementaldecoder('utf-8')('replace').decode, time.monotonic()
            self.parser = XTermParser(self._debug)
            try:
                while not self.exit_event.is_set():
                    data = os.read(self.fileno, 4096) if select.select([self.fileno], [], [], .05 if lattora_ask.missing else .1)[0] else b''
                    last = time.monotonic() if data else last
                    if lattora_ask.missing or lattora_ask.typed:
                        waited = len(lattora_ask.missing)
                        data = lattora_ask.keys(data, time.monotonic() - last > PAUSE)
                        if len(lattora_ask.missing) < waited and lattora_ask.learn():
                            self._app.call_later(self._app.heard)
                    for event in self.events(decode(data)):
                        self.process_message(event)
            except OSError:             # Between the question and the reading.
                self.gone(True)

        def events(self, text):
            """What Textual makes of these characters. It fails at some codes that no key gives, for example at ESC [ : R. Such a code is left out."""
            for one in (*text, None):
                try:
                    yield from self.parser.feed(one) if one else self.parser.tick()
                except Exception:
                    self.parser = XTermParser(self._debug)
    return Attached
