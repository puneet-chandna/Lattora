"""Asks the terminal what no variable says: how light its ground is, and whether a block takes one cell.

Most terminals set no variable for a light ground, and macOS starts with one. Only the app asks, because it reads all keys itself: what a person types
during the question gets to the app, and an answer never does, however late it comes. A command such as `lattora run` could not give a key back to the
shell, so it uses what the app has heard before in such a terminal (`recall`), and else colours that can be read on both grounds.

The last part of the question is one that every terminal answers. This waits for it, and until then Ctrl+C, Ctrl+Z and the like wait, too, so that no
answer ends up in the shell. That takes a few milliseconds, also over most networks, and never more than `LIMIT`. Nobody is asked in the background, in
GNU screen, which loses the answer, on a terminal that may write the question down, or if somebody has typed ahead.
"""
import atexit
import os
import re
import select
import signal
import termios
import time

import lattora_context
from lattora_palette import lightness

ASKED = 'LATTORA_TERMINAL'          # "light 1", "dark 1", "unknown 1"; 2 stands for blocks that are wider than one cell. Programs that this one starts find it here.
KNOWN = re.compile(r'(xterm|tmux|alacritty|foot|wezterm|rxvt|konsole|gnome|vte|ghostty|rio|contour|mintty|ms-terminal|st-|screen)')
# Where the cursor is before and after a hidden block, the colour of the ground, and at the end what kind of terminal it is.
QUESTION = '\x1b7\x1b[6n\x1b[8m█\x1b[0m\x1b[6n\x1b8\x1b[K\x1b]11;?\x1b\\\x1b[c'.encode()
PLACE, COLOUR, LAST = rb'\x1b\[(\d+);(\d+)R', rb'\x1b\]11;([^\x07\x1b]*)(?:\x07|\x1b\\)', rb'\x1b\[\?[\d;]*c'
ANSWER = re.compile(b'|'.join((PLACE, COLOUR, LAST)))
PART = re.compile(rb'\x1b(?:\[\??[\d;]*|\](?:1(?:1(?:;[^\x07\x1b]*\x1b?)?)?)?)?$')          # The start of one of them, at the end of what has come.
LIMIT, AFTER = 3.5, .5          # Seconds for the whole answer, and for a colour that comes after the last part.
HELD = {signal.SIGINT, signal.SIGQUIT, signal.SIGTERM, signal.SIGHUP, signal.SIGTSTP}

typed = b''             # What has come since the question, and the app has not got yet.
heard = ''              # What `ASKED` got from the terminal, if it said its colour.
missing, end = set(), 0          # The parts that may still come, and the time after which they are not expected any more.


def understood(answer):
    """What `ASKED` gets for these bytes. They can be anything."""
    colour = re.search(rb'\x1b\]11;rgba?:([0-9a-fA-F]{2})[0-9a-fA-F]*/([0-9a-fA-F]{2})[0-9a-fA-F]*/([0-9a-fA-F]{2})', answer)
    places = re.findall(rb'\x1b\[(\d{1,4});(\d{1,4})R', answer)
    wide = len(places) == 2 and places[0][0] == places[1][0] and int(places[1][1]) - int(places[0][1]) > 1
    return ('unknown' if not colour else 'light' if lightness(*(int(part, 16) for part in colour.groups())) > 128 else 'dark') + (' 2' if wide else ' 1')


def heed(more):
    """These bytes have come."""
    global typed, end
    typed += more
    if LAST in missing and re.search(LAST, typed):
        end = min(end, time.monotonic() + AFTER)
    missing.difference_update([part for part in missing if re.search(part, typed)])


class Quiet:
    """The terminal shows no keys and gives each at once, and the signals of `HELD` wait until it is as before."""
    def __init__(self, stream):
        self.number = os.open(os.ttyname(stream.fileno()), os.O_RDWR | os.O_NOCTTY)

    def __enter__(self):
        self.usual = signal.pthread_sigmask(signal.SIG_BLOCK, HELD)
        try:
            self.before = termios.tcgetattr(self.number)
            # NOFLSH: Ctrl+C must not throw away the first half of an answer.
            quiet = [*self.before[:3], self.before[3] & ~(termios.ICANON | termios.ECHO) | termios.NOFLSH, *self.before[4:6], list(self.before[6])]
            quiet[6][termios.VMIN], quiet[6][termios.VTIME] = 0, 0
            termios.tcsetattr(self.number, termios.TCSANOW, quiet)
        except BaseException:
            self.leave()
            raise
        return self

    def __exit__(self, *error):
        try:
            termios.tcsetattr(self.number, termios.TCSANOW, self.before)
        finally:
            self.leave()

    def leave(self):
        os.close(self.number)
        signal.pthread_sigmask(signal.SIG_SETMASK, self.usual)          # Now a Ctrl+C from before does its work.

    def listen(self, whole=False):
        """Until the last part has come, or the `whole` answer."""
        while (missing if whole else LAST in missing) and (left := end - time.monotonic()) > 0 and select.select([self.number], [], [], left)[0]:
            if not (more := os.read(self.number, 1024)):
                break
            heed(more)


def look(stream, env=os.environ):
    """Ask once, if it is safe, and keep the answer in the environment."""
    global end, heard
    if env.get(ASKED) or env.get('LATTORA_THEME') in ('light', 'dark') or env.get('STY') or not KNOWN.match(env.get('TERM', '')) or \
            env['TERM'].startswith('screen') and not env.get('TMUX'):
        return
    try:
        quiet = Quiet(stream)
        if os.tcgetpgrp(quiet.number) != os.getpgrp():
            os.close(quiet.number)
            return
        with quiet:
            if not select.select([quiet.number], [], [], 0)[0]:
                missing.update((COLOUR, LAST))
                end = time.monotonic() + LIMIT
                atexit.register(tidy, stream)
                os.write(quiet.number, QUESTION)
                quiet.listen()
                quiet.listen(whole=bool(signal.sigpending() & HELD))            # It may end now, so nothing may come later.
            env[ASKED] = understood(typed)
            heard = '' if env[ASKED].startswith('unknown') else env[ASKED]
    except (OSError, ValueError, AttributeError, termios.error):
        return


def tidy(stream):
    """Before the terminal goes back to the shell: an answer that still can come must not end up there."""
    if not missing:
        return
    try:
        with Quiet(stream) as quiet:
            quiet.listen(whole=True)
            if missing:
                termios.tcflush(quiet.number, termios.TCIFLUSH)
    except (OSError, ValueError, termios.error):
        pass


def keys(more=b'', late=False):
    """What a person has typed: everything that came, and `more`, without the answer. The start of a part waits for its rest, until it is `late`. Escape
    alone is a key, too. If only the colour is missing, it waits no longer than the colour is expected."""
    global typed
    heed(more)
    found, typed = ANSWER.sub(b'', typed), b''
    if missing and not late and (part := PART.search(found)) and (len(part[0]) > 1 or LAST in missing or time.monotonic() < end):
        found, typed = found[:part.start()], part[0]
    return found


def named(env):
    return f'{env.get("TERM_PROGRAM") or ""} {env.get("TERM") or ""}'.strip()


def recall(env=os.environ):
    """For a command that does not ask: what the app has heard in a terminal with this name."""
    if env.get(ASKED):
        return
    try:
        known = lattora_context.load_json(lattora_context.get_context().config).get('terminal')
    except (OSError, ValueError, AttributeError):
        return
    if isinstance(known, dict) and known.get('name') == named(env) and re.fullmatch('(light|dark) [12]', str(known.get('said'))):
        env[ASKED] = known['said']
