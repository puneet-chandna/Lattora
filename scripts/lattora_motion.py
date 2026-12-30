"""The scenes of an installation and of an update, on the terminal of lattora_screen. Terminal does the work with the terminal and says the last lines;
this only adds a picture above them. PROTOTYPE: the final words and the small windows still need tests like those of Terminal."""
import math
import os
import re
import select
import sys
import termios
import time

import lattora_scene as scene
import lattora_screen as screen
from lattora_screen import ACCENT, GREEN, MUTED, RED, Terminal, clip_cells, seconds, sanitize, size, version_tuple

HANDED = re.compile(r'(\d+) (\d+) (\d+) (\d+) (\d+) ([\d.]+)')    # Columns and lines of the terminal, lines of the picture, blocks, rows that are drawn, clock.
LINES = 5               # Below and above the picture: one empty line each, the caption and the cursor.
TEXT = 74               # Width of the caption.


def wanted(env): return env.get('LATTORA_MOTION','').lower() not in ('off','0','no','none')


def ground(env):
    """'light' if the terminal says so. PROTOTYPE: only LATTORA_THEME and COLORFGBG, a question to the terminal (OSC 11) can come later."""
    if env.get('LATTORA_THEME') in ('light','dark'): return env['LATTORA_THEME']
    last = env.get('COLORFGBG','').split(';')[-1]
    return 'light' if last in ('7','15') else 'dark'


def for_terminal(kind, *given):
    """A Motion where a picture fits and is wanted, else the list of steps."""
    stream, env = given[-2:]; columns, lines = size(stream)
    if not wanted(env) or columns < scene.ROOM[0] or lines < scene.ROOM[1]+LINES-2: return Terminal(kind,*given)
    # The hall shows what the installer has loaded. Without its picture there is nothing true to show.
    if kind == 'install' and not HANDED.fullmatch(env.get('LATTORA_SCENE','')): return Terminal(kind,*given)
    return Motion(kind,*given)


