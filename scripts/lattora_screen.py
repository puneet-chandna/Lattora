"""What people see while an installation changes. lattora_install reports its steps and knows nothing about terminals.

Steps is silent, Plain prints the lines that scripts and agents read, and Terminal draws. The drawing is done here and not
with rich, so an update has no second way for the case that a library is damaged, and only changed lines are written.
"""
from collections import deque
from itertools import groupby
import math
import os
import re
import select
import signal
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error

from lattora_context import DISK_FULL, REPOSITORY, NetworkError, target_platform, version_tuple
import lattora_ask
from lattora_palette import READABLE, abilities, few_signs
from research_runner import clip_cells, sanitize

EXPECTED = (OSError, ValueError, KeyError, tarfile.TarError, subprocess.SubprocessError)
FRAME = 1/16            # Seconds from one frame to the next, of the list. A picture gets 1/30.
TITLES = 8              # Lines of "New since" at most.
ROOM = (20, 3)          # Columns and lines that a live screen needs.

# While it waits and when it is done.
STEPS = {'find': ('Look for a new version', 'Found the new version'), 'download': ('Download', 'Downloaded'),
         'unpack': ('Unpack', 'Unpacked'), 'check': ('Check every file', 'Checked every file'),
         'install': ('Install and test it', 'Installed and tested'), 'test': ('Test it', 'Tested'),
         'switch': ('Switch to the new version', 'Switched to the new version')}
PLANS = {'update': ('find','download','unpack','check','install','switch'), 'check': ('find',), 'rollback': ('check', 'test', 'switch'), 'install': ('check', 'install', 'switch')}

# The green of the workbench in a tone that can be read on a dark and on a light background. Then the code for 16 colours.
ACCENT, GREEN, RED, MUTED = (READABLE[name] for name in ('accent','good','bad','muted'))
TRACK, DEEP, MINT, LIGHT = ((106,119,123),90), ((35,120,106),36), ((46,154,130),36), ((190,240,222),96)

PLATFORMS = {'linux-x86_64':'Linux x86-64', 'linux-arm64':'Linux ARM64', 'macos-arm64':'Apple Silicon'}

UNICODE = {'done':'✓', 'failed':'✗', 'waiting':'·', 'to':'→', 'spin':'⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏', 'turn':'⠿⠶•', 'full':'━', 'half':'╾', 'track':'─', 'more':'…'}
ASCII = {'done':'+', 'failed':'x', 'waiting':'.', 'to':'->', 'spin':'|/-\\', 'turn':'*', 'full':'=', 'half':'-', 'track':'.', 'more':'...'}

HALVES = {'done':'√', 'failed':'×', 'waiting':'·', 'to':'→', 'spin':'|/-\\', 'turn':'•', 'full':'═', 'half':'═', 'track':'─', 'more':'…'}       # For the old console of Windows.


class Steps:
    """What a change of the installation tells. This one says nothing."""
    code = 0

    def __enter__(self): return self
    def __exit__(self, *error): return None
    def begin(self, step): """This step starts, and the one before is done."""
    def part(self, title, start=0, end=1):
        """The work inside a step. The answer takes (done, total) and may be called often."""
        return lambda done, total: None
    def found(self, installed, available, notes=(), change=True):
        """Both versions, and if there is something to do. `notes` are versions with their release notes, the newest first."""
    def changed(self, version): """New commands use this version from now on."""
    def say(self, line): """A line for output that is not a terminal."""
    def note(self, line): """A line for everybody."""
    def then(self, label, command): """What the user can do next, for the last lines on a terminal."""


class Plain(Steps):
    def say(self, line):
        try: print(line, flush=True)
        except OSError: os.dup2(os.open(os.devnull,os.O_WRONLY),sys.stdout.fileno())     # Nobody reads it any more; the work goes on.
    note = say


def size(stream):
    try: columns, lines = os.get_terminal_size(stream.fileno())
    except (OSError,ValueError): columns = lines = 0
    return columns or 80, lines or 24


def fits(stream): return all(has >= needs for has, needs in zip(size(stream),ROOM))


def show(kind, active, *, retry, new=None):
    """The steps of one command. `active` finds the active version, `retry` says how to try the command again,
    and `new` is the version that will be active, if that is known already."""
    stream = sys.stdout
    if not stream or not stream.isatty() or os.environ.get('TERM','dumb') == 'dumb' or not fits(stream): return Plain()
    import lattora_motion           # It needs this module.
    # The picture of an installation has begun without the settings of the app.
    return lattora_motion.for_terminal(kind, active, retry, new, stream, os.environ if kind == 'install' else lattora_ask.recalled())


