"""Moving pictures for the terminal: small solid blocks with light, drawn from halves and quarters of cells.

It knows nothing about installations. A Hall shows blocks that pack themselves into servers and become the name; a Counter shows two
versions on wheels that turn. Both only draw what they are told: how much has arrived, how much is checked, and what has happened.
packaging/scene.awk draws the first part of the Hall with the same numbers, because no Python exists yet when a download starts.

A picture has 4 x 4 samples in each cell. A sample is one letter that names a colour of the palette, so a row is a string,
a block is some slices of it, and a cell is a key of 16 letters whose best sign and colours are found once.
"""
import math

WIDEST = 132            # Columns that a picture uses at most; it stands in the middle of a wider window.
ROOM = (56,14)          # Columns and lines that a picture needs.
LETTERS = [code for code in range(33,127) if chr(code) not in '"\\']

# Colours of the brand on a dark and on a light ground. Each ramp goes over its stops: (place, colour).
INK, PAPER = (13,23,27), (246,243,236)
DARK = {'floor':((0,INK),(.5,(19,43,52)),(1,(43,82,92))), 'block':((0,(22,62,61)),(.36,(47,143,131)),(.72,(114,209,189)),(1,(233,250,245))),
        'warm':((0,INK),(.85,(242,193,121)),(1,(255,226,176))), 'red':((0,INK),(1,(217,83,79)))}
LIGHT = {'floor':((0,PAPER),(.5,(222,224,214)),(1,(184,196,190))), 'block':((0,(16,74,68)),(.36,(38,122,111)),(.72,(84,184,164)),(1,(190,236,224))),
         'warm':((0,PAPER),(.85,(214,150,62)),(1,(190,120,40))), 'red':((0,PAPER),(1,(196,62,58)))}
SHADES = {'floor':16, 'block':46, 'warm':20, 'red':9}
NAME = {'dark':.72, 'light':.36}        # The tone of the finished name.

# The parts of a cell: a sign and the samples that its ink covers, row by row. The other sign covers the rest.
SIGNS = [('▀','▄',0x00ff),('▌','▐',0x3333),('▘','▟',0x0033),('▝','▙',0x00cc),('▖','▜',0x3300),('▗','▛',0xcc00),('▚','▞',0xcc33),
         ('▂','',0xf000),('▆','',0xfff0)]
INSIDE = {mask:[index for index in range(16) if mask >> index & 1] for *_,mask in SIGNS}
OUTSIDE = {mask:[index for index in range(16) if not mask >> index & 1] for *_,mask in SIGNS}


def ease(t): t = max(0,min(1,t)); return 4*t**3 if t < .5 else 1-(2-2*t)**3/2
def out(t): t = max(0,min(1,t)); return 1-(1-t)**3
def settle(t, more=1.1): t = max(0,min(1,t)); return 1+(more+1)*(t-1)**3+more*(t-1)**2     # A little too far, then back.
def bump(t): return max(0,1-abs(t))
def ramp(stops, place):
    for (a,one),(b,two) in zip(stops,stops[1:]):
        if place <= b: share = max(0,(place-a)/(b-a)); return tuple(int(x+(y-x)*share+.5) for x, y in zip(one,two))
    return stops[-1][1]


