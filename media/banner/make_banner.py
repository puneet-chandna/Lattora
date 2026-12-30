#!/usr/bin/env python3
"""Draw the README banner from a real run, and the logo (stdlib only): python3 media/banner/make_banner.py

placement.csv is the answer of `lattora placement` for the run of scenario.json next to it. Every block is one VM and its
area is its number of cores. The blocks fall in the order of the list into the server that the run chose. Servers that stay
empty switch off, and the name appears in the room they leave.

Without animation the pictures show the finished state, so a viewer that cannot move them still gets a complete banner.
"""
import csv
from pathlib import Path

HERE = Path(__file__).resolve().parent
WIDTH, HEIGHT, HOSTS, CORES_WIDE, CORES_HIGH = 1280, 340, 10, 4, 8
CELL, GAP, FLOOR = 27, 13, 276
BAY = CORES_WIDE*CELL
LEFT = (WIDTH-HOSTS*BAY-(HOSTS-1)*GAP)/2
# Room between the last server in use and the mark, the size of the mark, and the room between the mark and the name.
APART, TILE, NEAR = 44, 92, 26

# Seconds in one loop. It starts and ends at rest, so the first frame is complete too.
LOOP = 26
LEAVE, LEAVE_STEP, LEAVE_TIME = 2.0, .045, .26          # 1. The name goes, from its end to the mark.
LIFT, LIFT_STEP, LIFT_TIME = 2.62, .024, .5             # 2. The VMs go up again, the last one first.
WAKE, WAKE_STEP, WAKE_TIME = 3.3, .075, .5              # 3. The servers switch on, from the right.
FALL, FALL_TIME = 4.55, .48                             # 4. The VMs fall. After a big one the next waits longer.
FALL_STEP, FALL_STEP_CORE = .084, .0046
OFF_PAUSE, OFF_STEP, OFF_TIME = .35, .15, .42           # 5. Empty servers switch off, and the name takes their room.