class Motion(Terminal):
    frame = 1/30
    def __init__(self, kind, active, retry, new, stream, env):
        super().__init__(kind,active,retry,new,stream,env)
        self.theme = ground(env); self.palette = scene.Palette(self.depth,self.theme,self.signs is screen.UNICODE); self.rows = []; self.shape = None; self.picture = None
        self.texts = []; self.share = 0.; self.handed = None
        if kind == 'install':
            given = HANDED.fullmatch(env['LATTORA_SCENE'])
            *self.handed, clock = *map(int,given.groups()[:5]), float(given[6]); self.began -= clock
            if [*size(stream)] == self.handed[:2]: self.rows = [None]*self.handed[4]
        self.fit()

    # The picture for this size of the terminal.
    def fit(self):
        columns, lines = size(self.stream); self.shape = columns, lines; wide = min(columns-1,132); high = min(lines-LINES,34)
        if self.kind in ('check',): high = min(high,13)
        old = self.picture
        if self.kind == 'install':
            self.picture = scene.Hall(wide,high,self.handed[3],self.palette); self.picture.full(-9); self.picture.opened = 1.
            if old: self.picture.checked, self.picture.over = old.checked, old.over
        else:
            self.picture = scene.Counter(wide,high,self.before or '0.0.0',self.palette,self.kind == 'rollback')
            if old and old.new:
                self.picture.meet('.'.join(old.new),old.met,old.ghost)
                for name in ('landed','opened','checked','armed','turned','level','lost','shine'): setattr(self.picture,name,getattr(old,name))
                self.picture.landed = old.landed[:len(self.picture.slots)]
        self.indent = (columns-1-wide)//2

    def found(self, installed, available, notes=(), change=True):
        super().found(installed,available,notes,change); newer = version_tuple(available) > version_tuple(installed)
        if change or newer: self.picture.meet(available,self.clock(),ghost=not change)

    def changed(self, version):
        super().changed(version); now = self.clock()
        if self.kind == 'install': self.picture.over = now
        else: self.picture.turned = now

    def clock(self): return time.monotonic()-self.began

    def follow(self, passed):
        """The state of the work goes into the picture, eased, so that a jump becomes a movement."""
        step = self.now; now = self.clock(); picture = self.picture
        if self.kind in ('update','check') and picture.new and not picture.ghost:
            for item in self.steps:
                if item.name == 'download' and item.work: picture.arrive(now,item.work[0]/(item.work[1] or 1))
                if item.name == 'unpack' and item.started and (goal := 1 if item.ended else item.work[0]/(item.work[1] or 1) if item.work else 0) and len(picture.landed) == len(picture.slots):
                    picture.opened += max(0,min(goal-picture.opened,1.6*passed))
        if step and step.name in ('install','test') and self.kind != 'install' and picture.checked >= 1 and not picture.armed: picture.armed = now
        # Checking is the light: the files that are checked, and all of them when the next step starts.
        goal = 0
        for item in self.steps:
            if item.name == 'check' and item.started: goal = 1 if item.ended else (item.work[0]/(item.work[1] or 1) if item.work else 0)
        goal = goal if picture is not None and (self.kind == 'install' or picture.new and (picture.back or len(picture.landed) == len(picture.slots))) else 0
        picture.checked += max(0,min(goal-picture.checked,1.4*passed)) if goal else 0

    # Drawing.
    def lines_below(self, now):
        """The caption: name and step on the left, numbers on the right. Everything has its place, so nothing jumps."""
        if self.texts: return self.texts
        wide = min(self.shape[0]-5,TEXT); left = [('Lattora ',None,True)]
        if self.new and self.before and self.new != self.before: left += [(self.before+' '+self.signs['to']+' ',MUTED,False),(self.new,ACCENT,True)]
        elif self.new or self.before: left += [(self.new or self.before,ACCENT,True)]
        step = self.now or next((step for step in reversed(self.steps) if step.ended),None); right = []
        if step:
            left.append(('   '+(step.title if not step.ended else step.after),None,False)); work = step.work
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
        if size(self.stream) != self.shape:
            self.fit(); old = len(self.rows); self.rows = []; self.write('\r'+(f'\x1b[{min(old,self.shape[1]-1)}A' if old else '')+'\x1b[J')
        passed = max(0,min(.2,now-self.last)); self.last = now; self.follow(passed); picture = self.picture; picture.paint(now-self.began); cells = picture.canvas.cells()
        rows = [[]]+cells+[[]]+self.lines_below(now)
        if self.woken: self.woken = False; self.rows = []
        self.put(rows)

    def put(self, rows):
        """Writes only the cells that changed. The cursor waits below the last row."""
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
            if column != index: parts.append(f'\x1b[{index+self.indent+1}G')
            sign, one, two = cell; codes = []
            if one != fore and sign != ' ':
                codes.append(one or '39'); fore = one
            if two != back: codes.append(two or '49'); back = two
            if codes: parts.append('\x1b['+';'.join(codes)+'m')
            parts.append(sign); column = index+1
        if fore or back: parts.append('\x1b[0m')
        return ''.join(parts)

    # The end.
    def finish(self):
        now = time.monotonic(); took = now-self.began
        if self.now: self.now.ended = now
        idle = self.kind == 'check' or not self.change
        with Keys() as keys:
            def play(until):
                while (moment := time.monotonic())-self.began < until and not self.hurry and not keys.pressed(): self.draw(moment); self.pause(max(0,1/30-(time.monotonic()-moment)))
            if self.kind == 'install': self.last_words(took,play)
            else: self.last_number(took,play,idle)

    def still(self, at):
        """The last picture, also if somebody ended the movement."""
        self.picture.paint(at); return self.picture.canvas.cells()

    def last_words(self, took, play):
        hall = self.picture; joined = hall.over+hall.OFF+hall.TURN; play(joined+.1); wide = self.shape[0]-1
        middle = lambda line: [(' '*max(2,(wide-sum(len(text) for text,*_ in line))//2),None,False),*line]
        words = [middle([(f'{self.new} is installed',None,False),(f', in {seconds(took)}' if took >= .95 else '',MUTED,False)])]
        words += [middle([(clip_cells(line,wide-4),MUTED,False)]) for line in self.extra]+[[]]
        words += [middle([(label+' ',MUTED,False),(command,ACCENT,True)]) for label, command in self.next]
        rows = len(self.rows)
        for number in range(1,len(words)+1): self.texts = words[:number]; self.draw(time.monotonic()); play(self.clock()+.09)
        play(hall.over+hall.ends()+.05); self.hurry = False
        self.put([[]]+self.still(hall.over+99)+[[]]+words); self.rows = []; self.write('\r\n')

    def last_number(self, took, play, idle):
        counter = self.picture; now = self.clock()
        if not idle:
            play(counter.turned+counter.ends()-.05); counter.old = counter.new if self.hurry else counter.old
            counter.level = self.clock(); play(counter.level+counter.LEVEL)
        elif not counter.new: counter.level = now; counter.shine = now+.2; play(now+.75)
        else: play(counter.met+.9)
        cells = self.still(self.clock() if counter.ghost else 1e6 if idle else counter.level+99); filled = [any(cell != (' ','','') for cell in row) for row in cells]
        if any(filled): cells = cells[filled.index(True):len(filled)-filled[::-1].index(True)]
        # The number stays where the words begin: at the left edge.
        left = min((index for row in cells for index, cell in enumerate(row) if cell != (' ','','')),default=0); self.indent = 2; cells = [row[left:] for row in cells]
        self.put([[]]+cells+[[]]); self.rows = []; self.finish_words(took,idle)

    def finish_words(self, took, idle):
        """The words of Terminal.finish without its list. PROTOTYPE: in the end both should share this."""
        self.hurry = False; show, self.draw, start = self.draw, (lambda now: None), self.began; first, self.print = self.print, None
        skipped = [2 if not idle else 1]
        def say(*line, lit=None):
            if not line and skipped[0]: skipped[0] = 0; return
            first(*line,lit=lit)
        self.print = say
        try: Terminal.finish(self)
        finally: self.draw, self.print = show, first

    def fail(self, error, stopped):
        now = self.clock(); picture = self.picture
        if not (stopped and self.done):
            if self.kind == 'install': picture.lost = now
            else: picture.lost = now if picture.new else None
            until = now+.9
            while self.clock() < until and not self.hurry: self.draw(time.monotonic()); self.pause(1/30)
            if self.kind != 'install' and self.before and self.active() == self.before:
                picture.alone(self.clock()); picture.level = self.clock(); until = self.clock()+picture.LEVEL
                while self.clock() < until and not self.hurry: self.draw(time.monotonic()); self.pause(1/30)
        cells = [] if self.kind == 'install' or not self.before else self.still(1e6); filled = [any(cell != (' ','','') for cell in row) for row in cells]
        if any(filled): cells = cells[filled.index(True):len(filled)-filled[::-1].index(True)]; left = min(index for row in cells for index, cell in enumerate(row) if cell != (' ','','')); self.indent = 2; cells = [row[left:] for row in cells]
        self.put(([[]]+cells if cells else [])+[[]]); self.rows = []; self.drawn, self.cells = [], []
        failed = self.now
        if failed: self.steps = [failed]
        show, self.draw = self.draw, lambda now: self.print(*Terminal.step_line(self,failed,now,99)) if failed else None
        try: Terminal.fail(self,error,stopped)
        finally: self.draw = show


class Keys:
    """Any key ends the last scene. The key stays in the queue for the shell, and the terminal gets its settings back in every case but SIGKILL."""
    def __enter__(self):
        self.saved = None
        try:
            self.input = os.open('/dev/tty',os.O_RDONLY|os.O_NONBLOCK); self.saved = termios.tcgetattr(self.input); quiet = termios.tcgetattr(self.input)
            quiet[3] &= ~(termios.ICANON|termios.ECHO); termios.tcsetattr(self.input,termios.TCSANOW,quiet)
        except (OSError,termios.error): self.saved = None
        return self

    def pressed(self): return self.saved is not None and bool(select.select([self.input],[],[],0)[0])

    def __exit__(self, *error):
        if self.saved is not None: termios.tcsetattr(self.input,termios.TCSANOW,self.saved); os.close(self.input)