class Palette:
    """The letters of all colours, and how a terminal writes a cell."""
    def __init__(self, depth=24, theme='dark', unicode=True):
        self.depth, self.theme, self.unicode = depth, theme, unicode; self.fine = int(depth > 4 and unicode); self.near = [tuple(map(int,item.split(','))) for item in NEAR[8 if depth == 8 else 4,theme].split()]
        self.colours = {}; self.first = {}; place = 0
        for name, stops in (LIGHT if theme == 'light' else DARK).items():
            self.first[name] = place
            for index in range(SHADES[name]): self.colours[LETTERS[place]] = ramp(stops,index/(SHADES[name]-1)); place += 1
        self.ground = LETTERS[0]; self.known = {bytes([self.ground]*16):(' ','','')}; self.codes = {}

    def __call__(self, name, place):
        """The letter of a colour. 0 is the ground, except for blocks."""
        return LETTERS[self.first[name]+max(0,min(SHADES[name]-1,int(place*(SHADES[name]-1)+.5)))]

    def code(self, colour, back=0):
        key = colour, back
        if key not in self.codes:
            red, green, blue = colour
            if self.depth == 24: text = f'{38+back};2;{red};{green};{blue}'
            else:
                found = min(self.near,key=lambda item: sum((a-b)**2 for a, b in zip(colour,item[1:])))[0]; text = f'{38+back};5;{found}' if self.depth == 8 else str(found+back)
            self.codes[key] = text
        return self.codes[key]

    def cell(self, key):
        """(sign, colour, colour behind it) that is nearest to these 16 samples."""
        found = self.known.get(key)
        if found: return found
        colours = [self.colours[letter] for letter in key]
        if self.depth == 0 or not self.unicode:         # Only the light can be shown.
            light = sum(.3*red+.6*green+.1*blue for red,green,blue in colours)/16
            ground = sum(share*value for share, value in zip((.3,.6,.1),self.colours[self.ground])); share = abs(light-ground)/(225-ground if self.theme == 'dark' else ground-60)
            signs = ' ░▒▓█' if self.unicode else ' .:-=+*#@'
            found = signs[min(len(signs)-1,int(share*len(signs)*1.15+.35))], '', ''
        elif len(set(key)) == 1: found = ' ', '', self.code(colours[0],10)
        else:
            best = None; ground = self.ground; whole = [sum(part) for part in zip(*colours)]
            for sign, other, mask in SIGNS:
                inside = INSIDE[mask]; count = len(inside); red = green = blue = 0; inked = clear = True
                for index in inside:
                    if key[index] != ground: inked = False
                    colour = colours[index]; red += colour[0]; green += colour[1]; blue += colour[2]
                if inked and not other: continue
                for index in OUTSIDE[mask]:
                    if key[index] != ground: clear = False; break
                # The smallest error is where the means of both parts say the most.
                rest = whole[0]-red, whole[1]-green, whole[2]-blue
                worth = (red*red+green*green+blue*blue)/count+(rest[0]**2+rest[1]**2+rest[2]**2)/(16-count)
                if best is None or worth > best[0]+1e-6: best = worth, sign, other, [value/count for value in (red,green,blue)], [value/(16-count) for value in rest], (inked,clear)
            _, sign, other, one, two, clear = best; one, two = (tuple(int(value+.5) for value in mean) for mean in (one,two))
            if clear[0]: found = other, self.code(two), ''
            else: found = sign, self.code(one), '' if clear[1] else self.code(two,10)
        if len(self.known) > 40000: self.known.clear()
        self.known[key] = found; return found


# With few colours: the code and the tone of the ramps that it stands for. Chosen by hand, because the nearest numbers fall into greys and browns.
# The 16 colours are different in every terminal; on a light ground black, cyan and light cyan are the three sides of a block.
NEAR = {(8,'dark'): '234,19,36,43 236,26,46,60 236,30,60,72 237,44,76,92 23,24,66,64 23,34,95,90 30,46,134,123 36,64,168,151 79,114,209,189 158,165,228,214 195,225,248,242 137,135,112,78 179,214,172,110 222,246,205,140 131,150,65,62 167,217,83,79',
        (8,'light'): '254,232,232,224 252,212,216,207 250,188,199,193 23,18,78,72 30,36,112,102 36,55,145,131 79,86,186,166 158,165,222,208 223,230,200,155 179,210,150,70 167,196,62,58',
        (4,'dark'): '30,8,14,16 90,70,84,88 36,30,130,125 96,125,220,200 97,240,248,246 33,190,140,70 93,250,215,140 31,205,70,66',
        (4,'light'): '37,206,211,204 30,20,80,73 36,32,112,102 96,75,175,155 97,190,236,224 33,220,172,100 31,196,62,58'}


