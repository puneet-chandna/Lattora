"""The pictures of an installation and of an update. Terminal in lattora_screen does the work with the terminal and says the last lines;
this puts a picture in the place of its list. If a picture cannot go on, for whatever reason, the list does.
"""
import math
import os
import re
import select
import signal
import time
from pathlib import Path

import lattora_scene as scene
import lattora_screen as screen
from lattora_screen import ACCENT, MUTED, Terminal, clip_cells, seconds, size, version_tuple

HANDED = re.compile(r'(\d+) (\d+) (\d+) (\d+) (\d+) (/.*)')       # Columns and lines of the terminal, lines of the picture, blocks, the process that draws, the folder of the installer.
LINES = 5               # Below and above the picture: one empty line each, the caption and the cursor.
TEXT = 74               # Width of the caption.
SLOW = .15              # Seconds of work for one picture. A computer that needs more several times gets the list.


def wanted(env): return env.get('LATTORA_MOTION','').lower() not in ('off','0','no','none')


def ground(env):
    """'light' or 'dark' if somebody says so, else '': then the colours can be read on both."""
    if env.get('LATTORA_THEME') in ('light','dark'): return env['LATTORA_THEME']
    last = env.get('COLORFGBG','').split(';')[-1]
    return 'light' if last in ('7','15') else 'dark' if last else ''


def hand_over(env):
    """The installer draws until now. It puts everything in its place, and says how many rows it has drawn, what its clock shows, and for which window."""
    if not (given := HANDED.fullmatch(env.get('LATTORA_SCENE',''))): return None
    folder = Path(given[6]); end = time.monotonic()+3
    try:
        (folder/'phase').write_text('end\n')
        while time.monotonic() < end:
            told = (folder/'clock').read_text() if (folder/'clock').exists() else ''
            if told.endswith('\n'):
                rows, clock, *window = told.split(); lines, columns = window[0].split('x') if window else (given[2],given[1])
                return [int(columns),int(lines),int(given[3]),int(given[4]),int(rows)], float(clock)
            time.sleep(.005)
    except (OSError,ValueError): pass
    try: os.kill(int(given[5]),signal.SIGKILL)         # Only one may draw.
    except OSError: pass
    return None


def for_terminal(kind, *given):
    """A Motion where a picture fits and is wanted, else the list of steps."""
    stream, env = given[-2:]; handed = hand_over(env) if kind == 'install' else None
    if not wanted(env): return Still(kind,*given)
    # The hall shows what the installer has loaded. Without its picture there is nothing true to show.
    if not room(size(stream)) or kind == 'install' and not handed: return Terminal(kind,*given)
    try: return Motion(kind,*given,handed)
    except Exception: return Terminal(kind,*given)


def room(window): return window[0] > scene.ROOM[0] and window[1] >= scene.ROOM[1]+LINES-2


class Still(Terminal):
    """LATTORA_MOTION=off: the list of steps with its real numbers, and nothing that moves by itself."""
    moves = False
    def __init__(self, *given):
        super().__init__(*given); self.signs = {**self.signs,'spin':self.signs['turn'][-1],'turn':self.signs['turn'][-1]}


