"""Asks the terminal what no variable says: how light its ground is, and whether a block takes one cell.

Most terminals set no variable for a light ground, and macOS starts with one. Only the app asks, because it reads all keys itself: what a person types
before and during the question gets to the app, and an answer never does, however late it comes. A command such as `lattora run` could not give a key back to the
shell, so it uses what the app has heard before in such a terminal (`recalled`), and else colours that can be read on both grounds.

The last part of the question is one that every terminal answers, in a few milliseconds, also over most networks. The first picture waits `LIMIT` for it.
If it comes later, the app changes its colours then. If the program ends before, it waits up to `LATE` for the answer, so that nothing ends up in the
shell. Nobody is asked in the background, in GNU screen, which loses the answer, or on a terminal that may write the question down.
"""
import atexit
import os
import re
import select
import signal
import termios
import time

import lattora_context
from lattora_palette import DEEP_TERMS, ground, lightness

ASKED = 'LATTORA_TERMINAL'          # "light 1", "dark 1", "unknown 1"; 2 stands for blocks that are wider than one cell. Programs that this one starts find it here.
KNOWN = re.compile(r'(xterm|tmux|alacritty|foot|wezterm|rxvt|konsole|gnome|vte|ghostty|rio|contour|mintty|ms-terminal|st-|screen)')
# Where the cursor is before and after a hidden block, the colour of the ground, and at the end what kind of terminal it is.
# That one has to stay the last question: a terminal answers in order, so after this answer nothing more comes, and nobody waits for it.
QUESTION = '\x1b7\x1b[6n\x1b[8m█\x1b[0m\x1b[6n\x1b8\x1b[K\x1b]11;?\x1b\\\x1b[c'.encode()
PLACE, COLOUR, LAST = rb'\x1b\[(\d+);(\d+)R', rb'\x1b\]11;([^\x07\x1b]*)(?:\x07|\x1b\\)', rb'\x1b\[\?[\d;]*c'
ANSWER = re.compile(b'|'.join((PLACE, COLOUR, LAST)))
PART = re.compile(rb'\x1b(?:\[\??[\d;]*|\](?:1(?:1(?:;[^\x07\x1b]*\x1b?)?)?)?)?$')          # The start of one of them, at the end of what has come.
LIMIT, LATE = .3, 1         # Seconds: for the first picture, and for an answer that must not end up in the shell. After each part the next one has as long.
HELD = {signal.SIGINT, signal.SIGQUIT, signal.SIGTERM, signal.SIGHUP, signal.SIGTSTP}

typed, answer = b'', b''            # What has come: the keys that the app has not got yet, and what the terminal has said.
heard = ''              # What `ASKED` got from the terminal, if it said its colour.
missing, end = set(), 0          # The parts that may still come, and the time after which they are not expected any more.
usual = None            # What the terminal was set to, while the app is loaded or stops, and an answer may come.


def understood(answer):
    """What `ASKED` gets for these bytes. They can be anything."""
    colour = re.search(rb'\x1b\]11;rgba?:([0-9a-fA-F]{2})[0-9a-fA-F]*/([0-9a-fA-F]{2})[0-9a-fA-F]*/([0-9a-fA-F]{2})', answer)
    places = re.findall(rb'\x1b\[(\d{1,4});(\d{1,4})R', answer)
    wide = len(places) == 2 and places[0][0] == places[1][0] and int(places[1][1]) - int(places[0][1]) > 1
    return ('unknown' if not colour else 'light' if lightness(*(int(part, 16) for part in colour.groups())) > 128 else 'dark') + (' 2' if wide else ' 1')


def heed(more):
    """These bytes have come."""
    global typed, answer, end
    typed += more
    first, waited = not answer, len(missing)
    answer += b''.join(part[0] for part in ANSWER.finditer(typed))
    typed = ANSWER.sub(b'', typed)
    missing.difference_update([part for part in missing if re.search(part, answer)])
    if first and answer or len(missing) < waited:
        end = time.monotonic() + LATE


def learn(env=os.environ):
    """Keep what the terminal has said until now. True if that is new."""
    global heard
    before, env[ASKED] = env.get(ASKED), understood(answer)
    heard = '' if env[ASKED].startswith('unknown') else env[ASKED]
    return env[ASKED] != before