def mix(one, two, share): return tuple(round(a+(b-a)*share) for a, b in zip(one[0],two[0])), one[1]


def clean(markdown):
    """Downloaded text as one line without markup, links and control characters."""
    text = re.sub(r'\[([^][]*)\]\([^()]*\)', r'\1', sanitize(markdown[:400]))
    return ' '.join(re.sub(r'[*`]', '', text).split())


def titles(notes):
    """The short titles in the notes of one release: its "New" headings, or else the start of its first point."""
    lines = re.sub(r'!\[[^]\n]*\]\([^)\n]*\)','',notes[:100_000]).splitlines()       # Without pictures.
    found = [clean(line[7:]) for line in lines if line.startswith('**New: ')]
    if not found:
        found = [clean(line[2:]).split('. ')[0].rstrip('.') for line in lines if line.startswith('- ') and line[2:].strip()][:1]
        if found and any(line.startswith('**Fixed') for line in lines): found = ['Fixed: '+found[0]]
    return [title[0].upper()+title[1:] for title in found if title]


def news(notes, installed, available):
    """[(version, title)] of the versions after the installed one, the newest first."""
    after, last = version_tuple(installed), version_tuple(available)
    return [(version,title) for version, text in notes if after < version_tuple(version) <= last for title in titles(text)]


def seconds(value): return f'{value:.0f} s' if value < 59.5 else f'{round(value)//60} min {round(value)%60} s'


def reason(error):
    """(One short reason, what to do about it or None). The cause says more to people than its Python name."""
    cause = error.__cause__ or error
    text = ' '.join(sanitize(error).split())
    if getattr(cause,'errno',None) in DISK_FULL or any(f'[Errno {number}]' in text for number in DISK_FULL):
        return 'The disk is full.', 'Make some space free, about 600 MB.'
    if isinstance(cause,urllib.error.HTTPError):        # Also an OSError.
        if cause.code == 404: return 'This version does not exist.', 'See all versions: https://github.com/'+REPOSITORY+'/releases'
        if cause.code in (403,429): return 'GitHub allows only some requests per hour.', 'Wait some minutes.'
        return f'GitHub answered with error {cause.code}.', 'Wait some minutes.'
    if isinstance(error,NetworkError) and cause is not error:
        while isinstance(cause,urllib.error.URLError) and isinstance(cause.reason,OSError): cause = cause.reason
        why = sanitize(getattr(cause,'strerror',None) or cause)
        return 'The connection to GitHub failed: '+why[:1].lower()+why[1:]+'.', 'Check your internet connection.'
    return text, None


class Step:
    def __init__(self, name):
        self.name = name; self.title, self.after = STEPS[name]
        self.started = self.ended = None
        self.work = None        # (done, total, start, end): the part that works now, and its place in the bar.
        self.shown = 0          # The bar follows the work evenly.


