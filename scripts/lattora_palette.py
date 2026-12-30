"""The colours of the three themes, how an old terminal shows them, and the mark with the name."""
from functools import lru_cache


# One meaning for each colour in every theme: `low` to `high` is a placed VM, `warm` is power, `error` only an error, `off` is a dark host.
COLOURS = {
    'cloudsim': dict(ground='#0d171b', panel='#1b3640', line='#2c505c', text='#e6eeee', muted='#8d9b9f', dim='#54666d', low='#2a7d73', high='#72d1bd',
                     bright='#d6fff5', warm='#f2c179', off='#13222a', ink='#0d171b', error='#ff8f86', raised='#132b34'),
    'cloudsim-ember': dict(ground='#17110f', panel='#3a2b25', line='#574138', text='#f3eae4', muted='#a8978d', dim='#6b5a51', low='#4f7f6b', high='#a8d8b4',
                           bright='#eefff0', warm='#f0b26b', off='#231a17', ink='#17110f', error='#ff958c', raised='#2a1f1b'),
    'cloudsim-paper': dict(ground='#f6f3ec', panel='#d9ddd3', line='#b9c3b9', text='#22302f', muted='#62706d', dim='#7f8a84', low='#9ccabf', high='#22776a',
                           bright='#0c3f39', warm='#a9661b', off='#eae6dc', ink='#f6f3ec', error='#a8352b', raised='#eae6db')}


@lru_cache(4096)
def mix(one, two, share):
    """A colour between two others."""
    share = max(0, min(16, round(share * 16))) / 16
    a, b = ([int(colour[i:i + 2], 16) for i in (1, 3, 5)] for colour in (one, two))
    return '#' + ''.join(f'{round(x + (y - x) * share):02x}' for x, y in zip(a, b))


@lru_cache(4096)
def fit(colour):
    """The nearest of the 256 colours of an old terminal. A wrong hue hurts more than a wrong brightness: a dark brown becomes grey, never red."""
    def parts(red, green, blue):
        light = .3 * red + .59 * green + .11 * blue
        return light, 2 * (red - light), 2 * (blue - light)
    steps = (0, 95, 135, 175, 215, 255)
    given = [int(colour[at:at + 2], 16) for at in (1, 3, 5)]
    choices = [(8 + 10 * grey,) * 3 for grey in range(24)] + [(255,) * 3]
    if max(given) - min(given) >= 48:
        choices = [(red, green, blue) for red in steps for green in steps for blue in steps]
    wanted = parts(*given)
    return '#%02x%02x%02x' % min(choices, key=lambda choice: sum((one - other) ** 2 for one, other in zip(parts(*choice), wanted)))


# With 16 colours nothing is near enough, so each tone is chosen by hand: its number in the terminal. A blend gets the number of the tone that it is nearest to.
SIXTEEN = {'cloudsim': dict(ground=0, off=0, raised=8, panel=8, line=8, text=15, muted=7, dim=8, low=6, high=14, bright=15, warm=11, faint=3, error=9),
           'cloudsim-ember': dict(ground=0, off=0, raised=8, panel=8, line=8, text=15, muted=7, dim=8, low=2, high=10, bright=15, warm=11, faint=3, error=9),
           'cloudsim-paper': dict(ground=15, off=7, raised=7, panel=7, line=7, text=0, muted=8, dim=8, low=14, high=6, bright=0, warm=3, faint=11, error=1)}
STANDARD = ('#000000', '#aa0000', '#00aa00', '#aa5500', '#0000aa', '#aa00aa', '#00aaaa', '#aaaaaa', '#555555', '#ff5555', '#55ff55', '#ffff55', '#5555ff', '#ff55ff', '#55ffff', '#ffffff')
# The same with 256 colours where the nearest colour does not keep tones apart: the VMs from low to high, and the faint bars.
VMS = {'cloudsim': ('#5f8787', '#5faf87', '#5fafaf', '#87d7af'), 'cloudsim-ember': ('#5f875f', '#87af87', '#87af5f', '#afd7af'), 'cloudsim-paper': ('#87d7af', '#87af87', '#5f8787', '#005f5f')}
FAINT = {'cloudsim': '#87875f', 'cloudsim-ember': '#87875f', 'cloudsim-paper': '#d7af87'}