class Quiet:
    """The terminal shows no keys and gives each at once, and the signals of `HELD` wait until this is over. Then it is as before, or with `loading` it
    stays quiet as long as a part is missing, until `handed_over` or `tidy`. Ctrl+Z is a key then, and the app stops itself with it when it is there."""
    def __init__(self, stream, loading=False):
        self.number, self.loading = os.open(os.ttyname(stream.fileno()), os.O_RDWR | os.O_NOCTTY), loading

    def __enter__(self):
        self.signals = signal.pthread_sigmask(signal.SIG_BLOCK, HELD)
        try:
            self.before = usual or termios.tcgetattr(self.number)
            # NOFLSH: Ctrl+C must not throw away the first half of an answer.
            quiet = [*self.before[:3], self.before[3] & ~(termios.ICANON | termios.ECHO) | termios.NOFLSH, *self.before[4:6], list(self.before[6])]
            quiet[6][termios.VMIN], quiet[6][termios.VTIME] = 0, 0
            if self.loading:
                quiet[6][termios.VSUSP] = quiet[6][termios.VQUIT] = bytes([os.fpathconf(self.number, 'PC_VDISABLE') & 255])
            termios.tcsetattr(self.number, termios.TCSANOW, quiet)
        except BaseException:
            self.leave()
            raise
        return self

    def __exit__(self, *error):
        global usual
        usual = self.before if self.loading and missing else None
        try:
            if not usual:
                termios.tcsetattr(self.number, termios.TCSANOW, self.before)
        finally:
            self.leave()

    def leave(self):
        os.close(self.number)
        signal.pthread_sigmask(signal.SIG_SETMASK, self.signals)          # Now a Ctrl+C from before does its work.

    def listen(self, whole=False):
        """For the first picture until the last part has come, or for the end of the program until the `whole` answer has."""
        begun = time.monotonic()
        while (missing if whole else LAST in missing) and (left := (end if whole else begun + LIMIT) - time.monotonic()) > 0 and select.select([self.number], [], [], left)[0]:
            if not (more := os.read(self.number, 1024)):
                break
            heed(more)


def look(stream, env=os.environ):
    """Ask once, if it is safe, and keep the answer in the environment."""
    global end
    if env.get(ASKED) or env.get('LATTORA_THEME') in ('light', 'dark') or env.get('STY') or not KNOWN.match(env.get('TERM', '')) or \
            env['TERM'].startswith('screen') and not env.get('TMUX'):
        return
    try:
        quiet = Quiet(stream, loading=True)
        if os.tcgetpgrp(quiet.number) != os.getpgrp() or not select.select([], [quiet.number], [], 0)[1]:         # Or it stands still.
            os.close(quiet.number)
            return
        with quiet:
            missing.update((COLOUR, LAST))
            end = time.monotonic() + LATE
            atexit.register(tidy, stream)
            os.write(quiet.number, QUESTION)
            quiet.listen()
            if signal.sigpending() & HELD:          # It may end now, so nothing may come later.
                quiet.listen(whole=True)
            learn(env)
    except (OSError, ValueError, AttributeError, termios.error):
        return


def handed_over(found):
    """What the app gives back at its end, instead of what it has `found`: it is there now, and sets the terminal itself."""
    global usual
    before, usual = usual or found, None
    return before


def taken_back(before):
    """The app stops, and gives back what it was set to `before`. If an answer can still come, only `tidy` does that, because nobody may see it."""
    global usual
    if missing:
        before, usual = None, before
    return before


def tidy(stream):
    """Before the terminal goes back to the shell: an answer that still can come must not end up there."""
    if not missing and not usual:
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
    found, typed = typed, b''
    if missing and not late and (part := PART.search(found)) and (len(part[0]) > 1 or LAST in missing or time.monotonic() < end):
        found, typed = found[:part.start()], part[0]
    return found


def named(env):
    """The name of the terminal, or '' if others have the same: they can have another ground."""
    term = env.get('TERM', '')
    if env.get('STY') or term.startswith(('tmux', 'screen')):
        return ''
    own = DEEP_TERMS.match(term)
    return f'{env["TERM_PROGRAM"]} {term}' if env.get('TERM_PROGRAM') else term if own and own[2] else ''


def recalled(env=os.environ):
    """For a command that does not ask: the variables, and LATTORA_THEME among them if the settings of the app say something about the ground. What the
    user has chosen counts most, then what the terminal says itself, and at the end what the app has heard in a terminal with this name."""
    env = dict(env)
    try:
        settings = lattora_context.load_json(lattora_context.get_context().config)
    except (OSError, ValueError):
        return env
    known = settings.get('terminal')
    said = str(known.get('said')) if isinstance(known, dict) and named(env) and known.get('name') == named(env) else ''
    said = said if re.fullmatch('(light|dark) [12]', said) else ''
    if env.get('LATTORA_THEME') not in ('light', 'dark'):
        light = settings.get('theme') == 'cloudsim-paper' and 'light'            # Somebody who has chosen it has a light terminal.
        if found := light or ground(env) or said[:-2]:
            env['LATTORA_THEME'] = found
    if said.endswith(' 2') and not env.get(ASKED):
        env[ASKED] = 'unknown 2'
    return env
