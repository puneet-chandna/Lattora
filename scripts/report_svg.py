"""Small SVG charts for `lattora report` (stdlib only).

Colours are CSS variables of the page, so a chart follows light and dark mode. The order of the series colours is
chosen for colour-blind readers; every chart also names its series in text. Each mark has a tooltip (`title`).
"""
from html import escape
import math

from statistics_validator import quantile

WIDTH, RIGHT = 760, 40
DOTS_UP_TO = 60
CHAR = 6.7          # average width of a 12 px letter in the system fonts, on the safe side


def number(value):
    """Coordinates with one digit, so that the same values always give the same text."""
    return f'{value:.1f}'.rstrip('0').rstrip('.') if value else '0'


def ticks(low, high, count=5):
    """Round tick values that cover low..high."""
    if high <= low:             # one value only: keep it in the middle
        space = abs(low) / 4 or 1
        low, high = low - space, high + space
    raw = (high - low) / count
    power = 10.0 ** math.floor(math.log10(raw))
    step = next(factor * power for factor in (1, 2, 2.5, 5, 10) if factor * power >= raw * 0.999)
    first, last = math.floor(low / step + 1e-9), math.ceil(high / step - 1e-9)
    exponent = math.floor(math.log10(step) + 1e-9)
    digits = max(0, (1 if round(step / 10.0 ** exponent, 3) == 2.5 else 0) - exponent)
    return [index * step for index in range(first, last + 1)], digits


def label(value, digits):
    return f'{value + 0.0:,.{digits}f}' if round(value, 9) else f'{0:.{digits}f}'


def text(x, y, value, anchor='start', kind='ink2', **more):
    extra = ''.join(f' {name.replace("_", "-")}="{entry}"' for name, entry in more.items())
    return f'<text x="{number(x)}" y="{number(y)}" text-anchor="{anchor}" class="{kind}"{extra}>{escape(str(value))}</text>'


def line(x1, y1, x2, y2, kind):
    return f'<line x1="{number(x1)}" y1="{number(y1)}" x2="{number(x2)}" y2="{number(y2)}" class="{kind}"/>'


def bar(x, y, width, height, colour, tip):
    return (f'<rect x="{number(x)}" y="{number(y)}" width="{number(max(width, 0))}" height="{number(height)}" rx="2" class="s{colour}">'
            f'<title>{escape(tip)}</title></rect>')


def dot(x, y, colour, tip, radius=4):
    return (f'<g><title>{escape(tip)}</title><circle cx="{number(x)}" cy="{number(y)}" r="10" class="hit"/>'
            f'<circle cx="{number(x)}" cy="{number(y)}" r="{number(radius)}" class="dot s{colour}"/></g>')


def svg(height, title, parts):
    return (f'<svg viewBox="0 0 {WIDTH} {number(height)}" role="img" aria-label="{escape(title, quote=True)}">'
            + ''.join(parts) + '</svg>')


def left_margin(names):
    return min(230, 24 + CHAR * max(map(len, names), default=0))


def legend(entries, y=14):
    """[(series number, name)] in one or more rows; returns the marks and the height they need."""
    parts, x = [], 8
    for colour, name in entries:
        width = 24 + CHAR * len(name)
        if x + width > WIDTH - 8:
            x, y = 8, y + 20
        parts += [f'<rect x="{number(x)}" y="{number(y - 10)}" width="11" height="11" rx="2" class="s{colour}"/>', text(x + 16, y, name)]
        x += width + 10
    return parts, y + 14


class Scale:
    """A linear horizontal axis below the rows of a chart."""

    def __init__(self, low, high, left, count=5):
        self.ticks, self.digits = ticks(low, high, count)
        self.left, self.right = left, WIDTH - RIGHT
        self.low, self.high = self.ticks[0], self.ticks[-1]

    def __call__(self, value):
        return self.left + (value - self.low) / (self.high - self.low) * (self.right - self.left)

    def axis(self, top, bottom, title):
        parts = []
        for value in self.ticks:
            x = self(value)
            parts += [line(x, top, x, bottom, 'axis' if abs(value) < 1e-12 else 'grid'),
                      text(x, bottom + 18, label(value, self.digits), 'middle')]
        return parts + [text((self.left + self.right) / 2, bottom + 40, title, 'middle')]