@lru_cache(65536)
def shown(colour, depth, theme):
    """The colour that a terminal with 16 or 256 colours shows instead."""
    c, numbers = COLOURS[theme], SIXTEEN[theme]
    tones, share = {**c, 'faint': mix(c['ground'], c['warm'], .45)}, next((step / 16 for step in range(17) if mix(c['low'], c['high'], step / 16) == colour), None)
    if depth == 256:
        return VMS[theme][round(3 * share)] if share is not None else FAINT[theme] if colour == tones['faint'] else fit(colour)
    if share is not None:
        return STANDARD[numbers['high' if share >= .5 else 'low']]
    given = [int(colour[at:at + 2], 16) for at in (1, 3, 5)]
    away = lambda name: sum((value - int(tones[name][at:at + 2], 16)) ** 2 for value, at in zip(given, (1, 3, 5)))
    exact = next((name for name in numbers if tones[name] == colour), None)         # A blend never gets the colour of a text.
    return STANDARD[numbers[exact or min(numbers.keys() - {'text', 'muted', 'dim'}, key=lambda name: (away(name), name))]]


# What a terminal without UTF-8 gets. Every sign is as wide as the one that it stands for.
PLAIN = {**dict.fromkeys(map(ord, '█▆▇▊▉▛▜▙▟'), '#'), **dict.fromkeys(map(ord, '▄▁▂▃▖▗'), '_'), **dict.fromkeys(map(ord, '▀▔▘▝'), '"'), **dict.fromkeys(map(ord, '▌▐▍▎▏▕▋'), '|'), **dict.fromkeys(map(ord, '▚▞▅░▒▓'), ':'),
         **dict(zip(map(ord, '━─╸╺│┃✓√·…–‹›←→↑↓×'), '=--=||++-~-<><>^vx'))}


def plain(text):
    return text if text.isascii() else ''.join(sign if sign.isascii() else PLAIN.get(ord(sign), '?') for sign in text)


# In a shell the ground belongs to the user. These tones can be read on a dark one and on a light one; None is the colour of the terminal itself.
EITHER = dict(ground=None, panel='#74848a', line='#74848a', text=None, muted='#7d8a8e', dim='#7d8a8e', low='#2f8f83', high='#57b3a3', bright='#2f8f83', warm='#d09a50', off='#56646a',
              ink=None, error='#d9635a', faint='#a08a66')


def ground(env):
    """'dark', 'light' or '' if nobody knows: what a terminal says about its ground, or what the user has set."""
    if env.get('LATTORA_THEME') in ('dark', 'light'):
        return env['LATTORA_THEME']
    last = env.get('COLORFGBG', '').rpartition(';')[2]
    return ('light' if int(last) in (7, 15) else 'dark') if last.isdigit() and int(last) < 16 else ''


NAMES = {'cloudsim': 'Harbor', 'cloudsim-ember': 'Ember', 'cloudsim-paper': 'Paper'}
MARK = ('█ █ █▄', '█ █▄▄▄', '█▄▄▄▄▄')
LETTERS = {'L': ('█   ', '█   ', '█▄▄▄'), 'a': ('    ', '▄▀▀█', '▀▄▄█'), 't': ('█  ', '█▀▀', '▀▄▄'), 'o': ('    ', '▄▀▀▄', '▀▄▄▀'), 'r': ('   ', '█▄▀', '█  ')}


def name(text='Lattora'):
    """The three rows of the name in large letters."""
    return [' '.join(LETTERS[letter][row] for letter in text) for row in range(3)]
