"""The packing as a picture: hosts are towers, VMs are blocks in them, and a host without a VM goes dark.

Everything is drawn with block characters on a grid of 2 x 8 points for each character cell, so that it looks the same in every terminal. Nothing
here knows Textual or a file: it gets hosts, VMs and places, and gives rows of (text, colour, background, bold).
"""
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import accumulate, groupby
from math import ceil, pi, sin

from lattora_palette import light_sign, lightness, mix

QUADRANTS = ' ▘▝▀▖▌▞▛▗▚▐▜▄▙▟█'       # Bits: 1 top left, 2 top right, 4 bottom left, 8 bottom right.
LOWER = ' ▁▂▃▄▅▆▇█'
FIT = 0.3                              # Seconds that a block needs to fall into its place.
MOVE = 0.42                            # Seconds that a block needs to change its host.
DARK = 0.55                            # Seconds until an empty host is dark.
MOVING_BLOCKS = 1500                   # With more VMs than this the new placement appears at once.


@lru_cache(65536)
def cell(ground, *points):
    """(character, colour, background) of one character cell from its 2 x 8 points, given in rows."""
    left, right = points[::2], points[1::2]
    if left == right:
        parts = [[colour, len(list(same))] for colour, same in groupby(left)]
        while len(parts) > 2:       # A cell has only two colours: the smallest part goes to its larger neighbour.
            least = min(range(len(parts)), key=lambda index: parts[index][1])
            near = max((index for index in (least - 1, least + 1) if 0 <= index < len(parts)), key=lambda index: parts[index][1])
            parts[near][1] += parts.pop(least)[1]
        if len(parts) == 1:
            return ' ', parts[0][0], parts[0][0]
        return LOWER[parts[1][1]], parts[1][0], parts[0][0]
    four = left[2], right[2], left[5], right[5]
    often = sorted(set(four), key=lambda colour: (-four.count(colour), colour))
    if len(often) == 1:
        return ' ', often[0], often[0]
    back = ground if ground in often else often[0]
    fore = next(colour for colour in often if colour != back)
    return QUADRANTS[sum(1 << bit for bit, colour in enumerate(four) if colour != back)], fore, back


class Canvas:
    """A picture with 2 points in the width and 8 in the height of every character cell."""
    def __init__(self, columns, rows, c):
        self.columns, self.rows, self.ground, self.signs = columns, rows, c['ground'], c.get('signs', 'halves')
        self.width, self.height = 2 * columns, 8 * rows
        self.points = [[self.ground] * self.width for _ in range(self.height)]
        self.words = {}

    def whole(self, points):
        """A cell without the signs for a part of it: the colour that has the most of it, or only its light."""
        if self.signs == 'colours':
            most = max(dict.fromkeys(points), key=points.count)
            return ' ', most, most
        light = sum(lightness(*map(lambda at: int(colour[at:at + 2], 16), (1, 3, 5))) for colour in points) / len(points)
        behind = lightness(*(int(self.ground[at:at + 2], 16) for at in (1, 3, 5)))
        return light_sign(light, behind, behind < 128, self.signs == 'shades'), self.ground, self.ground

    def box(self, x, y, width, height, colour):
        left, right = max(0, round(x)), min(self.width, round(x) + round(width))
        if right > left:
            for row in self.points[max(0, round(y)):max(0, min(self.height, round(y) + round(height)))]:
                row[left:right] = [colour] * (right - left)

    def write(self, column, row, text, colour, bold=False):
        """Text on the picture. Its background is the picture below it."""
        for offset, character in enumerate(text):
            if 0 <= column + offset < self.columns and 0 <= row < self.rows:
                self.words[row, column + offset] = character, colour, bold

    def lines(self):
        for row in range(self.rows):
            rows, found = self.points[8 * row:8 * row + 8], []
            for column, points in enumerate(zip(*(part for line in rows for part in (line[::2], line[1::2])))):
                word = self.words.get((row, column))
                found.append((word[0], word[1], points[6], word[2]) if word else (*(cell(self.ground, *points) if self.signs == 'halves' else self.whole(points)), False))
            yield [(''.join(part[0] for part in parts), *style) for style, parts in ((style, list(parts)) for style, parts in groupby(found, lambda part: part[1:]))]