class View:
    """How a point of the room gets on the samples: three numbers each for right, up and away from the eye."""
    def __init__(self, right, up, away): self.right, self.up, self.away = right, up, away

    @classmethod
    def looking(cls, yaw, pitch, scale):
        """From the front at 0, 0. `scale` is a unit in halves of a cell's height, which are as wide as a cell."""
        a, b = math.radians(yaw), math.radians(pitch); x, y = 4*scale, 2*scale
        return cls((x*math.cos(a),-x*math.sin(a),0),(y*math.sin(a)*math.sin(b),y*math.cos(a)*math.sin(b),y*math.cos(b)),
                   (math.sin(a)*math.cos(b),math.cos(a)*math.cos(b),-math.sin(b)))

    def rolled(self, angle):
        """The same for a wheel that turned towards the eye around the line from left to right."""
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        return View(*((x,y*c+z*s,-y*s+z*c) for x, y, z in (self.right,self.up,self.away)))

    def at(self, x, y, z): return self.right[0]*x+self.right[1]*y+self.right[2]*z, -(self.up[0]*x+self.up[1]*y+self.up[2]*z)
    def far(self, x, y, z): return self.away[0]*x+self.away[1]*y+self.away[2]*z

    def spans(self, corners):
        """[(row, first sample, end)] of a face, from its corners in the room."""
        points = [self.at(*corner) for corner in corners]; found = []; low = min(y for _,y in points); high = max(y for _,y in points)
        for row in range(math.ceil(low-.5),math.ceil(high-.5)):
            middle = row+.5; cuts = []
            for (x1,y1),(x2,y2) in zip(points,points[1:]+points[:1]):
                if (y1 <= middle) != (y2 <= middle): cuts.append(x1+(x2-x1)*(middle-y1)/(y2-y1))
            if cuts and (end := math.ceil(max(cuts)-.5)) > (start := math.ceil(min(cuts)-.5)): found.append((row,start,end))
        return found

    def box(self, x, y, z, wide, deep, high):
        """The faces of a box that can be seen: {'top', 'front', 'side', 'under', 'back': spans}, for the place 0, 0, 0."""
        a, b, c = x+wide, y+deep, z+high; faces = {}
        if self.away[2] < -.01: faces['top'] = self.spans(((x,y,c),(a,y,c),(a,b,c),(x,b,c)))
        elif self.away[2] > .01: faces['under'] = self.spans(((x,y,z),(a,y,z),(a,b,z),(x,b,z)))
        if self.away[0] > .01: faces['side'] = self.spans(((x,y,z),(x,b,z),(x,b,c),(x,y,c)))
        elif self.away[0] < -.01: faces['side'] = self.spans(((a,y,z),(a,b,z),(a,b,c),(a,y,c)))
        if self.away[1] > .01: faces['front'] = self.spans(((x,y,z),(a,y,z),(a,y,c),(x,y,c)))
        elif self.away[1] < -.01: faces['back'] = self.spans(((x,b,z),(a,b,z),(a,b,c),(x,b,c)))
        return faces


class Canvas:
    EDGE = 400          # Samples around the picture, so that a block may be partly outside.
    def __init__(self, columns, lines, palette):
        self.columns, self.lines, self.palette = columns, lines, palette; self.wide, self.high = 4*columns, 4*lines
        self.empty = bytes([palette.ground])*(self.wide+2*self.EDGE); self.pens = {letter:bytes([letter])*(self.wide+2*self.EDGE) for letter in LETTERS}
        self.clear(); self.last = [None]*lines; self.done = [None]*lines

    def clear(self): self.rows = [bytearray(self.empty) for _ in range(self.high)]

    def fill(self, spans, x, y, letter):
        """One face, moved by whole samples."""
        rows, high, pen, x = self.rows, self.high, self.pens[letter], int(x)+self.EDGE
        for row, start, end in spans:
            row += y
            if 0 <= row < high and start+x >= 0 and end+x <= len(pen): rows[row][start+x:end+x] = pen[:end-start]

    def cells(self):
        """The cells of each line. A line that did not change is the same list as before."""
        cell, edge = self.palette.cell, self.EDGE; known = self.palette.known; result = []
        for line in range(self.lines):
            four = [bytes(row[edge:edge+self.wide]) for row in self.rows[4*line:4*line+4]]
            if self.last[line] == four: result.append(self.done[line]); continue
            a, b, c, d = four; keys = [a[x:x+4]+b[x:x+4]+c[x:x+4]+d[x:x+4] for x in range(0,self.wide,4)]
            result.append([known.get(key) or cell(key) for key in keys]); self.last[line] = four
        self.done = result; return result


