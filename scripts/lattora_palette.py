"""The look of Lattora: its colours on every kind of terminal, its letters and its mark. The app, `run`, the installation and the update
all take them from here. packaging/scene.awk has the same numbers for the time before there is a Python.

Nothing here needs a library, so the first picture can come before they are loaded.
"""
from functools import lru_cache
import os
import re

# Colours of the brand on a dark and on a light ground. Each ramp goes over its stops: (place, colour).
INK, PAPER = (13,23,27), (246,243,236)
DARK = {'floor':((0,INK),(.5,(19,43,52)),(1,(43,82,92))), 'block':((0,(22,62,61)),(.36,(47,143,131)),(.72,(114,209,189)),(1,(233,250,245))),
        'warm':((0,INK),(.85,(242,193,121)),(1,(255,226,176))), 'red':((0,INK),(1,(217,83,79)))}
LIGHT = {'floor':((0,PAPER),(.5,(222,224,214)),(1,(184,196,190))), 'block':((0,(16,74,68)),(.36,(38,122,111)),(.72,(84,184,164)),(1,(190,236,224))),
         'warm':((0,PAPER),(.85,(214,150,62)),(1,(190,120,40))), 'red':((0,PAPER),(1,(196,62,58)))}


def ramp(stops, place):
    for (a,one),(b,two) in zip(stops,stops[1:]):
        if place <= b: share = max(0,(place-a)/(b-a)); return tuple(int(x+(y-x)*share+.5) for x, y in zip(one,two))
    return stops[-1][1]


# What a terminal can show

# Terminals with 24 bits that may not say so in COLORTERM: ssh and sudo keep only TERM. packaging/install.sh.in has the same lists.
DEEP_TERMS = re.compile(r'(xterm-)?(ghostty|kitty|alacritty|wezterm|foot|rio|contour|mintty|ms-terminal)(-.*)?$|.*-direct$')
SYSTEMS = {24: 'truecolor', 8: '256', 4: 'standard'}           # What Rich calls them. Alone it would find 16 colours for `xterm-ghostty` and `xterm`.
DEEP_PROGRAMS = ('iTerm.app', 'WezTerm', 'ghostty', 'WarpTerminal', 'vscode', 'mintty')


def depth_of(env, system=None):
    """The bits of a colour: 24, 8, 4 or 0. `system` is the name and the version of the kernel."""
    term, program = env.get('TERM', ''), env.get('TERM_PROGRAM')
    inner = term.startswith(('tmux', 'screen'))
    if env.get('NO_COLOR'):
        return 0
    if env.get('STY'):          # GNU screen loses 24 bits, and hands on what the terminal around it says about itself.
        return 8
    if program == 'Apple_Terminal' and term.startswith('xterm') and not DEEP_TERMS.match(term):         # It has 24 bits since macOS 26, which is Darwin 25.
        name, version = system or (os.uname().sysname, os.uname().release)
        return 24 if name == 'Darwin' and int(version.partition('.')[0]) >= 25 else 8
    if env.get('COLORTERM') in ('truecolor', '24bit') or DEEP_TERMS.match(term) or \
            not inner and (program in DEEP_PROGRAMS or env.get('LC_TERMINAL') == 'iTerm2' or env.get('WT_SESSION') or env.get('WSL_DISTRO_NAME') and term == 'xterm-256color'):
        return 24
    return 8 if inner or '256' in term or term == 'xterm' else 4        # Docker and PuTTY call themselves xterm, and today everything with this name knows 256 colours.


def asked(env):
    """What the terminal has said about its ground and the width of its blocks, see lattora_ask."""
    ground_, _, width = env.get('LATTORA_TERMINAL', '').partition(' ')
    return ground_ if ground_ in ('light', 'dark') else '', width == '2'


def abilities(stream, env):
    """(the depth of its colours: 24, 8, 4 or 0 bits, does it show more than ASCII). The console of Linux has only a few of the signs."""
    unicode = 'utf' in (stream.encoding or 'ascii').lower() and (env.get('LC_ALL') or env.get('LANG')) not in ('C', 'POSIX') and env.get('TERM') != 'linux' and not asked(env)[1]
    return depth_of(env), unicode


def few_signs(env):
    """The old console of Windows has only the halves of a cell in its font. A new Windows Terminal looks the same from inside WSL if Ubuntu was opened
    in the start menu, but it says what its ground is."""
    return bool(env.get('WSL_DISTRO_NAME') and env.get('TERM') == 'xterm-256color' and not any(env.get(name) for name in ('WT_SESSION', 'TERM_PROGRAM', 'COLORTERM'))
                and not asked(env)[0])


def ground(env):
    """'light' or 'dark' if somebody says so, else '': then the colours can be read on both."""
    if env.get('LATTORA_THEME') in ('light', 'dark'):
        return env['LATTORA_THEME']
    last = env.get('COLORFGBG', '').split(';')[-1]
    return asked(env)[0] or ('light' if last in ('7', '15') else 'dark' if last else '')