def stacked_bars(title, axis, rows, series, digits=1):
    """rows: [(name, [value per series])]. The total stands at the end of each bar."""
    left = left_margin([name for name, _ in rows])
    parts, top = legend([(index + 1, name) for index, name in enumerate(series)])
    scale = Scale(0, max([sum(values) for _, values in rows] + [0]) * 1.12 or 1, left)
    pitch, thick = 34, 20
    bottom = top + 6 + pitch * len(rows)
    parts += scale.axis(top, bottom, axis)
    for index, (name, values) in enumerate(rows):
        y, reached = top + 6 + pitch * index + (pitch - thick) / 2, 0
        parts.append(text(left - 10, y + thick / 2 + 4, name, 'end', 'ink'))
        for colour, (part, value) in enumerate(zip(series, values), 1):
            if value:
                start, end = scale(reached), scale(reached + value)
                parts.append(bar(start, y, max(end - start - 2, 0.8), thick, colour, f'{name}, {part}: {value:,.{digits}f}'))
                reached += value
        parts.append(text(scale(reached) + 6, y + thick / 2 + 4, f'{reached:,.{digits}f}'))
    return svg(bottom + 50, title, parts)


def jitter(index, count, room):
    """A fixed vertical offset, so that equal values do not hide each other."""
    return 0 if count < 2 else ((index * 7 % 5) - 2) * room / 5


def strips(title, axis, rows, digits=2, zero=False):
    """One row per name: a dot per value, or the quartiles for many values; then the mean and its interval.

    rows: [{'name', 'values': [(value, tooltip)], 'mean', 'low', 'high', 'note'}]; everything but the name may be missing.
    """
    left = left_margin([entry for row in rows for entry in (row['name'], row.get('note') or '')])
    numbers = [value for row in rows for value, _ in row.get('values', ())]
    numbers += [row[key] for row in rows for key in ('mean', 'low', 'high') if row.get(key) is not None] + ([0] if zero else [])
    if not numbers:
        return None
    space = (max(numbers) - min(numbers)) * 0.03
    scale = Scale(min(numbers) - (space if min(numbers) < 0 or not zero else 0), max(numbers) + (space if max(numbers) > 0 or not zero else 0), left)
    pitch, top = 44, 12
    bottom = top + pitch * len(rows)
    parts = scale.axis(top, bottom, axis)
    for index, row in enumerate(rows):
        y, values = top + pitch * index + pitch / 2, row.get('values', ())
        parts.append(text(left - 10, y + (0 if row.get('note') else 4), row['name'], 'end', 'ink'))
        if row.get('note'):
            parts.append(text(left - 10, y + 14, row['note'], 'end', 'small'))
        if len(values) > DOTS_UP_TO:
            ordered = sorted(value for value, _ in values)
            q1, middle, q3 = (quantile(ordered, part) for part in (0.25, 0.5, 0.75))
            parts += [line(scale(ordered[0]), y, scale(ordered[-1]), y, 'range'),
                      bar(scale(q1), y - 7, max(scale(q3) - scale(q1), 1), 14, 1, f'{row["name"]}: middle half {q1:,.{digits}f} to {q3:,.{digits}f}'),
                      line(scale(middle), y - 9, scale(middle), y + 9, 'mean')]
        else:
            parts += [dot(scale(value), y - 6 + jitter(place, len(values), 12), 1, tip) for place, (value, tip) in enumerate(values)]
        if row.get('low') is not None:
            parts.append(line(scale(row['low']), y + 12, scale(row['high']), y + 12, 'interval'))
        if row.get('mean') is not None:
            tip = f'{row["name"]}, mean: {row["mean"]:,.{digits}f}'
            if row.get('low') is not None:
                tip += f' (interval {row["low"]:,.{digits}f} to {row["high"]:,.{digits}f})'
            x = scale(row['mean'])
            parts.append(f'<g><title>{escape(tip)}</title><path d="M{number(x)} {number(y + 6)}l6 6l-6 6l-6 -6z" class="meanmark"/></g>')
    return svg(bottom + 50, title, parts)


def ranges(title, axis, rows, digits=1):
    """Horizontal ranges from a certain to a possible value: rows [(name, low, high)]."""
    left = left_margin([name for name, _, _ in rows])
    scale = Scale(0, max([high for _, _, high in rows] + [0]) * 1.12 or 1, left)
    pitch, top, thick = 34, 40, 14
    parts, _ = legend([(1, 'violations'), (4, 'undecided at the horizon')])
    bottom = top + pitch * len(rows)
    parts += scale.axis(top, bottom, axis)
    for index, (name, low, high) in enumerate(rows):
        y = top + pitch * index + (pitch - thick) / 2
        parts.append(text(left - 10, y + thick / 2 + 4, name, 'end', 'ink'))
        if low:
            parts.append(bar(scale(0), y, scale(low) - scale(0), thick, 1, f'{name}: {low:.{digits}f} % violations'))
        if high > low:
            parts.append(bar(scale(low) + 2, y, max(scale(high) - scale(low) - 2, 1), thick, 4, f'{name}: {high - low:.{digits}f} % undecided'))
        shown = f'{low:.{digits}f} %' if low == high else f'{low:.{digits}f} to {high:.{digits}f} %'
        parts.append(text(scale(high) + 6, y + thick / 2 + 4, shown))
    return svg(bottom + 50, title, parts)