class Terminal(Steps):
    frame = FRAME; moves = True
    def __init__(self, kind, active, retry, new, stream, env):
        self.kind, self.active, self.retry, self.stream = kind, active, sanitize(retry), stream
        self.before = active(); self.new = new; self.notes = (); self.extra = []; self.next = []
        self.change = self.headed = True; self.erased = False
        self.steps = [Step(name) for name in PLANS[kind]]; self.now = self.failed = None; self.done = self.over = self.woken = self.asked = self.stopping = False
        self.depth, unicode = abilities(stream,env); self.signs = ASCII if not unicode else HALVES if few_signs(env) else UNICODE
        self.drawn = []; self.cells = []; self.hurry = self.warned = self.left = False; self.lit = None
        self.speeds = deque(maxlen=10); self.speed = 0
        self.began = self.last = time.monotonic()
        self.drawing = threading.Lock(); self.stop = threading.Event(); self.thread = threading.Thread(target=self.animate,daemon=True)

    # What the installation reports. Only these run while the thread draws, so each sets few values.
    def begin(self, name):
        now = time.monotonic()
        if self.now: self.now.ended = now
        step = next(step for step in self.steps if step.name == name)
        step.started = now; self.now = step

    def part(self, title, start=0, end=1):
        step = self.now; step.title = title
        if not start: step.work, step.shown = None, 0
        def progress(done, total): step.work = (done,total,start,end)
        return progress

    def found(self, installed, available, notes=(), change=True):
        self.before, self.new, self.notes, self.change = installed, available, notes, change
        if self.steps[0].name == 'find': self.steps[0].after = f'Found {available} for {PLATFORMS[target_platform()]}'

    def changed(self, version):
        self.new, self.done = version, True
        self.now.ended, self.now = time.monotonic(), None

    def note(self, line): self.extra.append(sanitize(line))
    def then(self, label, command): self.next.append((label,sanitize(command)))

    # Drawing. A line is a list of (text, colour, bold).
    def animate(self):
        signal.pthread_sigmask(signal.SIG_BLOCK,[signal.SIGCONT])       # The other thread handles it before the next picture.
        while True:
            try:
                with self.drawing: began = time.monotonic(); self.draw(began)
            except (OSError,ValueError): return     # The terminal is gone; the work goes on.
            # A slow connection gets fewer frames, and each one shows the state of its own moment.
            took = time.monotonic()-began; wait = max(self.frame-took,2*took)
            if self.stop.wait(wait): return

    def painted(self, line, width):
        """(The line as it is written, its width in cells.) It never wraps."""
        parts = []; used = 0; cut = len(clip_cells(''.join(text for text,*_ in line),width))
        for text, colour, bold in line:
            text = text[:max(0,cut-used)]; used += len(text)
            codes = ['1'] if bold else []
            if colour and self.depth == 24: codes.append('38;2;%d;%d;%d' % colour[0])
            elif colour and self.depth == 8:
                red, green, blue = (0 if value < 48 else 1 if value < 115 else (value-35)//40 for value in colour[0])
                codes.append(f'38;5;{16+36*red+6*green+blue}')
            elif colour and self.depth: codes.append(str(colour[1]))
            parts.append((';'.join(codes),text))
        written = [(codes,''.join(text for _,text in group)) for codes, group in groupby(parts,lambda part: part[0])]
        return ''.join(f'\x1b[{codes}m{text}\x1b[0m' if codes and text else text for codes, text in written), cut

    def write(self, text):
        """One picture at once, and the cursor is hidden only inside it: whatever ends or stops the program, nothing has to be given back.
        Only a second Ctrl+C on a terminal that stands still ends inside one, and then nothing can be written that gives it back.
        Not through the stream: its lock would stop the end of the program while the terminal stands still."""
        data = ('\x1b[?2026h\x1b[?25l'+text+'\x1b[?25h\x1b[?2026l').encode(self.stream.encoding or 'ascii','replace')
        while data: data = data[os.write(self.stream.fileno(),data):]

    def draw(self, now):
        columns, height = size(self.stream); width = columns-1
        if not fits(self.stream): return        # It became too small. A frame would scroll.
        lines = self.lines(now,width)
        # A very low terminal has room for the step that works now, not for the whole list.
        if len(lines) >= height: step = self.now; lines = [self.step_line(step,now,width)] if step else []
        frame = [self.painted(line,width) for line in lines]
        texts = [text for text,_ in frame]
        if self.woken: self.woken = False; self.drawn, self.cells = [], []      # After Ctrl+Z and `fg`: below what the shell wrote.
        # A terminal that became narrower has wrapped the last frame.
        rows = sum(max(1,math.ceil(cells/columns)) for cells in self.cells)
        same = rows == len(self.cells)
        if texts != self.drawn or not same:
            # Without wrapping, if the size is just changing.
            out = ['\x1b[?7l\x1b[0m\r'+(f'\x1b[{rows}A' if rows else '')+('' if same else '\x1b[J')]
            for index, text in enumerate(texts):
                out.append(('' if same and index < len(self.drawn) and self.drawn[index] == text else text+'\x1b[K')+'\r\n')
            self.write(''.join(out)+'\x1b[J\x1b[?7h')
            self.drawn, self.cells = texts, [cells for _,cells in frame]

    def lines(self, now, width):
        passed = max(0,min(.2,now-self.last)); self.last = now
        if self.erased: return []
        head = [('  Lattora',None,True)]
        if self.new and self.before and self.new != self.before:
            head += [('  '+self.before+' '+self.signs['to']+' ',MUTED,False),*self.light(self.new,now)]
        elif self.new or self.before: head += [('  ',None,False),*self.light(self.new or self.before,now)]
        found = [[],head,[]] if self.headed else []
        for step in self.steps:
            if work := step.work:       # Ease to the real value, and quickly to the end.
                share = 1 if step.ended else work[2]+(work[3]-work[2])*min(1,work[0]/(work[1] or 1))
                step.shown += (share-step.shown)*(1-math.exp(-passed/(.05 if step.ended else .2)))
            waiting = step.started is None
            if waiting and (self.over or not self.new and self.steps[0].name == 'find'): continue
            found.append([('  '+self.signs['waiting']+' '+step.title,MUTED,False)] if waiting else self.step_line(step,now,width))
        return found

    def light(self, text, now):
        """The new version in the accent. A light runs over it once when everything is done."""
        place = (now-self.lit)/.4*(len(text)+6)-3 if self.lit else -9
        return [(char,mix(ACCENT,LIGHT,.8*max(0,1-abs(index-place)/3)),True) for index,char in enumerate(text)]

    def step_line(self, step, now, width):
        if step is self.failed: return [('  '+self.signs['failed']+' '+step.title,RED,True)]
        passed = max(0,now-(step.ended or now)); work = step.work      # Once: the other thread may change it.
        if step.ended and passed >= .25:
            what = step.after+(f' {work[1]/1e6:.0f} MB' if step.name == 'download' and work else ''); took = step.ended-step.started
            return [('  ',None,False),(self.signs['done'],mix(LIGHT,GREEN,min(1,(passed-.25)/.3)),True),(' '+what,GREEN,False),
                    (' '*(30-len(what))+seconds(took).rjust(4) if took >= .95 else '',MUTED,False)]
        # The spinner closes, becomes a point and then the check mark.
        spin = self.signs['spin']; turn = self.signs['turn']
        sign = turn[min(len(turn)-1,int(passed/.25*len(turn)))] if step.ended else spin[int((now-self.began)*12.5)%len(spin)]
        colour = GREEN if step.ended else ACCENT
        line = [('  ',None,False),(sign,colour,True),(' '+(step.title if not step.ended or work else step.after),colour,False)]
        return line+self.bar(step,work,now,width) if work else line

    def bar(self, step, work, now, width):
        """The bar with the numbers that fit next to it. Numbers have a fixed width, so nothing jumps."""
        numbers = {'percent':f'{100 if step.ended else math.floor(100*step.shown):3} %'}
        if step.name == 'download':
            done, total = work[:2]; size = f'{total/1e6:.0f}'
            if not step.ended and (not self.speeds or now-self.speeds[-1][0] >= .5):
                self.speeds.append((now,done)); first = self.speeds[0]
                self.speed = (done-first[1])/(now-first[0]) if now > first[0] else 0
            fast = self.speed/1e6
            known = self.speed > 0 and now-step.started >= 1 and not step.ended
            numbers['size'] = f'{done/1e6:.0f}'.rjust(len(size))+f' of {size} MB'
            numbers['speed'] = (f'{fast:.0f}' if fast >= 9.95 else f'{fast:.1f}').rjust(3)+' MB/s' if known else ' '*8
            left = (total-done)/self.speed if known else 0
            numbers['left'] = ((f'{max(1,left):.0f} s' if left < 99.5 else f'{left/60:.0f} min' if left < 5970 else f'{left/3600:.0f} h')+' left' if known else '').ljust(11)
        room = width-4-11-2
        for name in ('speed','percent','size'):
            if room-sum(len(text)+2 for text in numbers.values()) >= 10: break
            if len(numbers) > 1: numbers.pop(name,None)
        cells = min(30,room-sum(len(text)+2 for text in numbers.values()))
        line = [(' '*(13-len(step.title)),None,False)]
        light = (now-self.began)%2/1.4*(cells+10)-5 if self.moves else -99        # It runs along the bar, then rests a moment.
        for index in range(cells):
            share = max(0,min(1,step.shown*cells-index))    # How much of this cell is full: its form and its colour say it.
            colour = mix(TRACK,GREEN if step.ended else mix(DEEP,MINT,index/max(1,cells-1)),share)
            if share and not step.ended: colour = mix(colour,LIGHT,.75*share*max(0,1-abs(index-light)/4)**2)
            line.append((self.signs['full' if share >= .6 else 'half' if share >= .15 else 'track'],colour,False))
        return line+[('  '+text,MUTED,False) for text in numbers.values()]

    def __enter__(self):
        self.stream.flush()
        def woken(*_): self.woken = True
        signal.signal(signal.SIGCONT,woken)
        self.usual = signal.getsignal(signal.SIGTSTP)
        if self.usual != signal.SIG_IGN: signal.signal(signal.SIGTSTP,self.ctrl_z)         # Somebody can have switched it off.
        self.thread.start(); return self

    def ctrl_z(self, *_):
        """The program stops between two pictures, so that the shell does not write into half of one."""
        self.asked = True
        while self.asked and not self.stopping and not self.stop.is_set():          # At the end this thread draws, and stops in its next pause.
            self.stopping = True
            try:
                with self.drawing: self.suspend()
            finally: self.stopping = False

    def suspend(self):
        signal.signal(signal.SIGTSTP,signal.SIG_DFL); self.asked = False
        signal.raise_signal(signal.SIGTSTP); signal.signal(signal.SIGTSTP,self.ctrl_z)

    def __exit__(self, kind, error, trace):
        """Ctrl+C is the KeyboardInterrupt of Python here too: it ends the work, and after that only what is still drawn or waits."""
        self.stop.set(); stopped = isinstance(error,KeyboardInterrupt)
        self.code = 130 if stopped else 1 if error else 0
        if stopped: self.asked = False
        usual = signal.getsignal(signal.SIGINT); quicker = usual is signal.default_int_handler
        try:
            if quicker: signal.signal(signal.SIGINT,self.quicker)
            # On a terminal that stands still nothing more can be said.
            if stopped and not select.select([],[self.stream.fileno()],[],.5)[1]: self.left = True; return True
            while self.thread.is_alive(): self.thread.join(.1)
            known = stopped or isinstance(error,(type(None),*EXPECTED))
            if error is None: self.finish()
            elif known: self.fail(error,stopped)
            self.left = True
            if not known: return False
        except KeyboardInterrupt: pass
        except (OSError,ValueError): self.left = True; return self.code != 1     # The terminal is gone, so an error is told in the usual way.
        finally:
            if quicker: signal.signal(signal.SIGINT,usual)
            signal.signal(signal.SIGTSTP,self.usual)
            if self.asked: signal.raise_signal(signal.SIGTSTP)
        return True

    def quicker(self, *_):
        """At the end, the first Ctrl+C ends only the movement, at every moment: the last lines still come, also when the terminal is busy just now.
        Nobody has to wait for them: not after a second Ctrl+C, and not on a terminal that stands still. It raises once, so `__exit__` always gets to its end."""
        if self.left: return
        first = not self.warned; self.warned = self.hurry = True
        if first and select.select([],[self.stream.fileno()],[],.5)[1]: return
        self.left = True; raise KeyboardInterrupt

    def pause(self, wait):
        try:
            if not self.hurry: time.sleep(wait)
            if self.asked: self.suspend()
        except KeyboardInterrupt:
            if self.left: raise
            self.hurry = True     # Only the animation ends.

    def print(self, *line, lit=None):
        """A last line, which may be long. `lit` is the text that a light runs over."""
        width = size(self.stream)[0]-1; began = time.monotonic()
        while lit and self.moves and self.depth and not self.hurry and time.monotonic()-began < .3 and sum(len(text) for text,*_ in line) < width:
            self.lit = began+.05
            now = [part for text,colour,bold in line for part in (self.light(text,time.monotonic()) if text == lit else [(text,colour,bold)])]
            self.write('\r'+self.painted(now,width)[0]+'\x1b[K'); self.pause(FRAME)
        self.write('\r'+self.painted(line,10**6)[0]+'\x1b[K\r\n')

    def finish(self):
        now = time.monotonic(); took = now-self.began
        if self.now: self.now.ended = now
        idle = self.kind == 'check' or not self.change
        if not idle and self.moves:
            self.lit = now
            while time.monotonic() < now+.55 and not self.hurry: self.draw(time.monotonic()); self.pause(FRAME)
            self.lit = None
        self.erased = idle              # Then one line says it, without steps.
        self.draw(now+9); self.print(); self.words(took,idle)

    def words(self, took, idle):
        """What is true now, what is new and what to do next."""
        # Another command can have changed it since the lock is free.
        active = self.active()
        if active != (self.before if idle else self.new):
            self.print((f'  Lattora {active} is active now, because' if active else '  Lattora is not installed any more, because',None,False),
                       (' another command changed it.',None,False))
            self.print(); return
        text = lambda value, colour=None, bold=False: (value,colour,bold)
        done = [text('  '+self.signs['done']+' ',GREEN,True)]; name = text('Lattora ')
        newer = idle and version_tuple(self.new) > version_tuple(self.before)
        if idle and self.new == self.before:
            self.print(*done,name,text(self.new,ACCENT,True),text(' is up to date.'),lit=self.new)
        elif idle and not newer:
            self.print(*done,name,text(self.before,ACCENT,True),text(' is newer than the release '+self.new+'.'),lit=self.before)
        elif idle: self.print(text('  '),name,text(self.new,ACCENT,True),text(' is available. You have '+self.before+'.'),lit=self.new)
        else:
            verb = {'update':' is ready','rollback':' is active again','install':' is installed'}[self.kind]
            self.print(*done,name,text(self.new,ACCENT,True),text(verb+', in '+seconds(took)))
        for line in self.extra:
            for part in wrap(line,size(self.stream)[0]-5): self.print(text('    '+part,MUTED))
        rows = []
        if self.kind in ('update','check') and self.before and self.new != self.before:
            found = news(self.notes,self.before,self.new)
            if found:
                rows += [(),(text('  New since '+self.before if len(self.notes) > 1 else '  New in '+self.new,None,True),)]
                column = max(len(version) for version,_ in found)+2; shown = found[:TITLES]
                last = None; width = max(1,size(self.stream)[0]-5-column)
                for version, title in shown:
                    short = clip_cells(title,width)
                    if short != title: short = clip_cells(title,width-len(self.signs['more'])).rstrip()+self.signs['more']
                    rows.append((text('    '+('' if version == last else version).ljust(column),ACCENT),text(short))); last = version
                if len(found) > len(shown): rows.append((text(f'    and {len(found)-len(shown)} more',MUTED),))
            rows.append((text('  All changes: ',MUTED),text(f'https://github.com/{REPOSITORY}/releases/tag/v{self.new}',MUTED)))
        if self.next and (not idle or newer):
            rows += ([] if rows else [()])+[(text('  '+label+' ',MUTED),text(command,ACCENT,True)) for label, command in self.next]
        for row in rows: self.pause(min(.05,.4/len(rows))); self.print(*row)
        self.print()

    def fail(self, error, stopped):
        now = self.active(); width = min(size(self.stream)[0]-1,100)
        # The signal can come after the switch, and then nothing failed.
        if stopped and now == self.new and (self.done or now != self.before):
            if self.now: self.now.ended = time.monotonic()
            self.draw(time.monotonic()+9); self.print()
            for part in wrap(f'Lattora {now} is active now. Only the skill for AI agents may still be old.',width-2): self.print(('  '+part,None,False))
            self.print(); return
        why, advice = ('Stopped.',None) if stopped else reason(error)
        self.failed = self.now; self.over = True
        if self.now: self.now.title = STEPS[self.now.name][0]
        self.draw(time.monotonic()+9)
        lines = wrap(why,width-4)
        if len(lines) > 4: lines = [*lines[:4],self.signs['more']]
        for index, line in enumerate(lines):
            self.print(('    ' if self.now or index else '  '+self.signs['failed']+' ',RED,True),(line,None,False))
        self.print()
        if self.kind == 'check': state = None
        elif now is None: state = 'Lattora was not installed.' if self.kind == 'install' else None
        elif now == self.before: state = f'Lattora {now} is still the active version and was not changed.'
        else: state = f'Lattora {now} is active now.'
        for line in ([state] if state else [])+([advice] if advice else []):
            for part in wrap(line,width-2): self.print(('  '+part,None,False))
        # An error before the first step, a missing installation and a version that does not exist come again.
        if self.now and now == self.before and (now or self.kind == 'install') and not (advice or '').startswith('See'): self.print(('  Try again with: ',MUTED,False),(self.retry,ACCENT,True))
        self.print()


def wrap(text, width):
    lines = ['']
    for word in text.split():
        if lines[-1] and len(lines[-1])+1+len(word) > width: lines.append('')
        lines[-1] += (' ' if lines[-1] else '')+word
    return lines