def lightness(red, green, blue):
    return .3 * red + .6 * green + .1 * blue


def light_sign(light, behind, dark, unicode):
    """Without colours, or without the signs for half a cell, only the light of a cell can be shown: how far it is from the ground."""
    share, signs = abs(light - behind) / (225 - behind if dark else behind - 60), ' ░▒▓█' if unicode else ' .:-=+*#@'
    return signs[min(len(signs) - 1, int(share * len(signs) * 1.15 + .35))]


# With few colours: the code and the tone of the ramps that it stands for. Chosen by hand, because the nearest numbers fall into greys and browns.
# The 16 colours are different in every terminal; on a light ground black, cyan and light cyan are the three sides of a block.
NEAR = {(8,'dark'): '234,19,36,43 236,26,46,60 236,30,60,72 237,44,76,92 23,24,66,64 23,34,95,90 30,46,134,123 36,64,168,151 79,114,209,189 158,165,228,214 195,225,248,242 137,135,112,78 179,214,172,110 222,246,205,140 131,150,65,62 167,217,83,79',
        (8,'light'): '254,232,232,224 252,212,216,207 250,188,199,193 23,18,78,72 30,36,112,102 36,55,145,131 79,86,186,166 158,165,222,208 223,230,200,155 179,210,150,70 180,202,166,124 137,184,133,75 130,169,102,27 167,196,62,58',
        (4,'dark'): '30,8,14,16 90,70,84,88 36,30,130,125 96,125,220,200 97,240,248,246 33,190,140,70 93,250,215,140 31,205,70,66',
        (4,'light'): '37,206,211,204 30,20,80,73 36,32,112,102 96,75,175,155 97,190,236,224 33,220,172,100 31,196,62,58'}
REDS = 131, 167, 31


def nearest(colour, kind):
    """The code for a colour with 256 or 16 colours. Red says that something is wrong, so only a red gets it: never the orange of power."""
    red, green, blue = colour
    is_red = red - green > 2 * max(0, green - blue)
    return min((item for item in near(kind) if is_red or item[0] not in REDS), key=lambda item: sum((one - other) ** 2 for one, other in zip(colour, item[1:])))[0]


@lru_cache(None)
def near(kind):
    return [tuple(map(int, item.split(','))) for item in NEAR[kind].split()]


# The letters and the mark, in units that are as wide as they are high. A character is one unit wide and two high.
LETTERFORMS = {'L':('X...','X...','X...','X...','X...','X...','XXXX'), 'a':('....','....','.XXX','X..X','X..X','X..X','.XXX'),
               'tt':('.......','.X..X..','XXXXXXX','.X..X..','.X..X..','.X..X..','.XX.XX.'), 'o':('....','....','.XX.','X..X','X..X','X..X','.XX.'),
               'r':('...','...','.XX','X..','X..','X..','X..')}
MARK = ('X.X.X...','X.X.X...','X.X.XXXX','X.X.....','X.XXXXXX','X.......','XXXXXXXX')


def rows_of(forms):
    """Letters or the mark as rows of characters. Seven units stand on the lowest row, so the first row is half empty."""
    lines = ['.' * sum(len(form[0]) + 1 for form in forms)] + ['.'.join(form[row] for form in forms) + '.' for row in range(7)]
    return [''.join(' ▀▄█'[(upper == 'X') + 2 * (lower == 'X')] for upper, lower in zip(*lines[row:row + 2])).rstrip() for row in range(0, 8, 2)]


NAME_ROWS, MARK_ROWS = rows_of([LETTERFORMS[letter] for letter in ('L', 'a', 'tt', 'o', 'r', 'a')]), rows_of([MARK])


# The themes of the app

# One meaning for each colour in every theme: `low` to `high` is a placed VM, `warm` is power, `error` only an error, `off` is a dark host.
COLOURS = {
    'cloudsim': dict(ground='#0d171b', panel='#1b3640', line='#2c505c', text='#e6eeee', muted='#8d9b9f', dim='#54666d', low='#2a7d73', high='#72d1bd',
                     bright='#d6fff5', warm='#f2c179', off='#13222a', ink='#0d171b', error='#ff8f86', raised='#132b34'),
    'cloudsim-ember': dict(ground='#17110f', panel='#3a2b25', line='#574138', text='#f3eae4', muted='#a8978d', dim='#6b5a51', low='#4f7f6b', high='#a8d8b4',
                           bright='#eefff0', warm='#f0b26b', off='#231a17', ink='#17110f', error='#ff958c', raised='#2a1f1b'),
    'cloudsim-paper': dict(ground='#f6f3ec', panel='#d9ddd3', line='#b9c3b9', text='#22302f', muted='#62706d', dim='#7f8a84', low='#9ccabf', high='#267a6f',
                           bright='#0c3f39', warm='#a9661b', off='#eae6dc', ink='#f6f3ec', error='#a8352b', raised='#eae6db')}
