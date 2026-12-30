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


NAMES = {'cloudsim': 'Harbor', 'cloudsim-ember': 'Ember', 'cloudsim-paper': 'Paper'}
MARK = ('█ █ █▄', '█ █▄▄▄', '█▄▄▄▄▄')
LETTERS = {'L': ('█   ', '█   ', '█▄▄▄'), 'a': ('    ', '▄▀▀█', '▀▄▄█'), 't': ('█  ', '█▀▀', '▀▄▄'), 'o': ('    ', '▄▀▀▄', '▀▄▄▀'), 'r': ('   ', '█▄▀', '█  ')}


def name(text='Lattora'):
    """The three rows of the name in large letters."""
    return [' '.join(LETTERS[letter][row] for letter in text) for row in range(3)]