def spread_labels(wanted, gap, low, high):
    """Positions as close as possible to the wanted ones, at least gap apart, inside low..high."""
    order = sorted(range(len(wanted)), key=lambda index: (wanted[index], index))
    placed = [0.0] * len(wanted)
    y = low - gap
    for index in order:
        y = placed[index] = max(wanted[index], y + gap)
    y = high + gap
    for index in reversed(order):
        y = placed[index] = min(placed[index], y - gap)
    return placed


def lines(title, x_axis, y_axis, series, reference=None):
    """Falling step lines over a logarithmic count axis: series [(name, colour, [(x, y or None)])]."""
    series = [(name, colour, [(x, y) for x, y in points if y is not None]) for name, colour, points in series]
    drawn = [entry for entry in series if entry[2]]
    if not drawn:
        return None
    values = [y for _, _, points in drawn for _, y in points] + ([reference[1]] if reference else [])
    longest = max(len(name) for name, _, _ in drawn)
    left, right, top, bottom = 74, WIDTH - 24 - CHAR * longest, 16, 296
    marks, digits = ticks(min(values), max(values))
    low, high = marks[0], marks[-1]
    most = max(x for _, _, points in drawn for x, _ in points)
    place_x = lambda x: left + (math.log(x) / math.log(most) if most > 1 else 0) * (right - left)
    place_y = lambda y: bottom - (y - low) / (high - low) * (bottom - top)
    parts = []
    for value in marks:
        parts += [line(left, place_y(value), right, place_y(value), 'grid'), text(left - 8, place_y(value) + 4, label(value, digits), 'end')]
    shown = [power for power in (10 ** exponent for exponent in range(12)) if power < most * 0.7] + [most]
    parts += [text(place_x(x), bottom + 18, f'{x:,}', 'middle') for x in shown]
    parts += [text((left + right) / 2, bottom + 40, x_axis, 'middle'),
              text(16, (top + bottom) / 2, y_axis, 'middle', transform=f'rotate(-90 16 {number((top + bottom) / 2)})')]
    if reference:
        name, value = reference
        parts += [line(left, place_y(value), right, place_y(value), 'reference'), text(left + 4, place_y(value) - 6, f'{name}: {value:.4f}')]
    ends = spread_labels([place_y(points[-1][1]) for _, _, points in drawn], 16, top, bottom)
    for (name, colour, points), end in zip(drawn, ends):
        path = f'M{number(place_x(points[0][0]))} {number(place_y(points[0][1]))}'
        path += ''.join(f'H{number(place_x(x))}V{number(place_y(y))}' for x, y in points[1:])
        x, y = place_x(points[-1][0]), place_y(points[-1][1])
        parts += [f'<path d="{path}" class="curve l{colour}"/>']
        parts += [f'<circle cx="{number(place_x(px))}" cy="{number(place_y(py))}" r="8" class="hit"><title>'
                  f'{escape(f"{name}: {py:.4f} after {px:,} evaluations")}</title></circle>' for px, py in points]
        parts += [f'<path d="M{number(x + 3)} {number(y)}L{number(x + 12)} {number(end)}" class="leader l{colour}"/>', text(x + 15, end + 4, name, kind='ink')]
    return svg(bottom + 50, title, parts)


