#!/usr/bin/env python3
"""Draw the README banner from a real run (stdlib only): python3 media/banner/make_banner.py

placement.csv is the answer of `lattora placement` for the run of scenario.json next to it. Every block is one VM and its
area is its number of cores. The blocks fall in the order of the list into the server that the run chose. Servers that stay
empty switch off, and the name appears in the room they leave.

Without animation the pictures show the finished state, so a viewer that cannot move them still gets a complete banner.
"""
import csv
from pathlib import Path

HERE = Path(__file__).resolve().parent
WIDTH, HEIGHT, HOSTS, CORES_WIDE, CORES_HIGH = 1280, 352, 10, 4, 8
CELL, GAP, FLOOR = 27, 13, 296
BAY = CORES_WIDE*CELL
LEFT = (WIDTH-HOSTS*BAY-(HOSTS-1)*GAP)/2

# Seconds in one loop. It starts and ends at rest, so the first frame is complete too.
LOOP = 24
CLEAR, WAKE, FALL, FALL_STEP, FALL_TIME = 2.0, 2.2, 3.1, .12, .5
OFF = FALL+26*FALL_STEP+FALL_TIME+.3
OFF_STEP, OFF_TIME = .17, .5

THEMES = {
    'dark': dict(ground='#0d171b', bay='#132b34', slot='#0d171b', slot_alpha='.42', off='#1d333b', name='#f2f6f3', tile='#132b34',
                 warm='#f2c179', glow=('#f6cd8b', '#e98d63', '#6a3b3a'), fresh='#d5f7ee',
                 shades={16: '#72d1bd', 12: '#62c3af', 8: '#4fb09e', 6: '#43a192', 4: '#388f82', 3: '#2e7f75', 2: '#266f68', 1: '#94e2d1'}),
    'light': dict(ground='#f6f3ec', bay='#e3e8e1', slot='#f6f3ec', slot_alpha='.6', off='#ddd9cf', name='#132b34', tile='#132b34',
                  warm='#e59a3c', glow=('#f0b661', '#f2a583', '#f3d9c6'), fresh='#c9f1e7',
                  shades={16: '#1f6f68', 12: '#287c74', 8: '#2f8f83', 6: '#3b9b8e', 4: '#4daa9b', 3: '#62b8a9', 2: '#7cc8ba', 1: '#1a5557'}),
}
SHAPES = {1: [(1, 1)], 2: [(2, 1), (1, 2)], 3: [(3, 1), (1, 3)], 4: [(2, 2), (4, 1), (1, 4)], 6: [(3, 2), (2, 3)],
          8: [(4, 2), (2, 4)], 12: [(4, 3), (3, 4)], 16: [(4, 4)]}


def pack(vms, rows=CORES_HIGH):
    """A place in one server for each VM, so that every block lands flat on the ones that fell before it."""
    result = []

    def place(index, heights):
        if index == len(vms): return True
        vm, cores = vms[index]
        for width, height in SHAPES[cores]:
            for x in sorted(range(CORES_WIDE-width+1), key=lambda x: heights[x]):
                ground = heights[x]
                if any(other != ground for other in heights[x:x+width]) or ground+height > rows: continue
                result.append((vm, cores, x, ground, width, height))
                if place(index+1, heights[:x]+(ground+height,)*width+heights[x+width:]): return True
                result.pop()
        return False

    if not place(0, (0,)*CORES_WIDE): raise ValueError('These VMs do not fill the server without a gap')
    return result


def lettering():
    """The name as one line of constant width with the square corners of the mark: (path, left, right), baseline 0."""
    line, high, small, wide, curve = 14, 108, 74, 64, 22
    half, inner = line/2, wide-line
    top, bottom, letters, cursor = -(small-half), -half, [], 0

    def add(path, width, gap):
        nonlocal cursor
        letters.append((path(cursor+half), cursor, cursor+width)); cursor += width+gap

    def corner(x, y, dx, dy): return f'q{x} {y} {dx} {dy}'
    c = curve
    bowl = lambda a: (f'M{a+inner:g} 0V{top:g}H{a+c:g}' + corner(-c, 0, -c, c) + f'V{bottom-c:g}' + corner(0, c, c, c) + f'H{a+inner:g}')
    add(lambda a: f'M{a:g} {-high}V{bottom:g}H{a+wide-half-2:g}', wide-2, 17)
    add(bowl, wide, 15)
    # Both t share one bar.
    stem = lambda a: f'M{a:g} {-(high-12)}V{bottom-c+4:g}' + corner(0, c-4, c-4, c-4) + f'h12'
    add(lambda a: stem(a+12)+stem(a+59)+f'M{a-half:g} {top:g}h97', 95, 16)
    add(lambda a: f'M{a+c:g} {bottom:g}H{a+inner-c:g}' + corner(c, 0, c, -c) + f'V{top+c:g}' + corner(0, -c, -c, -c) + f'H{a+c:g}'
        + corner(-c, 0, -c, c) + f'V{bottom-c:g}' + corner(0, c, c, c) + 'z', wide, 19)
    add(lambda a: f'M{a:g} 0V{top+c:g}' + corner(0, -c, c, -c) + 'h11', 40, 11)
    add(bowl, wide, 0)
    return letters, line, cursor


