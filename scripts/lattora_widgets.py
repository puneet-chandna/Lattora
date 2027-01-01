"""The parts of the screens: pictures, lists, the line with the keys and a question."""
import time

from rich.cells import cell_len, set_cell_size
from rich.segment import Segment
from rich.style import Style
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.screen import ModalScreen
from textual.strip import Strip
from textual.widget import Widget
from textual.widgets import Button, Input, Static

import lattora_palette as palette
from lattora_palette import mix
import lattora_picture as picture
from lattora_run_text import scale


class Contained:
    """A part of a page. What it cannot draw leaves it empty, and its page says so; the app goes on."""
    def lost(self, error):
        if give_up := getattr(self.screen, 'give_up', None):
            self.app.call_later(give_up, error)

    def render_lines(self, crop):
        try:
            return super().render_lines(crop)
        except Exception as error:
            self.lost(error)
            return [Strip.blank(crop.width)] * crop.height

    def measured(self, measure, *values):
        try:
            return measure(*values)
        except Exception as error:
            self.lost(error)
            return 1

    def get_content_width(self, container, viewport):
        return self.measured(super().get_content_width, container, viewport)

    def get_content_height(self, container, viewport, width):
        return self.measured(super().get_content_height, container, viewport, width)


class Words(Contained, Static):
    """Text of a page."""


class Drawn(Contained, Widget):
    """A widget that paints rows of (text, colour, background, bold)."""
    rows = drawn = None

    def refresh(self, *regions, **more):
        self.rows = None
        return super().refresh(*regions, **more)

    @property
    def c(self):
        return self.app.colours

    def paint(self, width, height):
        return []

    def render_line(self, y):
        width, height = self.size
        if self.rows is None or self.drawn != self.size:
            self.drawn = self.size
            self.rows = [Strip([Segment(text, Style(color=colour, bgcolor=back, bold=bold)) for text, colour, back, bold in row]) for row in self.paint(width, height)]
        ground = Style(bgcolor=self.c['ground'])
        return self.rows[y].adjust_cell_length(width, ground) if y < len(self.rows) else Strip.blank(width, ground)


def cut(line, width):
    """The first cells of a line."""
    found = []
    for text, *more in line:
        found.append((text[:max(0, width)], *more))
        width -= len(text)
    return found