@dataclass
class Tower:
    x: int              # In half cells, as `width`.
    foot: int           # The first point below the tower, in eighths of a row, as `height`.
    width: int
    height: int
    label: int | None   # The character row below it, if there is room for one.


def towers(sizes, columns, rows, labelled=True):
    """A place for each host. The heights are to scale, so a block of one size is equally high in every host. The names go before the towers do. None: too many hosts."""
    count, best = len(sizes), None
    if not count or columns < 4 or rows < 3:
        return None
    for shelves in range(1, rows // 2 + 1):
        each = ceil(count / shelves)
        pitch = min(2 * columns // each, 42)
        pitch -= pitch % 2 if pitch > 3 else 0      # Whole character cells, so that no cell needs three colours.
        width = pitch - (2 if pitch > 3 else 1)
        labels = labelled and width >= 8
        largest = [max(sizes[start:start + each]) for start in range(0, count, each)]
        free = rows - len(largest) * (3 if labels else 1) + (1 if labels else 0)
        if width < 1 or free < 2 * len(largest):
            continue
        score = min(width * 4.25, 18 * free * max(largest) / sum(largest) / 3)
        if best is None or score > best[0]:
            best = score, each, pitch, width, labels, largest, free
    if best is None:
        return towers(sizes, columns, rows, False) if labelled else None
    _, each, pitch, width, labels, largest, free = best
    found, top, whole, given = [], 0, sum(largest), 0
    for level, most in enumerate(largest):
        high = max(1, round(free * (sum(largest[:level + 1])) / whole) - given)
        given += high
        for place, size in enumerate(sizes[level * each:(level + 1) * each]):
            tall = max(4, round(8 * high * size / most))
            found.append(Tower(place * pitch, 8 * (top + high), width, tall - tall % 4 if tall > 8 else tall, top + high + 1 if labels else None))
        top += high + (3 if labels else 1)
    return found


def apart(found):
    """Is there a gap of a whole character between these towers?"""
    return bool(found) and (len(found) == 1 or found[1].x - found[0].x > 3)


def stack(tower, capacity, wanted):
    """(top, height) of the blocks in one tower, from the bottom to the top. Together they are as high as the tower is full, and never higher than it.
    Each block has a line of its own if there are enough of them; else the thinnest ones share one."""
    whole = sum(wanted)
    end = min(tower.height, max(1, round(tower.height * whole / capacity))) if capacity else 1
    tops = [round(end * used / whole) if whole else end for used in accumulate(wanted)]
    if len(tops) <= end:
        for place in range(len(tops)):
            tops[place] = max(tops[place], tops[place - 1] + 1 if place else 1)
        tops = [min(top, end - (len(tops) - 1 - place)) for place, top in enumerate(tops)]
        return [(tower.foot - top, top - low) for low, top in zip([0, *tops], tops)]
    lows = [min(low, end - 1) for low in (0, *tops[:-1])]
    return [(tower.foot - max(top, low + 1), max(top, low + 1) - low) for low, top in zip(lows, tops)]


@dataclass
class Placement:
    """What is drawn: hosts and VMs with their size in one resource, and the host of each VM. `places` is None while nothing is placed."""
    capacity: list
    sizes: list
    places: list | None = None
    shade: list = field(default_factory=list)       # 0 to 1 for each VM.
    names: list = field(default_factory=list)
    power: list = field(default_factory=list)       # Watts of each host, or empty.
    peak: float = 1
    empty: str = 'off'                              # What a host without a VM does: off, idle or waits.
    named: list = field(default_factory=list)       # The names of the hosts, or empty.
    real: list = field(default_factory=list)        # The part of each host that it really has, when it may promise more; else empty.
    load: list = field(default_factory=list)        # What the VMs of each host need of its CPU, in percent, if a host is overloaded. Then there is no power.
    crowded: bool = False                           # This resource is the CPU of such hosts, so what they do not have is drawn.

    def __post_init__(self):
        """What comes from a damaged file must fail here, where the run is read, and not while the window is drawn."""
        if not all(value > 0 for value in self.capacity):
            raise ValueError('a host has no room')
        numbers = *self.capacity, *self.sizes, *self.shade, *self.power, *self.real, *self.load, self.peak
        if not all(type(value) in (int, float) and 0 <= value < 1e18 for value in numbers) or not all(isinstance(name, str) for name in (*self.names, *self.named)):
            raise ValueError('a size or a name of a host or VM is wrong')
        if self.places is not None and (len(self.places) != len(self.sizes) or not all(type(host) is int and 0 <= host < len(self.capacity) for host in self.places)):
            raise ValueError('a VM is on a host that does not exist')


class Picture:
    """The placement on a canvas of one size, and the way from the last placement to this one."""
    def __init__(self):
        self.now, self.towers, self.floor = None, None, 3          # The floor of a host in eighths of a row.
        self.boxes, self.used, self.tiled = {}, set(), False
        self.moves, self.switches, self.begin, self.landed, self.end = [], {}, 0, 0, 0
        self.size = None

    def show(self, placement, columns, rows, at, motion=True):
        """Draw this placement from the time `at` on. Blocks that were visible go to their new host; new ones fall in from above."""
        before, used, resized, known = self.boxes, self.used, self.size != (columns, rows), self.now is placement
        self.now, self.size = placement, (columns, rows)
        self.towers = towers(placement.capacity, columns, rows)
        self.boxes, self.used, self.moves, self.switches, self.begin, self.landed, self.end = {}, set(), [], {}, at, at, at
        if placement.places is None or not self.towers:
            if placement.places is not None:
                self.used = set(placement.places)
            return
        on = {}
        for vm, host in enumerate(placement.places):
            on.setdefault(host, []).append(vm)
        for host, vms in on.items():
            for place, (vm, (y, height)) in enumerate(zip(vms, stack(self.towers[host], placement.capacity[host], [placement.sizes[vm] for vm in vms]))):
                self.boxes[vm] = self.towers[host].x, y, self.towers[host].width, height, place, host
        # Blocks of a row and more are single tiles with a gap; thinner ones are layers that differ in their colour.
        self.tiled = all(height >= 12 for _, _, _, height, *_ in self.boxes.values())
        if self.tiled and len(set(placement.shade or ())) > 1:         # Two colours and a gap do not fit into one character.
            self.boxes = {vm: (x, round(y / 4) * 4, width, round((y + height) / 4) * 4 - round(y / 4) * 4, *more) for vm, (x, y, width, height, *more) in self.boxes.items()}
        self.used = set(on)
        if not motion or resized and (before or known) or len(self.boxes) > MOVING_BLOCKS:
            return
        order = sorted(self.boxes, key=lambda vm: (self.boxes[vm][5], -self.boxes[vm][1]))
        spread = min(.9, .035 * len(order))
        for place, vm in enumerate(order):
            old, new, start = before.get(vm), self.boxes[vm], at + spread * place / len(order)
            if old is None:
                self.moves.append((vm, None, new, start, FIT))
            elif old[:4] != new[:4]:
                self.moves.append((vm, old, new, start, MOVE))
        self.landed = self.end = max((start + length for *_, start, length in self.moves), default=at) + .12
        for host in range(len(self.towers)):
            if before and (host in used) != (host in self.used):
                times = [start + length for vm, old, new, start, length in self.moves if (old if host in used else new) and (old if host in used else new)[5] == host]
                self.switches[host] = (max if host in used else min)(times, default=at)
            elif not before and host not in self.used:
                self.switches[host] = self.end + .05 * (host % 12)
        self.end = max(self.end, *(time + DARK for time in self.switches.values())) if self.switches else self.end

    def moving(self, at):
        return at < self.end

    def draw(self, colours, at, marked=None):
        """A canvas with the picture at the time `at`. `marked` is the host that the user looks at."""
        c, now = colours, self.now
        canvas = Canvas(*self.size, c)
        if not self.towers:
            if now.capacity:
                self.tiles(canvas, c)
            return canvas
        for host, tower in enumerate(self.towers):
            life = self.life(host, at)
            slab = mix(c['off'], c['panel'], life)
            canvas.box(tower.x, tower.foot - tower.height, tower.width, tower.height, mix(slab, c['line'], .6) if host == marked else slab)
            watts = now.power[host] if now.power else 0
            power = .3 + .7 * watts / now.peak if host in self.used else .3         # The power of a host goes out with its light.
            canvas.box(tower.x, tower.foot, tower.width, self.floor if canvas.signs == 'halves' else 5, c['error' if now.load[host] > 100 else 'line'] if now.load else
                       mix(c['off'], c['warm'], power * life if now.places is not None else 0))
            if now.real and self.beside():          # The part of the host above its real cores, in the gap beside it.
                beyond = round(tower.height * (1 - now.real[host]) / 4) * 4
                canvas.box(tower.x + tower.width, tower.foot - tower.height, 1, beyond, mix(c['line'], c['muted'], life))
            if tower.label is not None:
                self.label(canvas, c, host, tower, watts, life, at)
        landed, flying = {vm for vm, *_ in self.moves}, []
        for vm, box in self.boxes.items():
            if vm not in landed:
                self.block(canvas, c, vm, box, marked)
        for move in self.moves:
            box = self.on_the_way(move, at)
            if box:
                flying.append((move[0], box))
        for vm, box in flying:
            self.block(canvas, c, vm, box, marked)
        for host in range(len(self.towers)) if now.crowded and at >= self.landed else ():         # When the VMs have landed.
            self.missing(canvas, c, host)
        return canvas

    def missing(self, canvas, c, host):
        """A host is never drawn higher than it is. If its VMs need more CPU than it has, the top of the stack is that part of what they need, in rows of a sign, so that it is
        also seen without colours."""
        tower, load = self.towers[host], self.now.load[host]
        if load > 100:
            first, rows = (tower.foot - tower.height) // 8, max(1, ceil(tower.height / 8))
            for row in range(first, first + max(1, min(rows - 1, round(rows * (1 - 100 / load))))):
                canvas.box(tower.x, 8 * row, tower.width, 8, c['off'])
                canvas.write(tower.x // 2, row, missing_sign(c) * max(1, tower.width // 2), c['error'])

    def beside(self):
        return apart(self.towers)

    def life(self, host, at):
        """1: the host is on. 0: it is dark."""
        if self.now.places is None:
            return .55
        past = (at - self.switches[host]) / DARK if host in self.switches else 1
        on = max(0, min(1, past))
        return on if host in self.used else (1 - on) + on * (.8 if self.now.empty == 'idle' else 0)

    @staticmethod
    def on_the_way(move, at):
        vm, old, new, start, length = move
        share = (at - start) / length
        x, y, width, height, place, host = new
        if old is None:
            if share <= 0:
                return None
            if share < 1:
                return x, y - (y + height) * (1 - share * share), width, height, place, host
            after = (at - start - length) / .12         # One small bounce.
            return (x, y - (4 * sin(pi * after) if after < 1 and height > 6 else 0), width, height, place, host)
        share = max(0, min(1, share))
        smooth = share * share * (3 - 2 * share)
        far = min(20, abs(x - old[0]) / 2)
        return (old[0] + (x - old[0]) * smooth, old[1] + (y - old[1]) * smooth - far * sin(pi * share), old[2] + (width - old[2]) * smooth,
                old[3] + (height - old[3]) * smooth, place, host if share > .5 else old[5])

    def block(self, canvas, c, vm, box, marked):
        x, y, width, height, place, host = box
        now, gap = self.now, 4 if self.tiled else 0
        shade = now.shade[vm] if now.shade else .5
        colour = mix(c['low'], c['high'], shade if self.tiled else .15 + .55 * shade + (.3 if place % 2 else 0))
        if marked is not None and host == marked:
            colour = mix(colour, c['bright'], .45)
        canvas.box(x, y + gap, width, height - gap, colour)
        columns, name = width // 2, now.names[vm] if vm < len(now.names) else ''
        if name and self.tiled and columns >= 7:
            row = round((y + gap + (height - gap) / 2) / 8 - .5)
            if 8 * row >= y + gap and 8 * row + 8 <= y + height:
                name = name if len(name) <= columns - 2 else name[:columns - 3] + '…'
                canvas.write(round(x) // 2 + 1, row, name, c['ink'])

    def label(self, canvas, c, host, tower, watts, life, at):
        columns, column = tower.width // 2, tower.x // 2
        waiting = self.now.places is None
        value = '' if waiting or host not in self.used and at < self.switches.get(host, at) else f'{watts:,.0f} W' if host in self.used or self.now.empty == 'idle' else 'off'
        load = self.now.load[host] if self.now.load and host in self.used else 0
        value, over = f'{load:,} %' if load else value, load > 100
        short = value.removesuffix(' W').replace(' %', '%')
        named, name = self.now.named[host] if self.now.named else '', str(host + 1)
        if named and len(named) + len(short) < columns:
            name = named
        if len(name) + len(value) + 2 > columns:
            value = short
        if over and len(name) + len(value) >= columns:          # What is wrong counts more than where: the mouse and the list say that.
            name = ''
        canvas.write(column, tower.label, name[:columns], c['muted'] if host in self.used else c['dim'])
        if len(name) + len(value) < columns + over and (self.now.power or self.now.load):
            canvas.write(column + columns - len(value), tower.label, value, c['error'] if over else c['muted'] if load else c['warm'] if value != 'off' and life == 1 else c['dim'], over)

    def tiles(self, canvas, c):
        """More hosts than towers fit: one tile for each host, the brighter the fuller."""
        now, count = self.now, len(self.now.capacity)
        wide, high, shared = tile_size(count, canvas.width, canvas.height, canvas.signs)
        held, most, each, gap = [0] * ceil(count / shared), [0] * ceil(count / shared), canvas.width // wide, 2 if wide > 2 else 0
        for host, capacity in enumerate(now.capacity):
            most[host // shared] += capacity
        for vm, host in enumerate(now.places or ()):
            held[host // shared] += now.sizes[vm]
        used, over = {host // shared for host in now.places or ()}, {host // shared for host, load in enumerate(now.load) if now.crowded and load > 100}
        for tile in range(len(held)):
            row, place = divmod(tile, each)
            colour = mix(c['low'], c['high'], held[tile] / most[tile] if most[tile] else 0) if tile in used else c['off']
            canvas.box(place * wide, row * high, wide - gap, high - (4 if wide > 2 else 0), mix(c['off'], c['panel'], .6) if now.places is None else c['error'] if tile in over else colour)
            if tile in over and high == 8:
                canvas.write(place * wide // 2, row, '!' * max(1, (wide - gap) // 2), c['ink'], True)

    def host_at(self, column, row):
        """The host under a character cell, or None."""
        for host, tower in enumerate(self.towers or ()):
            if tower.x <= 2 * column + 1 and 2 * column < tower.x + tower.width and tower.foot - tower.height <= 8 * row + 4 and 8 * row < tower.foot + 16:
                return host
        return None


def missing_sign(c):
    """What stands for CPU that a host does not have. Without colours it needs a sign that is no shade."""
    return '!' if c.get('grey') or c.get('signs') in ('shades', 'letters') else '▒'


def tile_size(count, width, height, signs='halves'):
    """(width, height, hosts in each) of the tiles for so many hosts. A tile is never smaller than what a terminal can show in a colour of its own."""
    sizes = [(wide, high) for wide, high in ((6, 8), (4, 8), (2, 8), (2, 4)) if wide <= width and high <= height and (high == 8 or signs == 'halves')] or [(2, 8)]
    wide, high = next((size for size in sizes if (width // size[0]) * (height // size[1]) >= count), sizes[-1])
    return wide, high, ceil(count / max(1, (width // wide) * (height // high)))


def day_lines(count, height, signs='halves'):
    """(from one line to the next, hosts in each line) of a day with so many hosts. A character shows two lines at the most, and without the signs for a half only one."""
    least = 4 if signs == 'halves' else 8
    shared = ceil(count / max(1, height // least))
    pitch = max(least, height // ceil(count / shared))
    return pitch - pitch % least, shared


def day(canvas, c, rows, horizon, gap=None):
    """Hosts from top to bottom, time from left to right. `rows` has for each host the (start, end, fullness) of the times with a VM on it."""
    pitch, shared = day_lines(len(rows), canvas.height, canvas.signs)
    thick = pitch - ((gap if gap is not None else 4 if pitch > 8 else 2) if pitch > 4 else 0)
    for line in range(ceil(len(rows) / shared)):
        y = line * pitch
        canvas.box(0, y, canvas.width, thick, c['off'])
        for start, end, full in sorted((part for parts in rows[line * shared:(line + 1) * shared] for part in parts), key=lambda part: part[2]):       # The fullest is on top.
            x = min(canvas.width - 2, 2 * round(start / horizon * canvas.width / 2))       # Whole characters: with the gap below, a cell has no room for a third colour.
            canvas.box(x, y, max(2, 2 * round(end / horizon * canvas.width / 2) - x), thick, mix(c['low'], c['high'], min(1, full)))


def curve(canvas, c, values, total):
    """The best value found so far: it can only fall. `values` has (evaluation, best)."""
    if not values:
        return
    low, high = min(value for _, value in values), max(value for _, value in values)
    room, position, last = canvas.height - 4, 0, values[0][1]
    for x in range(0, canvas.width, 2):          # Whole characters: two heights in one would need a third colour.
        limit = (x + 2) / canvas.width * total
        if values[position][0] > limit and position == 0 and x:
            continue
        while position + 1 < len(values) and values[position + 1][0] <= limit:
            position += 1
        if x / canvas.width * total > values[-1][0]:
            break
        last = values[position][1]
        height = 4 + round(room * (last - low) / (high - low)) if high > low else 4
        canvas.box(x, canvas.height - height, 2, height, mix(c['ground'], c['warm'], .45))


def busy(rows, horizon, parts):
    """The mean number of hosts with a VM on them, for each of so many equal parts of the time. `rows` as for `day`."""
    found = [0.0] * parts
    for start, end, *_ in (part for host in rows for part in host):
        first, last = start * parts / horizon, end * parts / horizon
        for place in range(int(first), min(parts, ceil(last))):
            found[place] += max(0, min(last, place + 1) - max(first, place))
    return found


def spaced(low, high, room):
    """(from one number of a scale to the next, the rows between them, its first number), so that the values from `low` to `high` fill these rows as well as they can. The numbers are equally far apart."""
    ways = []
    for step in (size * 10 ** zeros for zeros in range(6) for size in (1, 2, 5)):
        first = int(low / step) * step
        each = min(6, int((room - 1) * step / max(high - first, 1e-9)))
        if each:
            ways.append((high - first >= step, each > 1, each / step, -step, each, first))
    *_, step, each, first = max(ways)
    return -step, each, first


def servers(c, width, height, horizon, lines, moved='', reach=(), less=True):
    """How many servers are in use over the days, as rows of (text, tone). `lines`: the values of `day` without moves and, if there is one, with moves.
    The two lines differ in their shape and not only in their colour, and what is between them is the saving if moving saved something (`less`). The scale seldom starts at 0, so it has its numbers.
    `reach`: numbers of servers that must have room too, so that two pictures of one run have one scale."""
    signs = c.get('signs', 'halves') in ('halves', 'shades')
    shapes = (('─', '│', '╮', '╰', '╯', '╭'), ('━', '┃', '┓', '┗', '┛', '┏')) if signs else (('-', '|', '.', "'", "'", '.'), ('=', '#', '#', '#', '#', '#'))
    fill, edge, corner, ground = ('░', '┤', '└', '─') if signs else (':', '+', '+', '-')
    plot, room = max(1, width - 6), max(2, height - 3)
    found = [busy(rows, horizon, plot) for rows in lines]
    low, high = min([*map(min, found), *reach]), max([*map(max, found), *reach])
    step, each, first = spaced(low, high, room)
    room = ceil((high - first) * each / step) + 1
    row = lambda value: room - 1 - round((value - first) * each / step)
    cells = [[(' ', 'muted')] * plot for _ in range(room)]
    at = [[row(value) for value in values] for values in found]
    if len(at) == 2 and less:
        for x, (above, below) in enumerate(zip(*at)):
            for y in range(above, below + 1):
                cells[y][x] = fill, 'saving'
    for places, (flat, up, over, down, rise, top), tone in zip(at, shapes, ('muted', 'high')):
        for x, y in enumerate(places):
            before = places[x - 1] if x else y
            if y == before:
                cells[y][x] = flat, tone
                continue
            for between in range(min(y, before) + 1, max(y, before)):
                cells[between][x] = up, tone
            cells[before][x], cells[y][x] = (over if y > before else rise, tone), (down if y > before else top, tone)
    marks = {row(value): f'{value:,}' for value in range(first, ceil(high) + 1, step) if row(value) >= 0}
    for head, gap, long, without, name in (('Servers in use  ', '   ', 3, 'without moves', f'with moves{moved}'), ('Servers in use  ', '   ', 3, 'without moves', 'with moves'), ('Servers  ', '  ', 3, 'without moves', 'with moves'),
                                            ('', '  ', 3, 'without', 'with moves'), ('', ' ', 1, 'without', 'with moves'), ('', ' ', 1, 'stay', 'move')):         # In the most words that have room.
        legend = [(head, 'text')] * bool(head) + [(shapes[0][0] * long, 'muted'), (f' {without}', 'muted')]
        if len(at) == 2:
            legend += [(gap, 'muted'), (shapes[1][0] * long, 'high'), (f' {name}', 'muted')]
            if less:
                legend += [(gap, 'muted'), (fill * long, 'saving'), (' saved', 'muted')]
        if sum(len(text) for text, _ in legend) <= width:
            break
    days, axis = horizon / 86400000, [' '] * (width + 1)
    every = next((every for every in (1, 2, 7, 14, 30, 90) if plot / (days / every) >= 7), 365)
    before = width + 2
    for day in reversed(range(0, int(days) + 1, every)):            # From the right, where the last day stands at the edge: what has no room next to it is left out.
        text = f'day {day}' if day else '0'
        place = min(6 + round(plot * day / days), width - len(text))
        if place + len(text) + 2 <= before:
            axis[place:place + len(text)], before = text, place
    picture = [legend]
    for y, line in enumerate(cells):
        whole = [(f'{marks.get(y, ""):>4} {edge if y in marks else "│" if signs else "|"}', 'text' if y in marks else 'muted')]
        for sign, tone in line:
            if whole[-1][1] == tone and len(whole) > 1:
                whole[-1] = whole[-1][0] + sign, tone
            else:
                whole.append((sign, tone))
        picture.append(whole)
    return [*picture, [(f'     {corner}' + ground * plot, 'muted')], [(''.join(axis).rstrip(), 'muted')]], first


def filled(rows, ground, colour):
    """The rows of `servers` with a calm area in this colour for what is saved, and not with its signs: rows of (text, tone, ground)."""
    return [[(' ' * len(text), 'text', colour) if tone == 'saving' else (text, tone, ground) for text, tone in row] for row in rows]
