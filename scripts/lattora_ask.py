"""Asks the terminal what no variable says: how light its ground is, and whether a block takes one cell. packaging/install.sh.in asks the same.

Most terminals set no variable for a light ground, and macOS starts with one. The question is safe because of its last part, which every terminal
answers: once that answer is here, no other can come later and end up in the shell. Nobody is asked in the background, in GNU screen, which loses the
answer, on a terminal that may write the question down, or if somebody has typed ahead. Without an answer everything looks as before.
"""
import atexit
import os
import re
import select
import termios
import time

from lattora_palette import lightness

ASKED = 'LATTORA_TERMINAL'          # "light 1", "dark 1", "unknown 1"; 2 stands for blocks that are wider than one cell. Programs that this one starts find it here.
KNOWN = re.compile(r'(xterm|tmux|alacritty|foot|wezterm|rxvt|konsole|gnome|vte|ghostty|rio|contour|mintty|ms-terminal|st-|screen)')
# Where the cursor is before and after a hidden block, the colour of the ground, and at the end what kind of terminal it is.
QUESTION = '\x1b7\x1b[6n\x1b[8m█\x1b[0m\x1b[6n\x1b8\x1b[K\x1b]11;?\x1b\\\x1b[c'.encode()
LIMIT = .5, 1.5         # Seconds: here, and over the network.


def understood(answer):
    """What `ASKED` gets for these bytes."""
    text = answer.decode('latin-1')
    colour = re.search(r'\x1b\]11;rgba?:([0-9a-fA-F]{2})[0-9a-fA-F]*/([0-9a-fA-F]{2})[0-9a-fA-F]*/([0-9a-fA-F]{2})', text)
    places = re.findall(r'\x1b\[(\d+);(\d+)R', text)
    wide = len(places) == 2 and places[0][0] == places[1][0] and int(places[1][1]) - int(places[0][1]) > 1
    return ('unknown' if not colour else 'light' if lightness(*(int(part, 16) for part in colour.groups())) > 128 else 'dark') + (' 2' if wide else ' 1')


def look(stream, env=os.environ):
    """Ask once, if it is safe, and keep the answer in the environment."""
    if env.get(ASKED) or env.get('LATTORA_THEME') in ('light', 'dark') or env.get('STY') or not KNOWN.match(env.get('TERM', '')) or \
            env['TERM'].startswith('screen') and not env.get('TMUX'):
        return
    said, open_ = b'', False          # `open_`: an answer may still come.
    try:
        number = os.open(os.ttyname(stream.fileno()), os.O_RDWR | os.O_NOCTTY)
    except (OSError, ValueError, AttributeError):
        return
    try:
        if os.tcgetpgrp(number) != os.getpgrp():
            return
        before = termios.tcgetattr(number)
        quiet = [*before[:3], before[3] & ~(termios.ICANON | termios.ECHO), *before[4:6], list(before[6])]
        quiet[6][termios.VMIN], quiet[6][termios.VTIME] = 0, 0
        try:
            termios.tcsetattr(number, termios.TCSANOW, quiet)
            if select.select([number], [], [], 0)[0]:
                return
            os.write(number, QUESTION)
            open_ = True
            end = time.monotonic() + LIMIT[bool(env.get('SSH_CONNECTION') or env.get('SSH_TTY'))]
            while open_ and (left := end - time.monotonic()) > 0 and select.select([number], [], [], left)[0]:
                if not (part := os.read(number, 1024)):
                    break
                said += part
                open_ = not re.search(rb'\x1b\[\?[\d;]*c', said)
        finally:
            termios.tcsetattr(number, termios.TCSANOW, before)
    except (OSError, termios.error):
        return
    finally:
        os.close(number)
        env[ASKED] = understood(said)
        if open_:
            atexit.register(tidy, stream)


def tidy(stream):
    """An answer that came after all must not end up in the shell."""
    try:
        termios.tcflush(stream.fileno(), termios.TCIFLUSH)
    except (OSError, ValueError, termios.error):
        pass
