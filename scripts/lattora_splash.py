"""The first thing on the screen: the ground and the mark of the app, drawn before its libraries are loaded, at the place where the home screen has them.

It needs the terminal only, so it is there at once also on a slow computer. The app draws over it and does not clear the screen again.
"""
import os
import shutil
import sys

from lattora_palette import COLOURS, MARK, name, shown as near

ENTER, LEAVE = '\x1b[?1049h', '\x1b[0m\x1b[?25h\x1b[?1049l'
shown = False


def unicode(out):
    """Does the terminal show more than ASCII? The console of Linux has only a few of the signs."""
    return 'utf' in (out.encoding or '').lower() and (os.environ.get('LC_ALL') or os.environ.get('LANG')) not in ('C', 'POSIX') and os.environ.get('TERM') != 'linux'


def painted(colour, layer, theme):
    """The code that sets a colour; `layer` is 38 for the text and 48 for the ground. Empty if the terminal has less than 256 colours."""
    if 'NO_COLOR' in os.environ:
        return ''
    if os.environ.get('COLORTERM', '').strip().lower() in ('truecolor', '24bit'):
        return f'\x1b[{layer};2;{";".join(str(int(colour[at:at + 2], 16)) for at in (1, 3, 5))}m'
    if not os.environ.get('TERM', '').endswith('256color'):
        return ''
    red, green, blue = (int(near(colour, 256, theme)[at:at + 2], 16) for at in (1, 3, 5))
    steps = (0, 95, 135, 175, 215, 255)
    number = 16 + 36 * steps.index(red) + 6 * steps.index(green) + steps.index(blue) if {red, green, blue} <= set(steps) else 232 + (red - 8) // 10
    return f'\x1b[{layer};5;{number}m'


def show(theme, out=None):
    global shown
    columns, rows = shutil.get_terminal_size()
    out = out or sys.__stderr__          # Where the app will draw.
    if not out.isatty() or os.environ.get('TERM', 'dumb') in ('', 'dumb') or not unicode(out) or columns < 50 or rows < 14:
        return
    theme = theme if theme in COLOURS else 'cloudsim'
    c, (x, y) = COLOURS[theme], (3, 1) if rows >= 28 else (2, 0)
    left, right = painted(c['high'], 38, theme), painted(c['text'], 38, theme)
    lines = [f'\x1b[{y + row + 1};{x + 1}H{left}{mark}{right}   {word}' for row, (mark, word) in enumerate(zip(MARK, name()))]
    out.write(ENTER + '\x1b[?25l' + painted(c['ground'], 48, theme) + '\x1b[2J' + ''.join(lines))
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