NAMES = {'cloudsim': 'Harbor', 'cloudsim-ember': 'Ember', 'cloudsim-paper': 'Paper'}


def theme_for(chosen, env):
    """The theme that the user has chosen, or else the one that fits the ground of the terminal."""
    return chosen if chosen in list(COLOURS) else 'cloudsim-paper' if ground(env) == 'light' else 'cloudsim'


# On a ground that nobody knows, as in a shell. None is the colour of the terminal itself.
READABLE = {'accent': ((50, 160, 136), 36), 'good': ((79, 160, 67), 32), 'bad': ((217, 83, 79), 31), 'muted': ((125, 139, 143), 90)}
EITHER = dict(ground=None, panel='#74848a', line='#74848a', text=None, muted='#7d8b8f', dim='#7d8b8f', low='#2f8f83', high='#32a088', bright='#2f8f83', warm='#d09a50', off='#56646a',
              ink=None, error='#d9534f', faint='#a08a66')


@lru_cache(4096)
def mix(one, two, share):
    """A colour between two others."""
    share = max(0, min(16, round(share * 16))) / 16
    a, b = ([int(colour[i:i + 2], 16) for i in (1, 3, 5)] for colour in (one, two))
    return '#' + ''.join(f'{round(x + (y - x) * share):02x}' for x, y in zip(a, b))


# The app also has text and a painted ground, which the pictures above do not have. The numbers are those of the 256 colours; the first 16 are the 16 colours.
ALSO = {(8, 'dark'): dict(ground=233, text=255, muted=247, dim=241, error=210), (8, 'light'): dict(ground=255, text=236, muted=242, dim=245, warm=130, faint=180, error=124),
        (4, 'dark'): dict(ground=0, raised=8, text=15, muted=7, dim=8, faint=3, error=9), (4, 'light'): dict(ground=15, raised=7, text=0, muted=8, dim=8, warm=3, faint=11, error=1)}
VMS = {(8, 'dark'): (30, 36, 79), (8, 'light'): (79, 36, 30), (4, 'dark'): (6, 14), (4, 'light'): (14, 6)}       # From the smallest to the largest.


@lru_cache(65536)
def number(colour, depth, theme):
    """The number of a colour of the app on a terminal with 256 or 16 colours."""
    c, kind = COLOURS[theme], (depth, 'light' if theme == 'cloudsim-paper' else 'dark')
    name = next((name for name in ALSO[kind] if {**c, 'faint': mix(c['ground'], c['warm'], .45)}[name] == colour), None)
    if name:
        return ALSO[kind][name]
    step = next((step for step in range(17) if mix(c['low'], c['high'], step / 16) == colour), None)
    if step is not None:
        return VMS[kind][min(len(VMS[kind]) - 1, step * len(VMS[kind]) // 16)]
    code = nearest([int(colour[at:at + 2], 16) for at in (1, 3, 5)], kind)
    return code if depth == 8 else code - 30 if code < 38 else code - 82


# What a terminal without UTF-8 gets. Every sign is as wide as the one that it stands for.
PLAIN = {**dict.fromkeys(map(ord, '█▆▇▊▉▛▜▙▟'), '#'), **dict.fromkeys(map(ord, '▄'), '='), **dict.fromkeys(map(ord, '▁▂▃▖▗'), '_'), **dict.fromkeys(map(ord, '▀▔▘▝'), '"'), **dict.fromkeys(map(ord, '▌▐▍▎▏▕▋'), '|'), **dict.fromkeys(map(ord, '▚▞▅░▒▓'), ':'),
         **dict(zip(map(ord, '━─╸╺│┃✓√·…–‹›←→↑↓×═║╾✗•'), '=--=||++-~-<><>^vx=|=x*')), **dict(zip(map(ord, '┤└╭╮╰╯┌┐┘┏┓┗┛╔╗╚╝®'), "++..''..'######## "))}

# The same for the old console of Windows: its font has the signs of the DOS code pages.
HALVES = {**dict.fromkeys(map(ord, '▆▇▊▉▛▜▙▟▋'), '█'), **dict.fromkeys(map(ord, '▁▂▃▅▖▗'), '▄'), **dict.fromkeys(map(ord, '▔▘▝'), '▀'), **dict.fromkeys(map(ord, '▍▎▏'), '▌'), ord('▕'): '▐',
          **dict.fromkeys(map(ord, '▚▞'), '▒'), **dict(zip(map(ord, '━╸╺╾┃✓✗╭╮╰╯┏┓┗┛'), '════║√×┌┐└┘╔╗╚╝')), **dict.fromkeys(range(0x2800, 0x2900), '•')}


def plain(text):
    return text if text.isascii() else ''.join(sign if sign.isascii() else PLAIN.get(ord(sign), '?') for sign in text)


def halves(text):
    return text if text.isascii() else text.translate(HALVES)
