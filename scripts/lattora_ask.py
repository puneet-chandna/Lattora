"""Asks the terminal what no variable says: how light its ground is, and whether a block takes one cell. packaging/install.sh.in asks the same.

Most terminals set no variable for a light ground, and macOS starts with one. The last part of the question is one that every terminal answers: once
that answer is here, no other can come later and end up in the shell. So this waits for it, and until then Ctrl+C, Ctrl+Z and the like wait, too.
Terminals answer in a few milliseconds, also over most networks. If one says nothing for a long time, everything looks as before, and the app takes
an answer that comes even later out of its keys. Nobody is asked in the background, in GNU screen, which loses the answer, on a terminal that may
write the question down, or if somebody has typed ahead.
"""
import atexit
import os
import re
import select
import signal
import termios
import time

from lattora_palette import lightness

ASKED = 'LATTORA_TERMINAL'          # "light 1", "dark 1", "unknown 1"; 2 stands for blocks that are wider than one cell. Programs that this one starts find it here.
KNOWN = re.compile(r'(xterm|tmux|alacritty|foot|wezterm|rxvt|konsole|gnome|vte|ghostty|rio|contour|mintty|ms-terminal|st-|screen)')
# Where the cursor is before and after a hidden block, the colour of the ground, and at the end what kind of terminal it is.
QUESTION = '\x1b7\x1b[6n\x1b[8m█\x1b[0m\x1b[6n\x1b8\x1b[K\x1b]11;?\x1b\\\x1b[c'.encode()
# The answer, and the start of a part of it at the end of what has come.
ANSWER = re.compile(rb'\x1b\[\d+;\d+R|\x1b\]11;[^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[\?[\d;]*c')
LAST = re.compile(rb'\x1b\[\?[\d;]*c')
PART = re.compile(rb'\x1b(?:\[\??[\d;]*|\](?:1(?:1(?:;[^\x07\x1b]*\x1b?)?)?)?)?$')
LIMIT = 3.5             # Seconds. `sudo` hides that somebody comes over a slow network, so there is one limit for all.
HELD = signal.SIGINT, signal.SIGQUIT, signal.SIGTERM, signal.SIGHUP, signal.SIGTSTP

typed = b''             # What has come with the answer, and no program has got yet.
waiting = False         # An answer may still come.


def understood(answer):
    """What `ASKED` gets for these bytes."""
    text = answer.decode('latin-1')
    colour = re.search(r'\x1b\]11;rgba?:([0-9a-fA-F]{2})[0-9a-fA-F]*/([0-9a-fA-F]{2})[0-9a-fA-F]*/([0-9a-fA-F]{2})', text)
    places = re.findall(r'\x1b\[(\d+);(\d+)R', text)
    wide = len(places) == 2 and places[0][0] == places[1][0] and int(places[1][1]) - int(places[0][1]) > 1
    return ('unknown' if not colour else 'light' if lightness(*(int(part, 16) for part in colour.groups())) > 128 else 'dark') + (' 2' if wide else ' 1')


def look(stream, env=os.environ):
    """Ask once, if it is safe, and keep the answer in the environment."""
    global typed, waiting
    if env.get(ASKED) or env.get('LATTORA_THEME') in ('light', 'dark') or env.get('STY') or not KNOWN.match(env.get('TERM', '')) or \
            env['TERM'].startswith('screen') and not env.get('TMUX'):
        return
    try:
        number = os.open(os.ttyname(stream.fileno()), os.O_RDWR | os.O_NOCTTY)
    except (OSError, ValueError, AttributeError):
        return
    usual = signal.pthread_sigmask(signal.SIG_BLOCK, HELD)
    try:
        if os.tcgetpgrp(number) != os.getpgrp():
            return
        before = termios.tcgetattr(number)
        # NOFLSH: Ctrl+C must not throw away the first half of an answer.
        quiet = [*before[:3], before[3] & ~(termios.ICANON | termios.ECHO) | termios.NOFLSH, *before[4:6], list(before[6])]
        quiet[6][termios.VMIN], quiet[6][termios.VTIME] = 0, 0
        try:
            termios.tcsetattr(number, termios.TCSANOW, quiet)
            if select.select([number], [], [], 0)[0]:
                return
            os.write(number, QUESTION)
            waiting, end = True, time.monotonic() + LIMIT
            while waiting and (left := end - time.monotonic()) > 0 and select.select([number], [], [], left)[0]:
                if not (part := os.read(number, 1024)):
                    break
                typed += part
                waiting = not LAST.search(typed)
        finally:
            termios.tcsetattr(number, termios.TCSANOW, before)
    except (OSError, termios.error):
        return
    finally:
        os.close(number)
        env[ASKED] = understood(typed)
        if waiting:
            atexit.register(tidy, stream)
        signal.pthread_sigmask(signal.SIG_SETMASK, usual)           # Now a Ctrl+C from before does its work.


def keys(more=b'', late=False):
    """What a person has typed: everything that came, and `more`, without the answer. The start of a part waits for its rest, until it is `late`."""
    global typed, waiting
    typed += more
    waiting = waiting and not LAST.search(typed)
    found, typed = ANSWER.sub(b'', typed), b''
    if waiting and not late and (part := PART.search(found)):
        found, typed = found[:part.start()], part[0]
    return found


def tidy(stream):
    """An answer that came after all must not end up in the shell."""
    try:
        termios.tcflush(stream.fileno(), termios.TCIFLUSH)
    except (OSError, ValueError, termios.error):
        pass