def at(seconds): return f'{seconds/LOOP*100:.3f}'.rstrip('0').rstrip('.')+'%'


def frames(name, steps):
    """Keyframes from (seconds, declarations); a timing function there counts for the way to the next one."""
    return f'@keyframes {name}{{'+''.join(','.join(at(t) for t in (times if isinstance(times, tuple) else (times,)))+'{'+css+'}'
                                         for times, css in steps)+'}'


GRAVITY = 'animation-timing-function:cubic-bezier(.33,0,.67,.33)'
RISE = 'animation-timing-function:cubic-bezier(.33,.67,.67,1)'
SOFT = 'animation-timing-function:cubic-bezier(.22,.8,.3,1)'


def move(y): return f'transform:translateY({y:g}px)'


def banner(theme, moving=True):
    colour = THEMES[theme]
    with open(HERE/'placement.csv', encoding='utf-8') as file:
        rows = [(int(row['vm_id']), int(row['host_id']), int(row['pes'])) for row in csv.DictReader(file)]
    servers = {host: pack([(vm, cores) for vm, where, cores in rows if where == host]) for host in range(HOSTS)}
    empty = [host for host in range(HOSTS) if not servers[host]]
    css, body = [], []

    def animate(element, steps):
        css.append(f'#{element}{{animation-name:{element}}}'+frames(element, steps))

    slots = ''.join(f'M0 {row*CELL}h{BAY}' for row in range(1, CORES_HIGH))
    body.append(f'<defs><path id="s" d="{slots}" stroke="{colour["slot"]}" stroke-opacity="{colour["slot_alpha"]}" stroke-width="2"/>'
                f'<linearGradient id="g" x2="0" y1="1"><stop stop-color="{colour["glow"][0]}"/><stop offset=".42" '
                f'stop-color="{colour["glow"][1]}"/><stop offset="1" stop-color="{colour["glow"][2]}"/></linearGradient>'
                f'<clipPath id="c"><rect width="{WIDTH}" height="{HEIGHT}" rx="16"/></clipPath></defs>')
    body.append(f'<g clip-path="url(#c)"><rect width="{WIDTH}" height="{HEIGHT}" fill="{colour["ground"]}"/>')

    for host in range(HOSTS):
        x, top = LEFT+host*(BAY+GAP), FLOOR-CORES_HIGH*CELL
        wake = WAKE+host*.06
        box = f'x="-4" y="-4" width="{BAY+8}" height="{CORES_HIGH*CELL+8}" rx="7"'
        slot = '<use href="#s"/>'
        landings = [FALL+vm*FALL_STEP+FALL_TIME for vm, *_ in servers[host]]
        parts = []
        if host in empty:
            off = OFF+empty.index(host)*OFF_STEP
            # Switched off, a server is only its dark floor.
            parts.append(f'<path d="M-4 {CORES_HIGH*CELL+2}h{BAY+8}" stroke="{colour["off"]}" stroke-width="4"/>')
            parts.append(f'<g id="w{host}" opacity="0"><rect {box} fill="{colour["bay"]}"/><rect {box} fill="url(#g)"/>{slot}</g>')
            animate(f'w{host}', [((0, wake), 'opacity:0;'+SOFT), (wake+.6, 'opacity:1'), (off, 'opacity:1'), (off+.07, 'opacity:.45'),
                                 (off+.13, 'opacity:.85;'+SOFT), ((off+OFF_TIME, LOOP), 'opacity:0')])
        else:
            parts.append(f'<rect {box} fill="{colour["bay"]}"/>')
            parts.append(f'<rect id="w{host}" {box} fill="url(#g)" opacity="0"/>{slot}')
            animate(f'w{host}', [((0, wake), 'opacity:0;'+SOFT), (wake+.6, 'opacity:1'), (landings[0], 'opacity:1;'+SOFT),
                                 ((landings[0]+.9, LOOP), 'opacity:0')])
            for vm, cores, column, ground, width, height in servers[host]:
                start = FALL+vm*FALL_STEP; land = start+FALL_TIME; gone = CLEAR+host*.09+(ground/CORES_HIGH)*.12
                shade = colour['shades'][cores]; hop = {1: 7, 2: 6, 3: 5, 4: 4.5, 6: 3.5, 8: 3}.get(cores, 2)
                parts.append(f'<rect id="v{vm}" x="{column*CELL+1}" y="{(CORES_HIGH-ground-height)*CELL+1}" width="{width*CELL-2}" '
                             f'height="{height*CELL-2}" rx="3" fill="{shade}"/>')
                fill = f'fill:{shade};opacity:1;'
                animate(f'v{vm}', [((0, gone), fill+move(0)), (gone+.35, f'fill:{shade};opacity:0;{move(0)}'),
                                   (gone+.36, f'fill:{colour["fresh"]};opacity:0;{move(-430)}'),
                                   (start, f'fill:{colour["fresh"]};opacity:1;{move(-430)};{GRAVITY}'),
                                   (land, f'fill:{colour["fresh"]};{move(0)};{RISE}'), (land+.075, f'{move(-hop)};{GRAVITY}'),
                                   (land+.15, move(0)), ((land+.7, LOOP), fill+move(0))])
        steps = [(0, move(0))]
        for (vm, cores, *_), land in zip(servers[host], landings):
            # A landing pushes the whole server down a little.
            steps += [(land, move(0)+';'+RISE), (land+.05, move(1+min(cores, 12)/6)), (land+.12, move(0))]
        if len(steps) > 1: animate(f'h{host}', steps+[(LOOP, move(0))])
        body.append(f'<g transform="translate({x:g} {top:g})"><g id="h{host}">{"".join(parts)}</g></g>')

    # The mark takes the room of the first empty server, the name the room of the others.
    def appear(element, place, rise=14, end=.55):
        start = OFF+place*OFF_STEP+.12
        leave = WAKE+(empty[0]+max(place, 0))*.06
        warm = 'stroke:'+colour['warm']+';' if element[0] == 'l' else ''
        cool = 'stroke:'+colour['name']+';' if element[0] == 'l' else ''
        animate(element, [((0, leave), cool+'opacity:1;'+move(0)), ((leave+.3, start), warm+f'opacity:0;{move(rise)};{SOFT}'),
                          (start+end, warm+'opacity:1;'+move(0)), ((start+end+.4, LOOP), cool+'opacity:1;'+move(0))])

    first = LEFT+empty[0]*(BAY+GAP)
    lift = FLOOR-14
    body.append(f'<g transform="translate({first+13:g} {lift-96:g}) translate(-12 -16)"><g id="m">'
                f'<rect x="12" y="16" width="96" height="96" rx="18" fill="{colour["tile"]}"/>'
                f'<g fill="none" stroke="#72d1bd" stroke-width="7" stroke-linejoin="round">')
    appear('m', 1.1)
    for step, (path, length) in enumerate([('M34 39v49h51', 100), ('M50 39v32h35', 67), ('M66 39v15h19', 34)]):
        begin = OFF+.5+step*.16
        body.append(f'<path id="k{step}" d="{path}" stroke-dasharray="{length}"/>')
        animate(f'k{step}', [((0, WAKE+.8), 'stroke-dashoffset:0'), ((WAKE+.81, begin), f'stroke-dashoffset:{length};{SOFT}'),
                             ((begin+.6, LOOP), 'stroke-dashoffset:0')])
    body.append('</g></g></g>')
    letters, line, width = lettering()
    room = LEFT+empty[1]*(BAY+GAP)+14
    scale = (WIDTH-LEFT-room)/width
    body.append(f'<g transform="translate({room:g} {lift:g}) scale({scale:.4f})" fill="none" stroke="{colour["name"]}" stroke-width="{line}" '
                'stroke-linejoin="round">')
    for index, (path, left, right) in enumerate(letters):
        body.append(f'<path id="l{index}" d="{path}"/>')
        middle = room+(left+right)/2*scale
        appear(f'l{index}', (middle-first)/(BAY+GAP)-.4)
    body.append('</g></g>')
    style = (f'g[id],rect[id],path[id]{{animation:{LOOP}s linear infinite}}'+''.join(css)
             + '@media(prefers-reduced-motion:reduce){g[id],rect[id],path[id]{animation:none!important}}')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" '
            f'aria-labelledby="t"><title id="t">Lattora</title>{f"<style>{style}</style>" if moving else ""}{"".join(body)}</svg>\n')


if __name__ == '__main__':
    for theme in THEMES:
        # Browsers do not tell a picture that its reader wants less motion, so the page chooses the still file itself.
        for kind, moving in (('', True), ('-still', False)):
            file = HERE.parent/f'banner{kind}-{theme}.svg'
            file.write_text(banner(theme, moving), encoding='utf-8')
            print(f'{file.name}: {file.stat().st_size/1000:.0f} kB')