def panels(title, axis, groups, rows, digits=1):
    """One small bar chart per name with the same groups and the same scale: rows [(name, [value per group])]."""
    columns = min(len(rows), 3)
    left, gap = left_margin(groups), 46
    width = (WIDTH - left - gap * (columns - 1) - RIGHT - 10) / columns
    pitch, thick, head = 20, 12, 24
    height = head + pitch * len(groups) + 14
    most = max([value for _, values in rows for value in values] + [0]) or 1
    parts = []
    for index, (name, values) in enumerate(rows):
        x, y = left + (index % columns) * (width + gap), 6 + (index // columns) * height
        parts.append(text(x, y + 12, name, kind='ink'))
        parts.append(line(x, y + head - 4, x, y + head + pitch * len(groups), 'axis'))
        for place, (group, value) in enumerate(zip(groups, values)):
            row = y + head + pitch * place
            if index % columns == 0:
                parts.append(text(left - 10, row + thick - 1, group, 'end'))
            length = value / most * width
            if value:
                parts.append(bar(x, row, max(length, 1), thick, 1, f'{name}, {group}: {value:.{digits}f} %'))
            parts.append(text(x + length + 5, row + thick - 1, f'{value:.{digits}f}', kind='small'))
    total = 6 + math.ceil(len(rows) / columns) * height
    return svg(total + 22, title, [*parts, text(WIDTH / 2, total + 10, axis, 'middle')])


def frame(bottom, left, right, top, marks, digits, place, x_axis, y_axis):
    """The vertical axis of a chart over time, and the names of both axes."""
    parts = [part for value in marks for part in (line(left, place(value), right, place(value), 'axis' if value == marks[0] else 'grid'), text(left - 8, place(value) + 4, label(value, digits), 'end'))]
    return [*parts, text((left + right) / 2, bottom + 38, x_axis, 'middle'), text(16, (top + bottom) / 2, y_axis, 'middle', transform=f'rotate(-90 16 {number((top + bottom) / 2)})')]


def curves(title, x_axis, y_axis, series, each):
    """(the chart, where its scale starts): step lines from left to right, [(name, [value of each hour])], `each` of them a day. Between two lines the area is filled."""
    longest = max(len(name) for name, _ in series)
    left, right, top, bottom = 58, WIDTH - 24 - CHAR * longest, 14, 250
    marks, digits = ticks(min(min(values) for _, values in series), max(max(values) for _, values in series))
    place_x = lambda hour: left + hour / len(series[0][1]) * (right - left)
    place_y = lambda value: bottom - (value - marks[0]) / (marks[-1] - marks[0]) * (bottom - top)
    parts = frame(bottom, left, right, top, marks, digits, place_y, x_axis, y_axis)
    days = len(series[0][1]) / each
    every = max(1, math.ceil(days / 14))
    parts += [text(place_x(day * each), bottom + 18, day, 'middle') for day in range(0, int(days) + 1, every)]
    path = lambda values: f'{number(place_x(0))} {number(place_y(values[0]))}' + ''.join(f'V{number(place_y(value))}H{number(place_x(hour + 1))}' for hour, value in enumerate(values))
    back = lambda values: ''.join(f'L{number(place_x(hour + 1))} {number(place_y(value))}H{number(place_x(hour))}' for hour, value in reversed(list(enumerate(values))))
    if len(series) == 2:
        parts.append(f'<path d="M{path(series[0][1])}{back(series[1][1])}Z" class="between"/>')
    ends = spread_labels([place_y(values[-1]) for _, values in series], 16, top, bottom)
    for colour, ((name, values), end) in enumerate(zip(series, ends), 1):
        parts += [f'<path d="M{path(values)}" class="curve l{colour}{" thin" if colour == 1 else ""}"/>',
                  f'<path d="M{number(right + 3)} {number(place_y(values[-1]))}L{number(right + 10)} {number(end)}" class="leader l{colour}"/>', text(right + 13, end + 4, name, kind='ink')]
    for day in range(math.ceil(days)):           # One area for each day that says what the lines are worth there.
        tip = ', '.join(f'{name.lower()} {sum(part) / len(part):.1f}' for name, values in series for part in [values[day * each:(day + 1) * each]])
        parts.append(f'<rect x="{number(place_x(day * each))}" y="{top}" width="{number(place_x(min(len(series[0][1]), (day + 1) * each)) - place_x(day * each))}" height="{bottom - top}" class="hit"><title>{escape(f"Day {day + 1}: {tip}")}</title></rect>')
    return svg(bottom + 48, title, parts), marks[0]


def columns(title, x_axis, y_axis, rows, band):
    """One column for each (name, percent) from left to right, on a scale from 0 to 100. `band`: (name, low, high) of values to compare with."""
    left, right, top, bottom = 58, WIDTH - RIGHT, 40, 250
    place = lambda value: bottom - value / 100 * (bottom - top)
    pitch = (right - left) / len(rows)
    thick, (name, low, high) = min(34, pitch * .7), band
    parts = [f'<rect x="8" y="8" width="18" height="11" class="band"/>', text(32, 18, name), *frame(bottom, left, right, top, range(0, 101, 20), 0, place, x_axis, y_axis)]
    for index, (group, value) in enumerate(rows):
        x = left + pitch * (index + .5)
        parts += [bar(x - thick / 2, place(value), thick, bottom - place(value), 1, f'Day {group}: {value:.1f} %'), text(x, place(value) - 5, f'{value:.0f}', 'middle', 'small'), text(x, bottom + 18, group, 'middle')]
    parts.append(f'<rect x="{left}" y="{number(place(high))}" width="{right - left}" height="{number(place(low) - place(high))}" class="band"/>')
    return svg(bottom + 48, title, parts)