THEMES = {
    'dark': dict(ground='#0d171b', bay='#132b34', slot='#0d171b', slot_alpha='.42', off='#1d333b', name='#f2f6f3', tile='#132b34',
                 warm='#f2c179', glow=('#f6cd8b', '#e98d63', '#6a3b3a'), fresh='#c4f4e7', flash='#ffffff',
                 shades={16: '#72d1bd', 12: '#62c3af', 8: '#4fb09e', 6: '#43a192', 4: '#388f82', 3: '#2e7f75', 2: '#266f68', 1: '#94e2d1'}),
    'light': dict(ground='#f6f3ec', bay='#e3e8e1', slot='#f6f3ec', slot_alpha='.6', off='#ddd9cf', name='#132b34', tile='#132b34',
                  warm='#e59a3c', glow=('#f0b661', '#f2a583', '#f3d9c6'), fresh='#a5e4d5', flash='#ffffff',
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
AWAY = 430


def move(y): return f'transform:translateY({y:g}px)'


def press(factor, bottom): return f'transform:translateY({bottom*(1-factor):.2f}px) scaleY({factor:.3f})'


def mix(one, other, part):
    """A colour between two others: part 0 is the first, 1 the second."""
    return '#'+''.join(f'{round(int(one[i:i+2], 16)*(1-part)+int(other[i:i+2], 16)*part):02x}' for i in (1, 3, 5))


def reactions(blocks, landings):
    """For each block the moments when it feels a landing above it: (seconds, strength). The push runs down and gets weaker."""
    felt = {block[0]: [] for block in blocks}

    def push(upper, seconds, strength):
        _, _, x, ground, width, _ = upper
        for lower in blocks:
            if lower[3]+lower[5] == ground and lower[2] < x+width and x < lower[2]+lower[4]:
                felt[lower[0]].append((seconds, strength))
                if strength > .3: push(lower, seconds+.035, strength*.55)
    for block in blocks: push(block, landings[block[0]], min(1, .45+block[1]/16))
    return {vm: sorted(events) for vm, events in felt.items()}


def react(shade, fresh, bottom, land, events):
    """Keyframes of one block: it glows when it lands, cools down, and gives way a little under each later landing."""
    cooling, steps = .36, []
    steps.append(((0, LOOP), f'fill:{shade};{press(1, bottom)}'))
    steps.append((WAKE+LIFT_TIME+.5, f'fill:{shade};{press(1, bottom)}'))
    steps.append(((WAKE+LIFT_TIME+.51, land), f'fill:{fresh};{press(1, bottom)}'))
    lit, since = 1, land
    light = lambda seconds: max(0, lit-(seconds-since)/cooling)
    for index, (seconds, strength) in enumerate(events):
        following = events[index+1][0] if index+1 < len(events) else LOOP
        if seconds-land < .03 or following-seconds < .05: continue
        steps.append((seconds, f'fill:{mix(shade, fresh, light(seconds))};{press(1, bottom)};{RISE}'))
        lit, since = max(light(seconds+.04), .42*strength), seconds+.04
        steps.append((since, f'fill:{mix(shade, fresh, lit)};{press(1-.06*strength, bottom)};{SOFT}'))
        if following-seconds > .2: steps.append((seconds+.17, f'fill:{mix(shade, fresh, light(seconds+.17))};{press(1, bottom)}'))
    steps.append((since+lit*cooling, f'fill:{shade};{press(1, bottom)}'))
    return steps


def banner(theme, moving=True):
    colour = THEMES[theme]
    with open(HERE/'placement.csv', encoding='utf-8') as file:
        rows = [(int(row['vm_id']), int(row['host_id']), int(row['pes'])) for row in csv.DictReader(file)]
    servers = {host: pack([(vm, cores) for vm, where, cores in rows if where == host]) for host in range(HOSTS)}
    empty = [host for host in range(HOSTS) if not servers[host]]
    starts, clock = {}, FALL
    for vm, _, cores in sorted(rows): starts[vm] = clock; clock += FALL_STEP+cores*FALL_STEP_CORE
    landings = {vm: start+FALL_TIME for vm, start in starts.items()}
    off = {host: max(landings.values())+OFF_PAUSE+index*OFF_STEP for index, host in enumerate(empty)}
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
        wake = WAKE+(HOSTS-1-host)*WAKE_STEP
        box = f'x="-4" y="-4" width="{BAY+8}" height="{CORES_HIGH*CELL+8}" rx="7"'
        slot = '<use href="#s"/>'
        parts, flashes = [], []
        # The light of a server rises from its floor when it switches on, and drains back into it when it goes off.
        ground = CORES_HIGH*CELL+4
        out = off[host] if host in empty else landings[servers[host][0][0]]
        warm = f'<rect id="w{host}" {box} fill="url(#g)" style="{press(0, ground)}"/>'
        animate(f'w{host}', [((0, wake), press(0, ground)+';'+SOFT), (wake+WAKE_TIME, press(1, ground)),
                             (out, press(1, ground)+';animation-timing-function:cubic-bezier(.5,0,.75,.4)'), ((out+OFF_TIME, LOOP), press(0, ground))])
        if host in empty:
            # Switched off, a server is only its dark floor.
            parts.append(f'<path d="M-4 {CORES_HIGH*CELL+2}h{BAY+8}" stroke="{colour["off"]}" stroke-width="4"/>')
            parts.append(f'<g id="o{host}" opacity="0"><rect {box} fill="{colour["bay"]}"/>{warm}{slot}</g>')
            animate(f'o{host}', [((0, wake), 'opacity:0'), ((wake+.1, out+OFF_TIME-.12), 'opacity:1'), ((out+OFF_TIME+.06, LOOP), 'opacity:0')])
        else:
            blocks = servers[host]
            felt = reactions(blocks, landings)
            parts.append(f'<rect {box} fill="{colour["bay"]}"/>')
            parts.append(warm+slot)
            for vm, cores, column, ground, width, height in blocks:
                start, land = starts[vm], landings[vm]
                lift = LIFT+(max(starts)-vm)*LIFT_STEP
                bottom = (CORES_HIGH-ground)*CELL-1
                hop = {1: 9, 2: 7.5, 3: 6.5, 4: 5.5, 6: 4, 8: 3}.get(cores, 1.6)
                time = .05+hop*.006
                # When the next block comes sooner than the bounce ends, the bounce is smaller and both meet at rest.
                rest = min([seconds-land for seconds, _ in felt[vm]], default=LOOP)
                if rest < 2*time+.08: hop, time = hop*(rest/(2*time+.08))**2, time*rest/(2*time+.08)
                settle = min(.08, max(.02, rest-2*time))
                left, wide, shade = column*CELL+1, width*CELL-2, colour['shades'][cores]
                parts.append(f'<g id="v{vm}"><rect id="b{vm}" x="{left}" y="{bottom+2-height*CELL}" width="{wide}" '
                             f'height="{height*CELL-2}" rx="3" fill="{shade}"/></g>')
                animate(f'v{vm}', [(0, move(0)), (lift, move(0)+';'+SOFT), (lift+.08, move(2)+';'+GRAVITY),
                                   ((lift+LIFT_TIME, start), move(-AWAY)+';'+GRAVITY), (land, move(0)+';'+RISE),
                                   (land+time, move(-hop)+';'+GRAVITY), (land+2*time, move(0)+';'+RISE),
                                   (land+2*time+settle/2, move(-hop*.18)+';'+GRAVITY), ((land+2*time+settle, LOOP), move(0))])
                animate(f'b{vm}', react(shade, colour['fresh'], bottom, land, felt[vm]))
                # The light of the landing: a short line where the block touches.
                flashes.append(f'<rect id="f{vm}" x="{left}" y="{bottom-1}" width="{wide}" height="4" rx="2" fill="{colour["flash"]}" opacity="0"/>')
                animate(f'f{vm}', [((0, land-.001), 'opacity:0'), (land, 'opacity:1;'+SOFT), ((land+.34, LOOP), 'opacity:0')])
            steps = [(0, move(0))]
            for index, (vm, cores, *_) in enumerate(blocks):
                # A landing pushes the whole server down a little. The next one can come before it is back.
                land = landings[vm]
                after = landings[blocks[index+1][0]] if index+1 < len(blocks) else LOOP
                steps += [(land, move(0)+';'+RISE), (land+.04, move(1+min(cores, 12)/4)+';'+SOFT)]
                if after-land > .2: steps.append((land+.19, move(0)))
            animate(f'h{host}', steps+[(LOOP, move(0))])
        body.append(f'<g transform="translate({x:g} {top:g})"><g id="h{host}">{"".join(parts)}{"".join(flashes)}</g></g>')

    # The mark and the name take the room of the servers that are off. A part appears when the servers behind it are dark.
    lift = FLOOR-14
    mark = LEFT+empty[0]*(BAY+GAP)-GAP+4+APART
    room = mark+TILE+NEAR
    letters, line, width = lettering()
    scale = (WIDTH-LEFT-room)/width

    def dark(left, right):
        return max(off[host] for host in empty if LEFT+host*(BAY+GAP)-4 < right and left < LEFT+host*(BAY+GAP)+BAY+4)+OFF_TIME+.07

    def appear(element, start, leave, rise=12, end=.5):
        warm = 'stroke:'+colour['warm']+';' if element[0] == 'l' else ''
        cool = 'stroke:'+colour['name']+';' if element[0] == 'l' else ''
        away = 'animation-timing-function:ease-in'
        animate(element, [((0, leave), f'{cool}opacity:1;{move(0)};{away}'), (leave+LEAVE_TIME, f'{cool}opacity:0;{move(8)}'),
                          ((leave+LEAVE_TIME+.01, start), f'{warm}opacity:0;{move(rise)};{SOFT}'),
                          (start+end, warm+'opacity:1;'+move(0)), ((start+end+.4, LOOP), cool+'opacity:1;'+move(0))])

    begin = dark(mark, mark+TILE)
    gone = LEAVE+len(letters)*LEAVE_STEP
    body.append(f'<g transform="translate({mark:g} {lift-TILE:g}) scale({TILE/96:.4f}) translate(-12 -16)"><g id="m">'
                f'<rect x="12" y="16" width="96" height="96" rx="18" fill="{colour["tile"]}"/>'
                f'<g fill="none" stroke="#72d1bd" stroke-width="7" stroke-linejoin="round">')
    appear('m', begin, gone)
    for step, (path, length) in enumerate([('M34 39v49h51', 100), ('M50 39v32h35', 67), ('M66 39v15h19', 34)]):
        draw = begin+.2+step*.16
        body.append(f'<path id="k{step}" d="{path}" stroke-dasharray="{length}"/>')
        animate(f'k{step}', [((0, gone+LEAVE_TIME), 'stroke-dashoffset:0'), ((gone+LEAVE_TIME+.01, draw), f'stroke-dashoffset:{length};{SOFT}'),
                             ((draw+.6, LOOP), 'stroke-dashoffset:0')])
    body.append('</g></g></g>')
    body.append(f'<g transform="translate({room:g} {lift:g}) scale({scale:.4f})" fill="none" stroke="{colour["name"]}" stroke-width="{line}" '
                'stroke-linejoin="round">')
    earlier = begin
    for index, (path, left, right) in enumerate(letters):
        body.append(f'<path id="l{index}" d="{path}"/>')
        earlier = max(earlier+.07, dark(room+left*scale, room+right*scale))
        appear(f'l{index}', earlier, LEAVE+(len(letters)-1-index)*LEAVE_STEP)
    body.append('</g></g>')
    style = (f'g[id],rect[id],path[id]{{animation:{LOOP}s linear infinite}}'+''.join(css)
             + '@media(prefers-reduced-motion:reduce){g[id],rect[id],path[id]{animation:none!important}}')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" '
            f'aria-labelledby="t"><title id="t">Lattora</title>{f"<style>{style}</style>" if moving else ""}{"".join(body)}</svg>\n')


def logo(theme):
    """The mark and the name, in the size that logo/ always had."""
    letters, line, width = lettering()
    scale = 292/width
    name = ''.join(f'<path d="{path}"/>' for path, *_ in letters)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="440" height="128" viewBox="0 0 440 128" role="img" aria-labelledby="title">\n'
            f'  <title id="title">Lattora</title>\n'
            f'  <rect x="12" y="16" width="96" height="96" rx="18" fill="#132b34"/>\n'
            f'  <path d="M34 39v49h51M50 39v32h35M66 39v15h19" fill="none" stroke="#72d1bd" stroke-width="7" stroke-linejoin="round"/>\n'
            f'  <g transform="translate(136 {64+54*scale:.1f}) scale({scale:.4f})" fill="none" stroke="{THEMES[theme]["name"]}" '
            f'stroke-width="{line}" stroke-linejoin="round">{name}</g>\n</svg>\n')


if __name__ == '__main__':
    for theme in THEMES:
        (HERE.parents[1]/'logo'/f'{theme}.svg').write_text(logo(theme), encoding='utf-8')
        # Browsers do not tell a picture that its reader wants less motion, so the page chooses the still file itself.
        for kind, moving in (('', True), ('-still', False)):
            file = HERE.parent/f'banner{kind}-{theme}.svg'
            file.write_text(banner(theme, moving), encoding='utf-8')
            print(f'{file.name}: {file.stat().st_size/1000:.0f} kB')