class Lattice(Drawn):
    """The hosts and their VMs. A new placement moves there from the last one."""
    class Looked(Message):
        def __init__(self, host): super().__init__(); self.host = host

    def __init__(self, **more):
        super().__init__(**more)
        self.picture, self.placement, self.marked, self.shown, self.day, self.swept = picture.Picture(), None, None, None, None, 0

    def on_mount(self):
        self.clock = self.set_interval(1 / 30, self.step, pause=True)

    def show(self, placement, how='move'):
        """`move`: the same VMs go to their new hosts. `fall`: other VMs, so they come from above. `still`: no movement, for a list that is being browsed."""
        if how == 'fall':
            self.picture.boxes, self.picture.used = {}, set()
        self.day, self.placement, self.shown, self.how = None, placement, None, how
        self.start()

    def show_day(self, rows, horizon, still=False):
        self.day, self.placement, self.swept = (rows, horizon), None, time.monotonic() if self.app.motion and not still else 0
        self.start()

    def show_servers(self, servers, still=False):
        """`servers`: what lattora_picture.servers draws, without the size."""
        self.show_day(servers, None, still)
        self.start()

    def start(self):
        self.clock.resume()
        self.refresh()

    def step(self):
        self.refresh()
        if not (self.day and time.monotonic() - self.swept < .7 or self.placement and (self.shown is None or self.picture.moving(time.monotonic()))):
            self.clock.pause()

    def paint(self, width, height):
        now = time.monotonic()
        if not width or not height:
            return []
        if self.day:
            return self.paint_day(width, height, now)
        if self.placement is None:
            return []
        if self.shown != (width, height):
            self.picture.show(self.placement, width, height, now, self.app.motion and self.how != 'still')
            self.shown = width, height
        return self.picture.draw(self.c, now, self.marked).lines()

    def paint_day(self, width, height, now):
        (rows, horizon), c = self.day, self.c
        if horizon is None and height < 8:         # So low, its scale would have one number and its lines no steps.
            return []
        if horizon is None:
            share = min(1, (now - self.swept) / .6)
            edge = 6 + round((width - 6) * (1 - (1 - share) ** 3))
            found, first = picture.servers(c, width, height - 1, *rows)
            found = ([[(text, c[tone], ground, False) for text, tone, ground in line] for line in picture.filled(found, c['ground'], mix(c['ground'], c['warm'], .25))] if c.get('signs', 'halves') == 'halves' else
                     [[(text, c['warm' if tone == 'saving' else tone], c['ground'], False) for text, tone in line] for line in found])
            found += [[(text, c['muted'], c['ground'], False)] for text in scale(first, width)]
            return [cut(line, edge) if share < 1 and y else line for y, line in enumerate(found)]
        canvas = picture.Canvas(width - 4, height - 1, c)
        picture.day(canvas, c, rows, horizon)
        share, (pitch, shared) = min(1, (now - self.swept) / .6), picture.day_lines(len(rows), canvas.height, canvas.signs)
        lines = -(-len(rows) // shared)
        edge = 2 * round(canvas.width / 2 * (1 - (1 - share) ** 3))
        if share < 1:
            end = lines * pitch
            canvas.box(edge, 0, canvas.width, end, c['ground'])
            canvas.box(edge, 0, 2, end, c['bright'])
        found = []
        for y, line in enumerate(canvas.lines()):
            at = (y * 8 + 3) // pitch if pitch >= 8 else None
            first = at is not None and at < lines and (at * pitch) // 8 == y - (pitch // 8 - 1) // 2
            found.append([(f'{at * shared + 1:>3} ' if first else '    ', c['dim'], c['ground'], False), *line])
        hours, marks = horizon / 3600000, [' '] * width
        if height * 8 > lines * pitch:
            for part in range(5):
                text = f'{hours * part / 4:g} h'
                at = 4 + min(round((width - 4) * part / 4), width - 4 - len(text))
                marks[at:at + len(text)] = text
        found.insert(min(len(found), (lines * pitch + 7) // 8), [(''.join(marks), c['muted'], c['ground'], False)])
        return found

    def shared(self):
        """How many hosts a line of a day or a tile stands for, in this size."""
        width, height, signs = 2 * self.size.width, 8 * self.size.height, self.c.get('signs', 'halves')
        if self.day:
            return picture.day_lines(len(self.day[0]), max(8, height - 8), signs)[1]
        return picture.tile_size(len(self.placement.capacity), width, height, signs)[2] if self.placement and self.placement.capacity else 1

    def on_resize(self):
        """What the words below say can depend on the size."""
        self.post_message(self.Looked(self.marked))

    def look(self, host):
        if host != self.marked:
            self.marked = host
            self.refresh()
            self.post_message(self.Looked(host))

    def on_mouse_move(self, event):
        if self.placement and self.placement.places is not None:
            self.look(self.picture.host_at(event.x, event.y))

    def on_leave(self):
        self.look(None)


class Curve(Drawn):
    """The best value of a search so far."""
    values, total = (), 1

    def paint(self, width, height):
        canvas = picture.Canvas(width, height, self.c)
        picture.curve(canvas, self.c, self.values, self.total)
        return canvas.lines()


class Progress(Drawn):
    """One thin line over the whole width. Without a known share it is only the track."""
    share = None

    def paint(self, width, height):
        c, full = self.c, 0 if self.share is None else round(2 * width * self.share)
        return [[('━' * (full // 2), c['high'], c['ground'], False), ('╸' if full % 2 else '', c['high'], c['ground'], False),
                 ('━' * (width - full // 2 - full % 2), c['panel'], c['ground'], False)]]


class Mark(Drawn):
    """The mark and the name."""
    def paint(self, width, height):
        c = self.c
        if not self.app.unicode:
            return [[], [('Lattora', c['text'], c['ground'], True)]]
        return [[(f'{mark:<11}', c['high'], c['ground'], False), (word, c['text'], c['ground'], False)] for mark, word in zip(palette.MARK_ROWS, palette.NAME_ROWS)]


class Choices(Drawn, can_focus=True):
    """A short list. Each row is (title, note, value, what it stands for); a row that stands for None is a heading."""
    class Chosen(Message):
        def __init__(self, choices, value): super().__init__(); self.choices, self.value = choices, value

    class Moved(Chosen):
        pass

    BINDINGS = [Binding('up', 'go(-1)', show=False), Binding('down', 'go(1)', show=False), Binding('enter', 'choose', show=False),
                Binding('home', 'edge(1)', show=False), Binding('end', 'edge(-1)', show=False)]

    def __init__(self, rows=(), **more):
        super().__init__(**more)
        self.items, self.at, self.top = list(rows), 0, 0
        self.first()

    def first(self):
        self.at = next((index for index, row in enumerate(self.items) if row[3] is not None), 0)

    def fill(self, rows):
        chosen = self.value
        self.items = list(rows)
        self.first()
        self.at = next((index for index, row in enumerate(self.items) if chosen is not None and row[3] == chosen), self.at)
        self.refresh()

    @property
    def value(self):
        return self.items[self.at][3] if self.at < len(self.items) else None

    def move(self, index):
        if index != self.at:
            self.at = index
            self.refresh()
            self.post_message(self.Moved(self, self.value))

    def action_go(self, by):
        index = self.at + by
        while 0 <= index < len(self.items) and self.items[index][3] is None:
            index += by
        if 0 <= index < len(self.items):
            self.move(index)
        elif len(self.items) > 1:
            self.action_edge(by)

    def action_edge(self, by):
        self.move(next(index for index in (range(len(self.items)) if by > 0 else reversed(range(len(self.items)))) if self.items[index][3] is not None))

    def action_choose(self):
        if self.value is not None:
            self.post_message(self.Chosen(self, self.value))

    def on_focus(self): self.refresh()
    def on_blur(self): self.refresh()

    def under(self, event):
        index = event.y + self.top
        return index if index < len(self.items) and self.items[index][3] is not None else None

    def on_mouse_scroll_down(self): self.action_go(1)
    def on_mouse_scroll_up(self): self.action_go(-1)

    def on_click(self, event):
        if (index := self.under(event)) is not None:
            self.move(index)
            self.action_choose()

    def paint(self, width, height):
        c = self.c
        if self.at < self.top + (1 if self.at else 0) or self.at >= self.top + height:
            self.top = max(0, min(self.at - 1 if self.at < self.top + 1 else self.at - height + 1, len(self.items) - height))
        self.top = max(0, min(self.top, len(self.items) - height))
        found = []
        for index, (title, note, value, meaning) in list(enumerate(self.items))[self.top:self.top + height]:
            here = index == self.at and meaning is not None
            if meaning is None:
                found.append([(title, c['muted'], c['ground'], False)])
                continue
            back = c['raised'] if here and self.has_focus else c['ground']
            room = width - 2
            size = cell_len(title)          # Some letters are two cells wide.
            value = value if size + len(value) + 3 <= room else ''
            note = note if size + len(note) + len(value) + 5 <= room else ''
            space = room - size - len(note) - len(value) - (2 if note else 0) - 1
            title = title if size < room else set_cell_size(title, room - 2) + '…'
            found.append([('▌ ' if here and self.has_focus else '  ', c['high'], back, False), (title, c['text'], back, here and self.has_focus),
                          ('  ' + note if note else '', c['muted'], back, False), (' ' * max(0, space), c['text'], back, False), (value + ' ', c['muted'], back, False)])
        for row, more in ((0, self.top > 0), (-1, self.top + height < len(self.items))):
            if more and found:
                used = sum(cell_len(part[0]) for part in found[row])
                found[row] = [*found[row], (' ' * (width - used - 1), c['text'], c['ground'], False), ('↑↓'[row], c['muted'], c['ground'], False)] if used < width else [*found[row][:-1], (found[row][-1][0][:-1] + '↑↓'[row], c['muted'], found[row][-1][2], False)]
        return found


class Option(Drawn, can_focus=True):
    """One of a few values. The arrow keys, the space bar and a click change it. Enter belongs to the page, as in a field."""
    class Changed(Message):
        pass

    BINDINGS = [Binding('left', 'turn(-1)', show=False), Binding('right,space', 'turn(1)', show=False)]

    def __init__(self, values, at=0, **more):
        super().__init__(**more)
        self.values, self.at = values, at

    def action_turn(self, by):
        self.at = (self.at + by) % len(self.values)
        self.refresh()
        self.post_message(self.Changed())

    def on_click(self): self.action_turn(1)
    def on_focus(self): self.refresh()
    def on_blur(self): self.refresh()

    def paint(self, width, height):
        c, text = self.c, self.values[self.at]
        return [[(f'‹ {text} ›' if self.has_focus else f'  {text}', c['text'], c['raised' if self.has_focus else 'ground'], False)]]


class Keys(Drawn):
    """What the keys do now. Each one can also be clicked."""
    def __init__(self, keys=(), **more):
        super().__init__(**more)
        self.keys, self.places = list(keys), []

    def set(self, *keys):
        self.keys = list(keys)
        self.refresh()

    def paint(self, width, height):
        c, row, at, self.places = self.c, [], 0, []
        keys = list(self.keys)
        while len(keys) > 1 and sum(len(key) + len(label) + 4 for key, label, _ in keys) - 3 > width:
            del keys[-2]
        for key, label, action in keys:
            size = len(key) + len(label) + 1
            self.places.append((at, at + size, action))
            row += [(key, c['text'], c['ground'], False), (' ' + label + '   ', c['muted'], c['ground'], False)]
            at += size + 3
        return [row]

    async def on_click(self, event):
        for start, end, action in self.places:
            if start <= event.x < end:
                await self.screen.run_action(action)


class Ask(ModalScreen):
    """One question with a safe answer first, or a question for a text."""
    BINDINGS = [Binding('escape', 'no', show=False), Binding('left', 'app.focus_previous', show=False), Binding('right', 'app.focus_next', show=False)]

    def __init__(self, title, text, yes, no='Back', field=None, danger=False):
        super().__init__()
        self.words, self.field, self.danger = (title, text, yes, no), field, danger

    def compose(self):
        title, text, yes, no = self.words
        with Vertical():
            yield Static(title, classes='ask-title', markup=False)
            yield Static(text, classes='ask-text', markup=False)
            if self.field is not None:
                yield Input(placeholder=self.field, id='ask-field', compact=True)
            with Horizontal():
                yield Button(no, id='back', compact=True)
                yield Button(yes, id='confirm', compact=True, variant='error' if self.danger else 'primary')

    def on_mount(self): self.query_one('#back' if self.field is None else '#ask-field').focus()
    def action_no(self): self.dismiss(None if self.field is not None else False)
    def on_input_submitted(self): self.answer()
    def answer(self): self.dismiss(True if self.field is None else self.query_one(Input).value.strip() or None)

    def on_button_pressed(self, event):
        self.answer() if event.button.id == 'confirm' else self.action_no()
