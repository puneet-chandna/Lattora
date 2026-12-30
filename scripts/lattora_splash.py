"""The first thing on the screen: the ground and the mark of the app, drawn before its libraries are loaded, at the place where the home screen has them.

It needs the terminal only, so it is there at once also on a slow computer. The app draws over it and does not clear the screen again.
"""
import os
import shutil
import sys

from lattora_palette import COLOURS, MARK_ROWS, NAME_ROWS, abilities, number

ENTER, LEAVE = '\x1b[?1049h', '\x1b[0m\x1b[?25h\x1b[?1049l'
shown = False


def painted(colour, layer, theme, depth):
    """The code that sets a colour; `layer` is 38 for the text and 48 for the ground. Empty if the terminal has less than 256 colours."""
    if depth == 24:
        return f'\x1b[{layer};2;{";".join(str(int(colour[at:at + 2], 16)) for at in (1, 3, 5))}m'
    return f'\x1b[{layer};5;{number(colour, depth, theme)}m' if depth == 8 else ''


def show(theme, out=None):
    global shown
    columns, rows = shutil.get_terminal_size()
    out = out or sys.__stderr__          # Where the app will draw.
    if not out.isatty() or os.environ.get('TERM', 'dumb') in ('', 'dumb') or columns < 50 or rows < 14:
        return
    depth, unicode = abilities(out, os.environ)
    if not unicode:
        return
    theme = theme if theme in COLOURS else 'cloudsim'
    c, (x, y) = COLOURS[theme], (3, 1) if rows >= 28 else (2, 0)
    left, right = painted(c['high'], 38, theme, depth), painted(c['text'], 38, theme, depth)
    lines = [f'\x1b[{y + row + 1};{x + 1}H{left}{mark:<8}{right}   {word}' for row, (mark, word) in enumerate(zip(MARK_ROWS, NAME_ROWS))]
    out.write(ENTER + '\x1b[?25l' + painted(c['ground'], 48, theme, depth) + '\x1b[2J' + ''.join(lines))
    out.flush()
    shown = True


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
