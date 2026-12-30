#!/usr/bin/env python3
"""Draw the still pictures of the README from the recorded results in media/examples.

Usage: python3 media/make_pictures.py FOLDER_WITH_JETBRAINS_MONO    (needs fontTools; the font has the OFL license)

All text becomes shapes, so the pictures look the same everywhere. media/README.md says how the results were made.
Each chart has a narrow version for phones, where the text of the wide one would be too small.

The words in the pictures are fixed: "ten workloads", "130 tries", "proven optimal", and the 696 W and 339 W of a title.
Check them, and the texts of the README, when the data changes.
"""
import csv, json, sys
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE/'banner'))
from make_banner import CORES_WIDE, THEMES, pack  # noqa: E402

DATA = HERE/'examples'
LOOK = {'dark': dict(panel='#0d171b', edge='#22363e', text='#e4ebe9', muted='#93a3a7', line='#22363e', warm='#f2c179', cool='#72d1bd'),
        'light': dict(panel='#f6f3ec', edge='#ddd9cf', text='#132b34', muted='#5b6b70', line='#ddd9cf', warm='#a15711', cool='#23786e')}


class Picture:
    def __init__(self, theme, width, height, title):
        self.look, self.theme, self.size, self.title = LOOK[theme], theme, (width, height), title
        self.body, self.glyphs = [], {}

    def add(self, text): self.body.append(text)

    def text(self, x, y, text, size=16, weight='Regular', fill='text', anchor='start'):
        font = FONTS[weight]; scale = size/font['head'].unitsPerEm; step = font['hmtx']['a'][0]
        x -= {'start': 0, 'middle': .5, 'end': 1}[anchor]*len(text)*step*scale
        uses = []
        for index, letter in enumerate(text):
            if letter == ' ': continue
            key = (weight, letter)
            if key not in self.glyphs:
                glyphs = font.getGlyphSet(); pen = SVGPathPen(glyphs, ntos=lambda n: f'{n:.0f}')
                glyphs[font.getBestCmap()[ord(letter)]].draw(pen)
                self.glyphs[key] = (f'{weight[0]}{ord(letter):x}', pen.getCommands())
            uses.append(f'<use href="#{self.glyphs[key][0]}" x="{index*step}"/>')
        self.add(f'<g transform="translate({x:.1f} {y:.1f}) scale({scale:.5f} {-scale:.5f})" fill="{self.look.get(fill, fill)}">{"".join(uses)}</g>')

    def save(self, name, narrow):
        width, height = self.size
        shapes = ''.join(f'<path id="{key}" d="{path}"/>' for key, path in self.glyphs.values())
        file = HERE/f'{name}{"-narrow" if narrow else ""}-{self.theme}.svg'
        file.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" '
                        f'aria-labelledby="t"><title id="t">{self.title}</title><defs>{shapes}</defs><rect x=".5" y=".5" width="{width-1}" '
                        f'height="{height-1}" rx="12" fill="{self.look["panel"]}" stroke="{self.look["edge"]}"/>{"".join(self.body)}</svg>\n',
                        encoding='utf-8')
        print(f'{file.name}: {file.stat().st_size/1000:.0f} kB')