# ------------------------------------------------------------------------------------------------ The name
LETTERFORMS = {'L':('X...','X...','X...','X...','X...','X...','XXXX'), 'a':('....','....','.XX.','...X','.XXX','X..X','.XXX'),
               't':('...','.X.','XXX','.X.','.X.','.X.','.XX'), 'o':('....','....','.XX.','X..X','X..X','X..X','.XX.'),
               'r':('...','...','X.X','XX.','X..','X..','X..')}
MARK = ('X.X.X...','X.X.X...','X.X.XXXX','X.X.....','X.XXXXXX','X.......','XXXXXXXX')
DIGITS = dict(zip('0123456789',(line.split() for line in (
    'XXXX X..X X..X X..X X..X X..X XXXX','.XX. ..X. ..X. ..X. ..X. ..X. .XXX','XXXX ...X ...X XXXX X... X... XXXX','XXXX ...X ...X .XXX ...X ...X XXXX',
    'X..X X..X X..X XXXX ...X ...X ...X','XXXX X... X... XXXX ...X ...X XXXX','XXXX X... X... XXXX X..X X..X XXXX','XXXX ...X ...X ..X. ..X. ..X. ..X.',
    'XXXX X..X X..X XXXX X..X X..X XXXX','XXXX X..X X..X XXXX ...X ...X XXXX'))))


def name_places():
    """[(x, z)] of every unit of the mark above the name. The middle is 0, 0."""
    places, x = [], 0
    for letter in 'Lattora':
        form = LETTERFORMS[letter]; places += [(x+column,6-row-8) for row, line in enumerate(form) for column, unit in enumerate(line) if unit == 'X']; x += len(form[0])+1
    return [(column-(x-1)/2,row) for column, row in places]+[(column-4,6-row+1) for row, line in enumerate(MARK) for column, unit in enumerate(line) if unit == 'X']