class Motion(Terminal):
    """Only the thread that draws, and at the end the last scene, touch the picture. What the installation reports are values, so a picture cannot break the work."""
    frame = 1/30
    def __init__(self, kind, active, retry, new, stream, env, handed=None):
        super().__init__(kind,active,retry,new,stream,env)
        self.palette = scene.Palette(self.depth,ground(env),self.signs is screen.UNICODE); self.rows = []; self.picture = None
        self.told = self.met = self.listed = False; self.slow = 0; self.handed = handed
        if handed: *window, _, _, rows = handed[0]; self.began = time.monotonic()-handed[1]; self.rows = [None]*rows
        self.fit()
        if handed: self.shape = tuple(window)         # In another window the first frame clears the picture of the installer.

    # The picture for this size of the terminal.
    def fit(self):
        columns, lines = size(self.stream); self.shape = columns, lines; wide = columns-1; high = min(lines-LINES,34)
        if self.kind == 'check': high = min(high,13)
        old = self.picture
        if self.kind == 'install':
            self.picture = scene.Hall(wide,high,self.handed[0][3],self.palette)
            if old: self.picture.checked, self.picture.armed, self.picture.over = old.checked, old.armed, old.over
        else:
            self.picture = scene.Counter(wide,high,self.before or '0.0.0',self.palette,self.kind == 'rollback')
            if old and old.new:
                self.picture.meet('.'.join(old.new),old.met,old.ghost)
                for name in ('landed','opened','checked','armed','turned','level','lost','shine'): setattr(self.picture,name,getattr(old,name))
                self.picture.landed = old.landed[:len(self.picture.slots)]

    def found(self, *given, **more):
        super().found(*given,**more); self.told = True

    def clock(self): return time.monotonic()-self.began

    def follow(self, passed):
        """The state of the work goes into the picture, eased, so that a jump becomes a movement."""
        step = self.now; now = self.clock(); picture = self.picture
        if self.told and not self.met:
            self.met = True
            if self.change or version_tuple(self.new) > version_tuple(self.before): picture.meet(self.new,now,ghost=not self.change)
        if self.done and self.kind == 'install': picture.over = picture.over or now
        elif self.done: picture.turned = picture.turned or now
        def share(name):
            """How much of a step is done. The other thread may change it at any time."""
            item = next((item for item in self.steps if item.name == name and item.started),None); work = item and item.work
            return 0 if not item else 1 if item.ended else work[0]/(work[1] or 1) if work else 0
        whole = self.kind == 'install' or picture.new and len(picture.landed) == len(picture.slots)
        if self.kind == 'update' and picture.new:
            picture.arrive(now,share('download'))
            if whole: picture.opened += max(0,min(share('unpack')-picture.opened,1.6*passed))
        # Checking is the light: the files that are checked, and all of them when the next step starts.
        if whole: picture.checked += max(0,min(share('check')-picture.checked,1.4*passed))
        if step and step.name in ('install','test') and picture.checked >= 1 and not picture.armed: picture.armed = now
        if self.kind != 'install' and picture.turned and not picture.level and now > picture.turned+picture.ends()-.12: picture.level = now

    # Drawing.
    def lines_below(self, now):
        """The caption: name and step on the left, numbers on the right. Everything has its place, so nothing jumps."""
        if self.kind == 'install' and self.picture.over: return [[]]         # Nothing beside the moment itself.
        wide = min(self.shape[0]-5,TEXT); left = [('Lattora ',None,True)]
        if self.new and self.before and self.new != self.before: left += [(self.before+' '+self.signs['to']+' ',MUTED,False),(self.new,ACCENT,True)]
        elif self.new or self.before: left += [(self.new or self.before,ACCENT,True)]
        step = self.now or next((step for step in reversed(self.steps) if step.ended),None); right = []
        if step:
            left.append(('   '+(step.title if not step.ended else 'Switched back' if self.kind == 'rollback' and step.name == 'switch' else step.after),None,False)); work = step.work
            if step.name == 'download' and work:
                done, total = work[:2]; big = f'{total/1e6:.0f}'
                if not step.ended and (not self.speeds or now-self.speeds[-1][0] >= .5):
                    self.speeds.append((now,done)); first = self.speeds[0]; self.speed = (done-first[1])/(now-first[0]) if now > first[0] else 0
                numbers = [f'{done/1e6:.0f}'.rjust(len(big))+f' of {big} MB']
                if self.speed > 0 and now-step.started >= 1 and not step.ended:
                    fast = self.speed/1e6; rest = (total-done)/self.speed
                    numbers += [(f'{fast:.0f}' if fast >= 9.95 else f'{fast:.1f}').rjust(3)+' MB/s',(f'{max(1,rest):.0f} s' if rest < 99.5 else f'{rest/60:.0f} min' if rest < 5970 else f'{rest/3600:.0f} h').rjust(6)+' left']
                right = [('   '.join(numbers),MUTED,False)]
            elif work and not step.ended: right = [(f'{math.floor(100*(work[2]+(work[3]-work[2])*min(1,work[0]/(work[1] or 1)))):3} %',MUTED,False)]
        used = lambda line: sum(len(text) for text,*_ in line)
        while right and used(left)+used(right)+2 > wide:
            parts = right[0][0].split('   '); right = [('   '.join(parts[:-1]),MUTED,False)] if len(parts) > 1 else []
        return [[(' '*max(2,(self.shape[0]-1-wide)//2),None,False),*left,(' '*(wide-used(left)-used(right)),None,False),*right]]

    def draw(self, now):
        if self.listed: super().draw(now); return
        began = time.thread_time()
        try: rows = self.picture_at(now) if room(size(self.stream)) else None
        except OSError: raise
        except Exception: rows = None
        self.slow += time.thread_time()-began > SLOW
        if rows is None or self.slow > 5: self.give_up()
        else: self.put(rows)

    def give_up(self):
        """From here to the end the list of steps, in the place of the picture."""
        self.listed = True; self.frame = Terminal.frame; rows, self.rows = self.rows, []
        self.write('\r'+(f'\x1b[{min(len(rows),size(self.stream)[1]-1)}A' if rows and not self.woken else '')+'\x1b[J')

    def picture_at(self, now):
        if self.woken: self.woken = False; self.rows = []         # After Ctrl+Z and `fg`: below what the shell wrote.
        if size(self.stream) != self.shape:
            self.fit(); old = len(self.rows); self.rows = []; self.write('\r'+(f'\x1b[{min(old,self.shape[1]-1)}A' if old else '')+'\x1b[J')
        passed = max(0,min(.2,now-self.last)); self.last = now; self.follow(passed); self.picture.paint(now-self.began)
        return [[]]+self.picture.canvas.cells()+[[]]+self.lines_below(now)

    def put(self, rows):
        """Writes only the cells that changed. The cursor waits below the last row."""
        if self.woken: self.woken = False; self.rows = []
        old = self.rows; width = self.shape[0]-1; out_ = ['\x1b[?7l\r'+(f'\x1b[{len(old)}A' if old else '')]; kept = []
        for index, row in enumerate(rows):
            before = old[index] if index < len(old) else None
            if row and isinstance(row[0][0],str) and len(row[0]) == 3 and isinstance(row[0][2],str):       # Cells of a picture.
                if before is not row:
                    out_.append(self.changes(before if isinstance(before,list) and len(before) == len(row) else None,row))
                kept.append(row)
            else:
                text = self.painted(row,width)[0] if row else ''; kept.append(text)
                if text != before: out_.append(text+'\x1b[K')
            out_.append('\r\n')
        self.write(''.join(out_)+('\x1b[J' if len(old) > len(rows) else '')+'\x1b[?7h'); self.rows = kept

    def changes(self, before, row):
        parts = []; column = -1; fore = back = ''
        if before is None: parts.append('\x1b[K')
        for index, cell in enumerate(row):
            if before is not None and before[index] == cell: continue
            if before is None and cell[0] == ' ' and not cell[2]: continue
            if column != index: parts.append(f'\x1b[{index+1}G')
            sign, one, two = cell; codes = []
            if one != fore and sign != ' ':
                codes.append(one or '39'); fore = one
            if two != back: codes.append(two or '49'); back = two
            if codes: parts.append('\x1b['+';'.join(codes)+'m')
            parts.append(sign); column = index+1
        if fore or back: parts.append('\x1b[0m')
        return ''.join(parts)

    # The end.
    def ending(self, scene_, *given):
        """The last scene and its words, or without a picture those of the list."""
        if not self.listed:
            try: self.follow(0); scene_(*given)
            except OSError: raise
            except Exception: self.give_up()

    def shown(self, draw, *given):
        """One picture of the end. Ctrl+C ends only the movement, and what it broke is drawn again, if the terminal still takes it."""
        try: draw(*given)
        except KeyboardInterrupt:
            if not select.select([],[self.stream.fileno()],[],.5)[1]: raise
            self.hurry = True; self.rows = [None]*len(self.rows)

    def play(self, until):
        while (moment := time.monotonic())-self.began < until and not self.hurry and not self.listed:
            self.shown(self.draw,moment); self.pause(max(0,min(1/30,until+self.began-moment)-(time.monotonic()-moment)))

    def still(self, at):
        """The last picture, also if somebody ended the movement."""
        self.picture.paint(at); return self.picture.canvas.cells()

    def finish(self):
        took = time.monotonic()-self.began; idle = self.kind == 'check' or not self.change
        if self.now: self.now.ended = time.monotonic()
        if self.kind == 'install': self.ending(self.last_words,took)
        else: self.ending(self.last_number,took,idle)
        if self.listed: super().finish()

    def last_words(self, took):
        if self.active() != self.new: self.give_up(); return           # The list says what is true now.
        hall = self.picture; joined = hall.over+hall.OFF+hall.TURN; self.play(joined-1/30)
        if self.listed: return
        hall = self.picture; wide = self.shape[0]-1
        def middle(line): return [(' '*max(0,(wide-sum(len(text) for text,*_ in line))//2),None,False),*line]
        words = [[],middle([('Installed',None,True),(' '+self.new,ACCENT,True),(f'  in {seconds(took)}',MUTED,False)])]
        words += [middle([(clip_cells(line,wide-4),MUTED,False)]) for line in self.extra]+[[]]
        given = self.next; labels = [label for label,_ in given]
        if labels == ['First open a new terminal, or run:','Start with:']: given = [('Open a new terminal and start with',given[1][1]),('or first run',given[0][1])]
        for label, command in given:
            one, two = (label+' ',MUTED,False), (command,ACCENT,True)
            words += [middle([one,two])] if len(label)+len(command)+1 <= wide else [middle([one]),[two]]
        # The words come one after the other while the light runs over the name.
        name = hall.height(); room_for = max(0,self.shape[1]-2-name)
        while (now := self.clock()) < hall.over+hall.ends()+.12 and not self.hurry:
            self.shown(lambda: self.put([[]]+self.still(now)[:name]+words[:min(room_for,max(0,int((now-joined)/.09)))])); self.pause(1/30)
        if self.active() != self.new: self.give_up(); return           # Changed during the last scene.
        self.hurry = False; self.shown(self.end_with,[[]]+self.still(hall.over+99)[:name]+words+[[]])

    def end_with(self, rows): self.put(rows); self.rows = []

    def last_number(self, took, idle):
        counter = self.picture; now = self.clock()
        if not idle: self.play(counter.turned+counter.ends()); self.picture.level = self.picture.level or self.clock(); self.play(self.picture.level+counter.LEVEL)
        elif not counter.new: counter.level = now; counter.shine = now+.2; self.play(now+.75)
        else: self.play(counter.met+.9)
        if self.listed: return
        counter = self.picture; cells = self.still(self.clock() if counter.ghost else counter.level+99)
        self.hurry = False; self.shown(self.end_with,[[]]+(cells if counter.ghost else cells[:counter.height()])+[[]]); self.words(took,idle)

    def fail(self, error, stopped):
        self.ending(self.last_glow,stopped); super().fail(error,stopped)

    def last_glow(self, stopped):
        """What was loaded glows once in red and is gone. The version that runs stays, and below it stands only the step that failed."""
        now = self.clock(); picture = self.picture; cells = []
        if not (stopped and self.done):
            if self.kind == 'install' or picture.new: picture.lost = now
            self.play(now+.9)
            if self.kind != 'install' and self.before and self.active() == self.before and not self.listed:
                picture = self.picture; picture.alone(self.clock()); picture.level = self.clock(); self.play(picture.level+picture.LEVEL)
        if self.listed: return
        if self.kind != 'install' and self.before: self.picture.level = self.picture.level or self.clock(); cells = self.still(1e6)[:self.picture.height()]
        self.shown(self.end_with,([[]]+cells if cells else [])+[[]]); self.listed = True; self.headed = False; self.steps = [self.now] if self.now else []