def office(theme, narrow):
    """The same VMs on the same servers, placed by FirstFit and by the best placement of the run."""
    config = json.loads((DATA/'office.json').read_text(encoding='utf-8'))
    hosts = [kind for kind in config['hosts'] for _ in range(kind['count'])]
    # Side by side, or one below the other.
    small, down, rise = (17, 340, 222) if narrow else (15, 0, 286)
    picture = Picture(theme, *((480, 732) if narrow else (960, 446)), 'The same eight VMs on the same six servers: 696 W with FirstFit, 339 W with the best placement')
    look, shades = picture.look, THEMES[theme]['shades']
    cell, gap = 15, 8
    bay = CORES_WIDE*cell
    for side, (algorithm, name, note) in enumerate([('FirstFit', 'FirstFit', 'takes the first server that fits'),
                                                    ('HO', 'Best placement', 'found by a search, proven optimal')]):
        left, top = (32, side*down) if narrow else (40+side*464, 0)
        floor = top+rise
        with open(DATA/f'office-{algorithm}.csv', encoding='utf-8') as file: rows = list(csv.DictReader(file))
        total = 0
        for host, kind in enumerate(hosts):
            x = left+host*(bay+gap)+(16 if host >= 2 else 0)
            vms = [(row['vm'], int(row['pes'])) for row in rows if int(row['host_id']) == host]
            high = kind['pes']//CORES_WIDE
            scale = 2 if narrow else 2.4  # Four rows only, so each core is taller than wide and names have room.
            tall = cell*scale
            if not vms:
                picture.add(f'<path d="M{x-2} {floor+1}h{bay+4}" stroke="{look["line"]}" stroke-width="4"/>')
                picture.text(x+bay/2, floor+38, 'off', small, fill='muted', anchor='middle')
                continue
            used = sum(cores for _, cores in vms)
            watt = kind['idle_w']+(kind['max_w']-kind['idle_w'])*sum(
                int(row['pes'])*int(row['mips_per_pe']) for row in rows if int(row['host_id']) == host)/(kind['pes']*kind['mips_per_pe'])
            total += watt
            picture.add(f'<rect x="{x-3}" y="{floor-high*tall-3:g}" width="{bay+6}" height="{high*tall+6:g}" rx="6" fill="{THEMES[theme]["bay"]}"/>')
            for vm, cores, column, ground, width, height in pack(vms, high):
                roof = floor-(ground+height)*tall
                picture.add(f'<rect x="{x+column*cell+1}" y="{roof+1:g}" width="{width*cell-2}" height="{height*tall-2:g}" rx="3" fill="{shades[cores]}"/>')
            picture.add(f'<path d="M{x} {floor+14}h{bay*watt/380:.1f}" stroke="{look["warm"]}" stroke-width="5"/>')
            picture.text(x+bay/2, floor+38, f'{watt:.0f} W', small, 'Medium', anchor='middle')
        picture.text(left, top+48, name, 20, 'Bold')
        picture.text(left, top+(80 if narrow else 76), note, small, fill='muted')
        picture.text(left+416, top+52, f'{total:.0f} W', 36, 'Bold', 'warm' if side == 0 else 'cool', 'end')
        for start, count, word in ((0, 2, 'old servers'), (2, 4, 'newer servers')):
            x = left+start*(bay+gap)+(16 if start else 0); wide = count*(bay+gap)-gap
            picture.add(f'<path d="M{x} {floor+58}h{wide}" stroke="{look["line"]}" stroke-width="1.5"/>')
            picture.text(x+wide/2, floor+82, word, small, fill='muted', anchor='middle')
    if narrow:
        picture.text(32, 682, 'Predicted power. A block is a VM,', small, fill='muted')
        picture.text(32, 707, 'and its area is its number of cores.', small, fill='muted')
    else:
        picture.add(f'<path d="M480 32v{floor+52}" stroke="{look["line"]}" stroke-width="1.5"/>')
        picture.text(40, 418, 'Predicted power. A block is a VM, and its area is its number of cores.', small, fill='muted')
    picture.save('office', narrow)


def gaps(theme, narrow):
    """How much more power than the best possible placement needs, for each algorithm and workload."""
    with open(DATA/'provable-optimum-cases.csv', encoding='utf-8') as file:
        rows = [row for row in csv.DictReader(file)]
    if any(row['reference_status'] != 'PROVEN' for row in rows): raise ValueError('A gap needs a proven optimum')
    values = {}
    for row in rows: values.setdefault(row['algorithm'], []).append(100*float(row['gap']))
    mean = lambda name: sum(values[name])/len(values[name])
    groups = [('Simple rules, one try', 'warm', ['FirstFit', 'Greedy', 'BestFit', 'GreedyDecreasing']),
              ('Searches, 130 tries', 'cool', ['RuleStartHO', 'GA', 'HO', 'RandomSearch', 'RandomRepair'])]
    picture = Picture(theme, *((480, 576) if narrow else (960, 550)), 'Extra power compared with the best possible placement, for nine algorithms on ten workloads')
    look = picture.look
    if narrow:
        side, left, right, end, small, dot, step, y = 24, 200, 368, 456, 17, 4.5, 25, 134
        heading = ['How much more power than', 'the best possible placement?']
        note = ['Each dot is one of ten workloads.', 'The line is the mean.']
    else:
        side, left, right, end, small, dot, step, y = 40, 250, 810, 920, 15, 5.5, 10, 92
        heading, note = ['How much more power than the best possible placement?'], ['Each dot is one of ten workloads. The line is the mean.']
    for line, text in enumerate(heading): picture.text(side, 48+line*26, text, 20, 'Bold')
    for line, text in enumerate(note): picture.text(side, 50+len(heading)*26+line*23, text, small, fill='muted')
    place = lambda value: left+(right-left)*value/50
    for group, (title, colour, names) in enumerate(groups):
        y += 32; picture.text(side, y, title, small, 'Medium', colour); y += 2
        for name in sorted(names, key=mean):
            y += 33
            picture.add(f'<path d="M{left} {y-5}H{right}" stroke="{look["line"]}"/>')
            picture.text(side, y, name, 16)
            for value in values[name]:
                picture.add(f'<circle cx="{place(value):.1f}" cy="{y-5}" r="{dot}" fill="{look[colour]}" fill-opacity=".62"/>')
            picture.add(f'<path d="M{place(mean(name)):.1f} {y-15}v20" stroke="{look["text"]}" stroke-width="3"/>')
            picture.text(end, y, f'+{mean(name):.1f} %', 16, 'Medium', anchor='end')
        y += 14
    y += 10
    for value in range(0, 51, step):
        picture.text(place(value), y+16, 'best' if value == 0 else f'+{value} %', small, fill='muted', anchor='middle')
    picture.save('gaps', narrow)


if __name__ == '__main__':
    if len(sys.argv) != 2: raise SystemExit(__doc__)
    FONTS = {name: TTFont(Path(sys.argv[1])/f'JetBrainsMono-{name}.ttf') for name in ('Regular', 'Medium', 'Bold')}
    for theme in LOOK:
        for narrow in (False, True): office(theme, narrow); gaps(theme, narrow)