# ------------------------------------------------------------------------------------------------ The hall
class Hall:
    """Twelve servers in three rows. Every megabyte that arrives is a block, and at the end the blocks are the name."""
    ROWS, DEEP = 4, 3
    PITCH, RIM = 2.75, .2
    FALL = .42; EVERY = 1/45                # Seconds that a block falls, and at least between two of them.
    OFF, TURN, WELD, LIGHT = .5, 1.35, .2, .45       # The end: servers off, the camera turns, the blocks join, a light runs over the name.

    def __init__(self, columns, lines, blocks, palette, shape=None):
        self.canvas = Canvas(columns,lines,palette); self.palette = palette; self.blocks = max(1,blocks)
        self.high = max(1,math.ceil(self.blocks/38)); self.room = 4*self.high       # 134 MB fill 9 of 12 servers.
        wide = (self.ROWS+self.DEEP)*self.PITCH-1.5+4*self.RIM
        for x in range(4*columns//4,3,-1):
            self.shape = shape or (x,max(1,round(.155*x)),round(.64*x)); right, up, tall = self.shape
            if shape or wide*right <= 4*min(columns,WIDEST)-8 and wide*up+(self.high+.45)*tall <= 4*lines: break
        right, up, tall = self.shape; self.flat = View((right,-right,0),(up,up,tall),(.67,.67,-.31))
        self.middle = (self.ROWS*self.PITCH-.75)/2, (self.DEEP*self.PITCH-.75)/2
        self.ox = 2*columns-round((self.ROWS-self.DEEP)/2*self.PITCH*right*0); self.oy = 4*lines-round((wide/2)*up+.45*tall)-1
        self.servers = sorted(((i,j) for i in range(self.ROWS) for j in range(self.DEEP)),key=lambda at: (-at[0]-at[1],at[0]))      # From the back, so nothing falls behind something.
        self.places = [self.place(number) for number in range(self.blocks)]
        self.landed = []; self.arrived = self.opened = self.checked = 0.; self.began = None; self.sealed = None; self.over = self.lost = None
        goals = sorted(name_places()); order = sorted(range(self.blocks),key=lambda n: self.places[n][0]-self.places[n][1]+.01*self.places[n][2]); self.goals = {}
        # Every block has a place in the name. If there are more blocks, some stand behind others; if there are fewer, some become two.
        self.pieces = max(self.blocks,len(goals))
        for number in range(self.pieces): self.goals[number] = order[number*self.blocks//self.pieces], goals[number*len(goals)//self.pieces]

    def place(self, number):
        i, j = self.servers[min(11,number//self.room)]; rest = number%self.room
        return i*self.PITCH+1-rest%4%2-self.middle[0], j*self.PITCH+1-rest%4//2-self.middle[1], rest//4

    def arrive(self, now, megabytes):
        """So much is really here. Blocks fall one after the other, also if many came at once."""
        self.arrived = megabytes
        while len(self.landed) < min(self.blocks,int(megabytes+1e-6)): self.landed.append(max(now,self.landed[-1]+self.EVERY if self.landed else 0))

    def full(self, at): self.landed = [at]*self.blocks; self.arrived = self.blocks

    def tone(self, number, now):
        """How light a block is: it came, it is checked, and the light of these moments."""
        came = self.landed[number]+self.FALL; share = self.checked*self.blocks-number; rest = number%4
        tone = .24+(.045 if (rest%2+rest//2+number//4)%2 else 0)+.24*max(0,min(1,share/3))
        ready = self.opened*(self.blocks+8)-number; tone += .07*max(0,min(1,ready/4))+.12*bump((ready-4)/5)*(0 < self.opened < 1)
        return tone+.075*int(4*max(0,1-(now-came)/.3)+.5)*(now >= came)+.3*bump((share-3)/5)*(0 < self.checked < 1)

    def paint(self, now):
        canvas, palette = self.canvas, self.palette; canvas.clear()
        ended = now-self.over if self.over else -1; turned = ease((ended-self.OFF)/self.TURN) if self.over else 0
        view = self.flat; ox, oy = self.ox, self.oy
        if turned:
            right, up, tall = self.shape; scale = right/4/math.sin(math.pi/4); pitch = math.degrees(math.asin(min(1,up*4/2/right))); self.final = self.final_scale()
            now_scale = scale+(self.final-scale)*ease((ended-self.OFF)/(self.TURN*.6)); view = View.looking(45*(1-turned),pitch*(1-turned),now_scale)
            oy = round(oy+(16*self.final-oy)*turned)
        # The plates of the servers. Warm: it is on and has no work. Dark: it is off.
        gone = out((ended-self.OFF)/.45) if self.over else 0
        if gone < 1:
            plate = view.box(-self.RIM,-self.RIM,-.45,2+2*self.RIM,2+2*self.RIM,.45); used = math.ceil(self.blocks/self.room)
            for index in [*range(used),*reversed(range(used,len(self.servers)))]:         # In the order of the installer, so its last picture is the same.
                i, j = self.servers[index]; first = index*self.room; work = first < len(self.landed) and now >= self.landed[first]+self.FALL
                off = out((now-self.lost-.05*(11-index))/.3) if self.lost else 0 if index < used or not self.over else out((ended-.09*(11-index))/.16)
                x, y = (round(value) for value in view.at(i*self.PITCH-self.middle[0],j*self.PITCH-self.middle[1],0))
                breath = .06*math.sin(now*2.1-i*.7-j*.9)
                for face, light in (('top',0),('side',.62),('front',1)):
                    if face not in plate: continue
                    if face == 'top': letter = palette('floor',(.52-.4*off)*(1-gone))
                    elif work: letter = palette('floor',(.55+.4*light)*(1-gone))
                    else: letter = palette('warm',(.66+breath)*light*(1-off)*(1-gone)) if off < .97 else palette('floor',.3*light*(1-gone))
                    canvas.fill(plate[face],ox+x,oy+y,letter)
        e = .05*(0 < turned < 1); cube = view.box(-e,-e,-e,1+2*e,1+2*e,1+2*e); shown = []
        if turned:
            for number, (block, (gx,gz)) in self.goals.items():
                x, y, z = self.places[block]; share = ease((ended-self.OFF-.4*(gx+16)/32*self.TURN/1.35)/(self.TURN*.72)); lift = 2.4*math.sin(math.pi*share)*(1-turned)
                shown.append((x+(gx-x)*share,y+(-.5-y)*share,z+(gz-z)*share+lift,block,share))
        else:
            for number, at in enumerate(self.landed):
                if now < at: break
                x, y, z = self.places[number]; fallen = (now-at)/self.FALL
                shown.append((x,y,z+(1-min(1,fallen)**2)*(canvas.high/self.shape[2]+1) if fallen < 1 else z,number,0))
            if len(self.landed) < self.blocks: self.next(now,view,cube,ox,oy)
        shown.sort(key=lambda item: -view.far(*item[:3])); final = NAME[palette.theme]; light = None
        joined = ended-self.OFF-self.TURN
        if joined > 0: light = joined/self.LIGHT*52-26
        for x, y, z, number, share in shown:
            tone = self.tone(number,now); px, py = view.at(x,y,z); px, py = ox+round(px), oy+round(py)
            for face, more in (('top',.27),('side',-.17),('front',0)):
                if face not in cube: continue
                level = tone+more
                if share: level += (final-level)*share
                if self.lost is not None:       # What was loaded glows once in red and is gone.
                    gone = (now-self.lost-.35*number/self.blocks)/.5
                    if gone > 0:
                        if gone < 1: canvas.fill(cube[face],px,py,palette('red',.62*(1+more)*(1-gone)) if gone < .85 else palette('floor',.2*(1+more)))
                        continue
                if light is not None: level = final+(1-final)*.85*bump((x+z*.35-light)/4)*(1 if palette.theme == 'dark' else .8)
                canvas.fill(cube[face],px,py,palette('block',level))
        return canvas

    def next(self, now, view, cube, ox, oy):
        """The megabyte that is on its way: it hangs over its place and gets lighter with its real bytes. Only seen if it takes long."""
        number = len(self.landed); share = self.arrived-number
        if not 0 < share < 1 or self.landed and now-self.landed[-1] < .35: return
        x, y, z = self.places[number]; seen = min(1,(now-(self.landed[-1] if self.landed else now-1)-.35)/.3)
        px, py = view.at(x,y,self.high+.9+.08*math.sin(now*2.4))
        for face, more in (('top',1),('side',.45),('front',.7)): self.canvas.fill(cube[face],ox+round(px),oy+round(py),self.palette('floor',(.35+.65*share)*more*seen))

    def final_scale(self): return max(1,math.floor(min((min(self.canvas.columns,WIDEST)-6)/31,(self.canvas.lines*2-4)/16)))      # Whole steps, so that the name is sharp.
    def height(self): return math.ceil(8*self.final_scale())       # Lines of the name.
    def ends(self): return self.OFF+self.TURN+self.LIGHT


# ------------------------------------------------------------------------------------------------ The counter
class Counter:
    """Two versions on three wheels. In front is the one that runs, on top the next one, whose blocks are its real bytes. The switch turns the
    wheels to it. For the way back the eye looks from below: there the version before is still in its place, and the wheels turn up."""
    SIDE = 9; YAW, PITCH = 14, 32; DEEP = .6
    FALL, EVERY = .38, 1/90; TURN, STEP = .55, .11; LEVEL, MEET = .45, .45

    def __init__(self, columns, lines, old, palette, back=False):
        self.canvas = Canvas(columns,lines,palette); self.palette = palette; self.back = back; self.old = old.split('.'); self.new = None; self.opened = self.checked = 0.; self.armed = None
        self.landed = []; self.turned = self.level = self.met = self.lost = self.shine = None; self.ghost = False
        self.widths = self.before = [5*len(part)+1 for part in self.old]; self.fit()

    def meet(self, new, now, ghost=False):
        """The next version is known, so every wheel gets wide enough for both. `ghost` shows only its places, because nothing is loaded."""
        self.new, self.met, self.ghost = new.split('.'), now, ghost; self.before = self.widths
        self.widths = [5*max(len(one),len(two))+1 for one, two in zip(self.old,self.new)]; self.fit()
        self.slots = sorted((-row,sum(self.widths[:wheel])+column,wheel,column) for wheel, wide in enumerate(self.widths) for column in range(wide) for row in range(self.SIDE))
        self.number = {(wheel,column,-row):index for index, (row,_,wheel,column) in enumerate(self.slots)}
        if self.back: self.landed = [now-9]*len(self.slots)

    def alone(self, now):
        """Only the version that runs is left, and the wheels are as wide as it needs."""
        self.new = None; self.met = now; self.before, self.widths = self.widths, [5*len(part)+1 for part in self.old]; self.fit()

    def fit(self):
        wide = sum(self.widths)+2*len(self.widths)-2; a, b = math.radians(self.YAW), math.radians(self.PITCH); columns, lines = min(self.canvas.columns,WIDEST), self.canvas.lines
        high = self.SIDE*math.sqrt(2)*1.03+wide*math.sin(a)*math.sin(b)
        self.scale = max(1,math.floor(8*min((columns-4)/(wide*math.cos(a)+self.SIDE*math.sin(a)),2*lines/high))/8)
        self.last = max(1,math.floor(min((columns-4)/wide,2*lines/self.SIDE,self.scale)))         # Whole steps, so that the last number is sharp.

    def digits(self, text, wide):
        start = (round(wide)-5*len(text)+1)//2
        return {(start+5*index+column,row+1) for index, digit in enumerate(text) for row, line in enumerate(DIGITS[digit]) for column, unit in enumerate(line) if unit == 'X'}

    def arrive(self, now, share):
        while len(self.landed) < min(len(self.slots),int(share*len(self.slots)+1e-6)): self.landed.append(max(now,self.landed[-1]+self.EVERY if self.landed else 0))

    def angle(self, wheel, now):
        if self.turned is None: return 0
        return (-90 if self.back else 90)*settle((now-self.turned-self.STEP*(len(self.widths)-1-wheel))/self.TURN)

    def ends(self): return self.TURN+self.STEP*(len(self.widths)-1)
    def height(self): return math.ceil(self.SIDE*self.last/2)

    def paint(self, now):
        canvas, palette = self.canvas, self.palette; canvas.clear(); flat = ease((now-self.level)/self.LEVEL) if self.level else 0; half = self.SIDE/2
        grown = ease((now-self.met)/self.MEET) if self.met else 1; widths = [a+(b-a)*grown for a, b in zip(self.before,self.widths)]
        tilt = self.PITCH*(1-flat)*(1-2*ease((now-self.met)/.6) if self.back and self.met else 1)
        self.seen = getattr(self,'seen',self.scale); self.seen += (self.scale-self.seen)*.2; scale = self.seen+(self.last-self.seen)*flat
        view = View.looking(self.YAW*(1-flat),tilt,scale); wide = sum(widths)+2*len(widths)-2
        mx, my = view.at(wide/2,0,0); ox = canvas.wide/2-mx; oy = canvas.high/2-my; left = 0; starts = []
        ox, oy = round(ox+(8-ox)*flat), round(oy+(self.SIDE*self.last-oy)*flat)       # At last the number stands at the left, where the words begin.
        for width in widths: starts.append(left); left += width+2
        for number in reversed(range(len(widths))):
            self.wheel(now,view,number,starts[number],widths[number],scale,ox,oy)
            if number:          # The points stand on the frame and do not turn.
                cube = view.box(0,0,0,1,1,1); x = starts[number]-1.5; px, py = view.at(x,-half-.2,-half+1); tone = self.alive(x,now) if self.old or flat else 0
                for face, more in (('top',.2),('under',-.2),('side',-.25),('front',0)):
                    if face in cube: canvas.fill(cube[face],ox+round(px),oy+round(py),palette('block',tone+more))
        return canvas

    def alive(self, place, now):
        light = bump((place-(now-self.shine)/.5*50+6)/5)*.3 if self.shine else 0
        return .66+.06*math.sin(now*1.7-place*.33)+light

    def wheel(self, now, still, number, x, wide, scale, ox, oy):
        """One wheel: its body, then the blocks on its sides."""
        canvas, palette, half, deep = self.canvas, self.palette, self.SIDE/2, self.DEEP; angle = self.angle(number,now); view = still.rolled(angle)
        light = lambda normal: max(0,.18+.62*max(0,-sum(a*b for a, b in zip(view.away,normal)))+.3*max(0,sum(a*b for a, b in zip(view.up,normal))/(2*scale)))
        normals = {'front':(0,-1,0),'back':(0,1,0),'top':(0,0,1),'under':(0,0,-1),'side':(1 if view.away[0] < 0 else -1,0,0)}; shades = {face:light(normal) for face, normal in normals.items()}
        for face, spans in sorted(view.box(x,-half,-half,wide,self.SIDE,self.SIDE).items(),key=lambda item: shades[item[0]]): canvas.fill(spans,ox,oy,palette('floor',.22+.5*shades[face]))
        if not self.new and not self.old: return
        columns = round(wide); way = -1 if self.back else 1; next_face = 'under' if self.back else 'top'
        sides = [('front',self.old,lambda c,r: (x+c,-half,half-1-r),(0,-1,0))]
        if self.new: sides.append((next_face,self.new,(lambda c,r: (x+c,-half+r,-half)) if self.back else (lambda c,r: (x+c,half-1-r,half)),(0,0,way)))
        for face, version, corner, normal in sorted(sides,key=lambda side: shades[side[0]]):
            e = .04; thick = view.box(-e,min(0,deep*normal[1])-e*(not normal[1]),min(0,deep*normal[2])-e*(not normal[2]),1+2*e,deep if normal[1] else 1+2*e,deep if normal[2] else 1+2*e)
            tile = view.box(0,0,0,1,0 if normal[1] else 1,0 if normal[2] else 1).get(face)
            if not tile: continue
            digits = self.digits(version[number],columns); shade = shades[face]; leaves = min(1,abs(angle)/80); first = face == 'front'; empty = [palette('floor',.3+.4*shade+.07*odd) for odd in (0,1)]
            ex, ey = view.at(0,deep*normal[1],deep*normal[2])
            # The ground of the blocks, so that no light comes through where their places are rounded.
            if first or len(self.landed) == len(self.slots) and not self.lost:
                canvas.fill(view.box(x,-half,-half,wide,self.SIDE,self.SIDE).get(face,()),ox,oy,palette('block',(.09*(1-leaves) if first else .22)*(.5+.6*shade)))
            for row in range(self.SIDE):
                for column in range(columns):
                    lit = (column,row) in digits; odd = (column+row)%2*palette.fine; px, py = view.at(*corner(column,row)); px, py = ox+round(px), oy+round(py); fallen = known = 1; place = x+column
                    if first: tone = (self.alive(place+row*.4,now) if lit else .09+.05*odd)-leaves*(.4 if lit else .09)
                    else:
                        index = self.number.get((number,column,row),0); came = self.landed[index]+self.FALL if index < len(self.landed) else None; tone = None
                        if came is not None and now >= came-self.FALL:
                            fallen = min(1,(now-came+self.FALL)/self.FALL); known = max(0,min(1,(self.checked*(sum(self.widths)+10)-place)/6)); past = now-came
                            ready = self.opened*(len(self.slots)+24)-index; armed = .16*bump(((now-self.armed)%1.6/1.1*(sum(self.widths)+16)-8-place-row*.5)/5) if self.armed and lit else 0
                            tone = .22+.05*odd+.08*max(0,min(1,ready/12))+.14*bump((ready-12)/14)*(0 < self.opened < 1)+armed+(.44 if lit else -.17)*known+(.35*max(0,1-past/.25) if past >= 0 else 0)+(.4*bump(known*2-1) if 0 < known < 1 else 0)
                            if self.lost: gone = out((now-self.lost-.03*(self.SIDE-row))/.45); tone = None if gone > .95 else tone*(1-gone)
                        if tone is None or fallen < 1:
                            letter = palette('block',(.42+.08*math.sin(now*2.2-place*.33))*(.5+.6*shade)) if self.ghost and lit else palette('red',.75*(1-(now-self.lost)/.9)) if self.lost and index < len(self.landed) and now-self.lost < .8 else empty[odd]
                            canvas.fill(tile,px,py,letter)
                            if tone is None: continue
                            fx, fy = still.at(0,0,(1-fallen**2)*(canvas.high/(2*scale)+1)); px += round(fx); py += round(fy)
                    level = tone*(.5+.6*shade)
                    if not (lit and known > .4 and tone > .3 or fallen < 1): canvas.fill(tile,px,py,palette('block',max(0,level))); continue
                    for part, spans in thick.items():
                        hidden = {'top':(column,row-1),'under':(column,row+1),'side':(column+(1 if view.away[0] < 0 else -1),row),'front':(column,row+1),'back':(column,row-1)}[part]
                        if part == face: canvas.fill(spans,px,py,palette('block',level+.03))
                        elif fallen < 1 or hidden not in digits: canvas.fill(spans,px,py,palette('block',tone*(.25+.5*shades[part])))
