"""The pictures of an installation and of an update: what they show, and that they never harm the work."""
import fcntl
import os
import pty
import re
import shutil
import signal
import struct
import subprocess
import sys
import tarfile
import tempfile
import termios
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import build_lattora as builder
import lattora_context
import lattora_motion as motion
import lattora_scene as scene
import lattora_screen as screen
import test_lattora_screen as screens
from test_lattora_screen import shown

BASH = os.environ.get('LATTORA_TEST_BASH','/bin/bash')
AWK = os.environ.get('LATTORA_TEST_AWK') or shutil.which('awk')



def cells(written, width, height):
    """[[(sign, colour, colour behind it)]] after this output, whose lines never wrap."""
    grid = [[(' ','','')]*width for _ in range(height)]; row = column = 0; fore = back = ''
    for code, end, char in re.findall(r'\x1b\[([?\d;]*)([A-Za-z])|([^\x1b])',written):
        if char == '\r': column = 0
        elif char == '\n': row += 1
        elif char:
            if column < width: grid[row][column] = (char,fore if char != ' ' else '',back)
            column += 1
        elif end == 'A': row = max(0,row-int(code))
        elif end == 'G': column = int(code)-1
        elif end in 'KJ': grid[row][column:] = [(' ','','')]*(width-column)
        elif end == 'm':
            for part in re.findall(r'[34]8;2;\d+;\d+;\d+|[34]8;5;\d+|\d+',code):
                if part == '0': fore = back = ''
                elif part == '39': fore = ''
                elif part == '49': back = ''
                elif part[0] == '4' or part[:2] == '10': back = part
                elif part != '1': fore = part
    return grid


NAME = '''
                        ▐▌▐▌▐▌
                        ▐▌▐▌▝▀▀▀▘
                        ▐▌▝▀▀▀▀▀▘
                        ▝▀▀▀▀▀▀▀▘
             ▄
             █     ▄▄▄ ▄█▄▄█▄▄  ▄▄   ▄▄  ▄▄▄
             █    █  █  █  █   █  █ █   █  █
             █▄▄▄ ▀▄▄█  █▄ █▄  ▀▄▄▀ █   ▀▄▄█'''.splitlines()[1:]


def art(grid):
    """Only the form."""
    return [''.join('█' if back else sign for sign,_,back in line).rstrip() for line in grid]


class SceneTests(unittest.TestCase):
    """The drawings alone, at fixed moments."""
    def hall(self, columns=79, lines=19, megabytes=135, **palette): return scene.Hall(columns,lines,megabytes,scene.Palette(**palette))

    def test_the_name_at_the_end(self):
        hall = self.hall(57,14); hall.checked = 1; hall.over = 5; hall.paint(99)
        self.assertEqual(NAME,art(hall.canvas.cells())[:hall.height()])

    def test_the_number_at_the_end(self):
        counter = scene.Counter(57,14,'2.9.0',scene.Palette()); counter.meet('2.10.0',1); counter.landed = [1]*len(counter.slots); counter.opened = counter.checked = 1; counter.turned, counter.level = 3, 5
        counter.paint(99); grid = counter.canvas.cells()[:counter.height()]; ink = {back or fore for line in grid for _,fore,back in line}
        def light(cell): return sum(map(int,(cell[2] or cell[1]).split(';')[2:] or [0]))
        rows = [''.join('#' if light(cell) > 330 else '.' if cell[2] or cell[1] else ' ' for cell in line).rstrip() for line in grid]
        self.assertGreater(len(ink),3); self.assertTrue(all(set(row) <= set('#. ') for row in rows)); self.assertGreater(sum(row.count('#') for row in rows),30)

    def test_servers_are_filled_in_whole_layers_from_the_front(self):
        for megabytes in (0,1,134,135,136,400):
            hall = self.hall(megabytes=megabytes); self.assertEqual(0,hall.blocks%4); self.assertGreaterEqual(hall.blocks,megabytes); self.assertLessEqual(hall.blocks,48*hall.high)
            for number in range(0,hall.blocks,4):
                layer = [hall.flat.far(*place) for place in hall.places[number:number+4]]; self.assertEqual(min(layer),layer[0]); self.assertEqual(max(layer),layer[3])

    def installer(self, columns, lines, depth, light, feed, halves=0):
        with tempfile.TemporaryDirectory() as folder:
            given = {'columns':columns,'lines':lines,'size':134_733_102,'version':'2.10.0','depth':depth,'light':light,'halves':halves,'back':'/dev/null','clock':folder+'/clock'}
            written = subprocess.run([AWK,*(part for name, value in given.items() for part in ('-v',f'{name}={value}')),'-f',str(builder.ROOT/'packaging/scene.awk')],
                                     input=('\n'.join(feed)+'\n').encode(),capture_output=True,env={'LC_ALL':'C','PATH':os.environ['PATH']})
            self.assertEqual(b'',written.stderr); return written.stdout.decode(), (Path(folder)/'clock').read_text().split()

    def test_the_program_goes_on_with_exactly_the_picture_of_the_installer(self):
        feed = [f'0 {1000+turn/30:.3f} {min(134_733_102,turn*1_500_000)} Downloading 0 0x0' for turn in range(120)]+['0 1004.100 134733102 end 0 0x0']
        for columns, lines in ((57,14),(79,19),(119,29)):
            for depth, halves in ((24,0),(8,0),(4,0),(24,1)):
                for light in (0,1):
                    with self.subTest(columns=columns,lines=lines,depth=depth,light=light,halves=halves):
                        written, (rows,clock) = self.installer(columns,lines,depth,light,feed,halves)
                        if halves: self.assertLessEqual(set(re.findall('[\u2580-\u259f]',written)),set('▀▄▌▐█'))
                        hall = self.hall(columns,lines,depth=depth,theme='light' if light else 'dark',few=bool(halves)); hall.paint(float(clock)); self.assertEqual(lines+3,int(rows))
                        got = cells(written,columns,lines+6); want = [[(sign,fore if sign != ' ' else '',back) for sign, fore, back in line] for line in hall.canvas.cells()]
                        self.assertEqual(want,got[1:lines+1])

    def test_a_slow_download_shows_the_block_that_comes(self):
        def moment(end): return self.installer(79,19,24,0,[f'0 {1000+turn/30:.3f} {turn*8000} Downloading 0 0x0' for turn in range(end)])[0]
        def bright(written): return sum((back or fore).split(';')[2:3] > ['4'] and int((back or fore).split(';')[3]) > 150 for line in cells(written,79,25)[1:20] for _, fore, back in line if (back or fore).startswith(('38;2','48;2')))
        early, late = bright(moment(30)), bright(moment(110)); self.assertGreater(late,early)         # Its bytes, before a megabyte is there.
        # The download stopped, and the picture still moves.
        self.assertNotEqual(self.installer(79,19,24,0,['0 1000 0 Downloading 0 0x0','0 1001 0 Downloading 0 0x0'])[0].count('\x1b[38'),0)

    def test_colours_without_a_hint_can_be_read_on_white_and_on_black(self):
        def light(colour): return sum(share*((value/255+.055)/1.055)**2.4 for share, value in zip((.2126,.7152,.0722),colour))+.05
        palette = scene.Palette(theme=''); name = palette.colours[palette('block',palette.name)]
        for colour in (name,screen.ACCENT[0],screen.MUTED[0]): self.assertGreater(1.05/light(colour),3); self.assertGreater(light(colour)/.05,3)
        for env, expected in (({},''),({'COLORFGBG':'0;15'},'light'),({'COLORFGBG':'15;0'},'dark'),({'COLORFGBG':'0;default;15','LATTORA_THEME':'dark'},'dark'),({'LATTORA_THEME':'light'},'light')):
            self.assertEqual(expected,motion.ground(env))

    def test_every_terminal_gets_only_what_it_knows(self):
        for depth, unicode, codes, signs in ((8,True,r'[34]8;5;\d+',None),(4,True,r'(3|4|9|10)[0-7]',None),(0,True,'',' ░▒▓█'),(0,False,'',' .:-=+*#@'),(24,False,'',' .:-=+*#@')):
            for theme in ('dark','light',''):
                counter = scene.Counter(79,19,'2.9.0',scene.Palette(depth,theme,unicode)); counter.meet('2.10.0',0); counter.arrive(1,.5); counter.paint(3)
                hall = self.hall(depth=depth,theme=theme,unicode=unicode); hall.paint(3)
                for sign, *colours in (cell for picture in (counter,hall) for line in picture.canvas.cells() for cell in line):
                    self.assertTrue(signs is None or sign in signs,sign)
                    for colour in colours: self.assertRegex(colour,f'^({codes})?$')


class UpdateTests(screens.ScreenTests):
    """An update with its picture, when something is wrong with the picture."""
    picture = True
    for name in dir(screens.ScreenTests):
        if name.startswith('test_'): locals()[name] = None
    del name

    def assertList(self, rows): self.assertIn('  ✓ Installed and tested',rows); self.assertIn('  ✓ Lattora 2.10.0 is ready',rows); self.assertEqual(['','  Lattora  2.8.0 → 2.10.0',''],rows[:3])

    def test_a_picture_that_breaks_leaves_the_list(self):
        paint = scene.Counter.paint
        def broken(counter, now):
            if counter.new: raise ZeroDivisionError
            return paint(counter,now)
        def late(counter, now):
            if counter.level: raise ValueError('at the end')
            return paint(counter,now)
        for name, fault in (('paint',broken),('paint',late),('meet',lambda *_, **__: {}['x']),('fit',lambda _: [][0]),('height',lambda _: 1/0)):
            with self.subTest(fault=name), patch.object(scene.Counter,name,fault): code, _, rows = self.terminal('update')
            self.assertEqual((0,'2.10.0'),(code,self.active())); self.assertList(rows); self.back()
        def refuse(root): raise ValueError('no health')
        with patch.object(scene.Counter,'alone',lambda *_: 1/0): code, _, rows = self.terminal('update',health=refuse)
        self.assertEqual((1,'2.8.0'),(code,self.active())); self.assertIn('  ✗ Install and test it',rows); self.assertIn('    no health',rows)

    def test_a_computer_that_is_too_slow_gets_the_list(self):
        gave_up = threading.Event(); give_up = motion.Motion.give_up
        with patch.object(motion,'SLOW',-1), patch.object(motion.Motion,'give_up',lambda steps: give_up(steps) or gave_up.set()): code, _, rows = self.terminal('update',health=lambda root: self.assertTrue(gave_up.wait(20)))
        self.assertEqual(0,code); self.assertList(rows)

    def test_other_windows_during_an_update(self):
        for sizes, listed in ((((100,30),(60,20),(80,24)),False),(((100,30),(40,10),(80,24)),True)):
            process, got, slave = self.child('health_check')
            for columns, lines in sizes:
                # Until it has seen this window: then it clears what it drew for the other one. A list stays as it is.
                cleared = b''.join(got).count(b'\x1b[J'); fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',lines,columns,0,0))
                if not (listed and columns == 80): self.until(lambda: b''.join(got).count(b'\x1b[J') > cleared)
                time.sleep(.2)
            (self.folder/'go').touch(); self.assertEnd(process,0); self.until(lambda: b'Go back' in b''.join(got)); self.back(); written = b''.join(got).decode(); self.assertCursor(written)
            self.assertEqual(listed,'✓ Installed and tested' in re.sub(r'\x1b\[[^m]*m','',written))

    def test_a_download_that_stands_still_keeps_the_picture_moving(self):
        drawn = []; paint = scene.Counter.paint
        def seen(counter, now): drawn.append(len(counter.landed)); return paint(counter,now)
        def download(url, target, record, progress):
            progress(record['size']//2,record['size']); self.until(lambda: len(drawn) > 5 and drawn[-5] > 0)
            screens.real_download((self.folder/'archive.tar.gz').as_uri(),target,record,progress)
        with patch.object(scene.Counter,'paint',seen): self.assertEqual(0,self.terminal('update',download=download)[0])

    def test_without_movement_only_the_list(self):
        self.env['LATTORA_MOTION'] = 'off'; quiet = []
        def health(root): time.sleep(.7); quiet.append(len(self.written)); time.sleep(.4); quiet.append(len(self.written))
        self.written = []; write = screen.Terminal.write
        with patch.object(screen.Terminal,'write',lambda steps, text: self.written.append(text) or write(steps,text)): code, _, rows = self.terminal('update',health=health,animation=True)
        self.assertEqual(0,code); self.assertList(rows); self.assertLessEqual(quiet[1]-quiet[0],2); self.assertNotRegex(''.join(self.written),'[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏▀▄]')


class InstallerTests(unittest.TestCase):
    """install.sh in a real pseudo terminal, with a small archive, a curl that waits for the test, and an awk whose process is known."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='lattora motion '); self.addCleanup(folder.cleanup); self.folder = Path(folder.name).resolve()
        for name in ('home','tools','tmp'): (self.folder/name).mkdir()
        self.closed = []; self.answer = None
        self.env = {'HOME':str(self.folder/'home'),'PATH':f'{self.folder}/tools:/usr/bin:/bin:/usr/sbin:/sbin','TMPDIR':str(self.folder/'tmp'),'TERM':'xterm-256color',
                    'COLORTERM':'truecolor','LANG':'en_US.UTF-8','LATTORA_TERMINAL':'unknown 1','TEST':str(self.folder),'TEST_AWK':AWK}
        self.tool('awk','case "$*" in *columns=*) echo $$ > "$TEST/awk"; echo "$*" > "$TEST/how" ;; esac\nexec "$TEST_AWK" "$@"')
        self.tool('curl','while [ $# -gt 0 ]; do [ "$1" != -o ] || file="$2"; shift; done\n'
                  'head -c 200000 "$TEST/archive" > "$file" || exit 23\n: > "$TEST/waits"; until [ -f "$TEST/go" ]; do sleep .02; done\n'
                  '[ ! -f "$TEST/cut" ] || { echo "curl: (18) end of response" >&2; exit 18; }\ntail -c +200001 "$TEST/archive" >> "$file"')
        self.launcher(f'exec "{sys.executable}" -B "{Path(__file__).resolve()}" child "$@"')

    def tool(self, name, text): path = self.folder/'tools'/name; path.write_text('#!/bin/sh\n'+text+'\n'); path.chmod(0o755)

    def launcher(self, text):
        """The program in the archive. It gets the arguments of the real one."""
        name = 'lattora-2.10.0-'+lattora_context.target_platform(); root = self.folder/name; (root/'bin').mkdir(parents=True,exist_ok=True)
        (root/'bin/lattora').write_text('#!/bin/sh\n'+text+'\n'); (root/'bin/lattora').chmod(0o755); (root/'data').write_bytes(os.urandom(600_000))
        with tarfile.open(self.folder/'archive','w:gz') as stream: stream.add(root,arcname=name)
        self.asset = {'name':name+'.tar.gz','sha256':lattora_context.sha256(self.folder/'archive'),'size':(self.folder/'archive').stat().st_size}

    def start(self, columns=80, lines=24, env=(), before='', piped=True, errors=None, asking=False):
        """(process, what the terminal got so far, the terminal). It is the terminal of the process, so the keys work too."""
        for name in ('waits','go','installed'): (self.folder/name).unlink(missing_ok=True)
        script = self.folder/'install.sh'; script.write_text(builder.installer_script('2.10.0',{lattora_context.target_platform():self.asset}))
        master, slave = pty.openpty(); fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',lines,columns,0,0)); self.usual = termios.tcgetattr(slave); got = []
        def ready():
            os.setsid(); fcntl.ioctl(1,termios.TIOCSCTTY,0)
            for number in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP): signal.signal(number,signal.SIG_DFL)
        if piped:               # As in curl … | bash.
            source, end = os.pipe(); os.write(end,script.read_bytes()); os.close(end)
        else: source = os.open(script,os.O_RDONLY)
        command = [BASH,'-c',before+'exec "$0"',BASH] if before else [BASH]
        process = subprocess.Popen(command,stdin=source,stdout=slave,stderr=errors or slave,env={**self.env,**dict(env)},cwd=self.folder,preexec_fn=ready); os.close(source)
        def read():
            try:
                while data := os.read(master,65536):
                    got.append(data)
                    if self.answer and data.endswith(b'\x1b[c'): os.write(master,self.answer)
            except OSError: pass
        reader = threading.Thread(target=read,daemon=True); reader.start()
        def close():
            # On macOS its end waits until the terminal has everything, and after its end the terminal is gone.
            try: process in self.closed or termios.tcflow(slave,termios.TCOON)
            except termios.error: pass
            try: os.killpg(process.pid,signal.SIGKILL)
            except OSError: pass
            process.wait(20)
            if process not in self.closed: os.close(slave)
            reader.join(5)
            if process not in self.closed: os.close(master)
        self.master = master; self.addCleanup(close); self.slave = slave
        self.until(lambda: (self.folder/'waits').exists() or process.poll() is not None or asking and b'\x1b[c' in b''.join(got))
        return process, got

    def until(self, ready):
        deadline = time.monotonic()+20
        while not ready(): self.assertLess(time.monotonic(),deadline); time.sleep(.01)

    def text(self, got): return b''.join(got).decode(errors='replace')
    def go(self): (self.folder/'go').touch()
    def painted(self, got, more=3):
        """Waits for some more pictures."""
        had = self.text(got).count('\x1b[?2026l'); self.until(lambda: self.text(got).count('\x1b[?2026l') >= had+more)

    def assertEnd(self, process, got, codes=(0,), columns=80, lines=24, clean=True):
        """It ends with one of these codes, and no process, no file and no hidden cursor is left. The rows of the terminal."""
        self.assertIn(process.wait(20),codes,self.text(got)[-500:])
        def alone():
            try: os.killpg(process.pid,0)
            except OSError: return True
        self.until(alone); self.assertEqual([],os.listdir(self.folder/'tmp')); time.sleep(.05)
        text = self.text(got)
        if clean: self.assertEqual(['h','h','l'],[(re.findall(r'\x1b\[\?'+mode+'([hl])',text) or [usual])[-1] for mode, usual in (('25','h'),('7','h'),('2026','l'))])
        return shown(text,columns,lines)

    def assertInstalled(self, rows):
        text = '\n'.join(rows); self.assertRegex(text,r'(?m)^ +Installed 2\.10\.0  in \d+ s$'); self.assertNotIn('✓',text); self.assertTrue((self.folder/'installed').exists())

    def assertLines(self, rows, sign='✓'):
        self.assertRegex('\n'.join(rows),re.escape(f'  {sign} Lattora 2.10.0 is installed')); self.assertTrue((self.folder/'installed').exists())

    def test_a_download_is_a_picture(self):
        process, got = self.start(); self.painted(got); self.go(); rows = self.assertEnd(process,got)
        self.assertTrue((self.folder/'installed').exists()); self.assertInstalled(rows)
        self.assertNotIn('Downloading Lattora',self.text(got)); self.assertIn('▄',self.text(got))

    def test_an_awk_that_cannot_draw_or_ends_early_leaves_plain_lines(self):
        plain = f'Downloading Lattora 2.10.0 for {lattora_context.target_platform()}, 1 MB'
        self.tool('awk','case "$*" in *columns=*) echo "syntax error" >&2; exit 2 ;; esac\nexec "$TEST_AWK" "$@"')
        process, got = self.start(); self.go(); rows = self.assertEnd(process,got)
        self.assertEqual([plain,'Checking and unpacking the download','','  Lattora  2.10.0'],rows[:4]); self.assertLines(rows)
        self.tool('awk','case "$*" in *columns=*) echo $$ > "$TEST/awk"; echo "$*" > "$TEST/how" ;; esac\nexec "$TEST_AWK" "$@"')
        process, got = self.start(); self.painted(got); os.kill(int((self.folder/'awk').read_text()),signal.SIGKILL); time.sleep(.1); self.go()
        rows = self.assertEnd(process,got); place = rows.index('Checking and unpacking the download'); self.assertEqual(['','  Lattora  2.10.0'],rows[place+1:place+3]); self.assertLines(rows); self.assertNotIn('Killed',self.text(got))

    def test_a_picture_that_stands_still_does_not_stop_the_installation(self):
        process, got = self.start(); self.painted(got); os.kill(int((self.folder/'awk').read_text()),signal.SIGSTOP); self.go(); rows = self.assertEnd(process,got)
        self.assertLines(rows)
        # The terminal does not read any more.
        process, got = self.start(); self.painted(got); termios.tcflow(self.slave,termios.TCOOFF); self.go()
        self.until(lambda: (self.folder/'installed').exists()); termios.tcflow(self.slave,termios.TCOON); self.assertEnd(process,got)

    def test_ctrl_c_and_other_ends_leave_nothing_behind(self):
        process, got = self.start(); self.painted(got); os.write(self.master,b'\x03'); self.assertEnd(process,got,(130,-signal.SIGINT)); self.assertFalse((self.folder/'installed').exists())
        for number in (signal.SIGTERM,signal.SIGHUP):
            process, got = self.start(); self.painted(got); os.killpg(process.pid,number); self.assertEnd(process,got,(128+number,-number))
        # The window is closed.
        process, got = self.start(); self.painted(got); self.closed.append(process); os.close(self.slave); os.close(self.master)
        self.assertEnd(process,got,range(-64,256),clean=False); self.assertFalse((self.folder/'installed').exists())

    def test_ctrl_c_while_the_program_works(self):
        (self.folder/'slow').touch(); process, got = self.start(); self.painted(got); self.go(); self.until(lambda: (self.folder/'installed').exists())
        self.painted(got); os.write(self.master,b'\x03'); rows = self.assertEnd(process,got,(130,))
        self.assertEqual(['','  ✗ Install and test it','    Stopped.','','  Lattora was not installed.','  Try again with: the same installer','',''],rows[-8:])

    def test_a_signal_to_the_script_alone_waits_for_the_program(self):
        for number in (signal.SIGTERM,signal.SIGHUP):
            with self.subTest(signal=number):
                (self.folder/'slow').touch(); process, got = self.start(); self.painted(got); self.go(); self.until(lambda: (self.folder/'installed').exists())
                os.kill(process.pid,number); time.sleep(.1); (self.folder/'slow').unlink(); self.assertInstalled(self.assertEnd(process,got))

    def test_lost_messages_do_not_make_an_installation_fail(self):
        self.tool('cat','exit 1')           # As if nobody takes what the program said beside its screen.
        process, got = self.start(); self.go(); self.assertInstalled(self.assertEnd(process,got))

    def test_the_end_tells_which_version_is_active(self):
        for change in ('other','late'):             # Before the last scene, and in it.
            with self.subTest(change=change):
                (self.folder/change).touch(); process, got = self.start(); self.go(); rows = self.assertEnd(process,got); (self.folder/change).unlink()
                self.assertIn('  Lattora 2.9.0 is active now, because another command changed it.',rows); self.assertNotIn('Installed 2.10.0','\n'.join(rows))

    def test_a_failed_download_keeps_its_code_when_nobody_reads_why(self):
        self.tool('curl',': > "$TEST/waits"; until [ -f "$TEST/go" ]; do sleep .02; done; exit 6')
        for moving in ('on','off'):
            with self.subTest(motion=moving):
                reader, errors = pty.openpty(); process, got = self.start(env={'LATTORA_MOTION':moving},errors=errors); os.close(errors); os.close(reader)
                self.go(); self.assertEnd(process,got,(6,)); self.assertEqual(moving == 'on','▄' in self.text(got))

    def test_it_goes_on_in_the_background(self):
        # Some stty also set the terminal when they only read its size, and that stops a job in the background.
        # The sh of a Mac does not hand an ignored signal on to its children, so stty takes its place.
        stty = shutil.which('stty'); self.tool('stty',f'exec {stty} "$({stty} -g)" "$@"')
        process, got = self.start(before='set -m; "$0" & wait $!; exit; '); self.go(); self.assertInstalled(self.assertEnd(process,got))

    def test_after_ctrl_z_the_picture_comes_again_below_the_shell(self):
        process, got = self.start(); self.painted(got)
        os.killpg(process.pid,signal.SIGSTOP); screens.ScreenTests.stopped(self,process); time.sleep(.1); os.write(self.slave,b'\r\nshell\r\n'); os.killpg(process.pid,signal.SIGCONT)
        self.painted(got,4); self.go(); rows = self.assertEnd(process,got); place = rows.index('shell')
        self.assertInstalled(rows[place:])

    def test_another_window_during_the_download(self):
        process, got = self.start(); self.painted(got)
        for lines, columns in ((30,100),(10,40),(20,70)):
            fcntl.ioctl(self.slave,termios.TIOCSWINSZ,struct.pack('HHHH',lines,columns,0,0)); time.sleep(.7)          # Nothing is drawn in the small one.
        self.go(); rows = self.assertEnd(process,got,columns=100,lines=30); self.assertInstalled(rows)

    def test_each_failure_is_told_below_the_picture(self):
        def fails(text, title, code=1):
            process, got = self.start(); self.painted(got); self.go(); rows = self.assertEnd(process,got,(code,))
            self.assertEqual(['','  ✗ '+title,'    '+text,'','  Nothing was installed. Try again with the same command.','',''],rows[-7:]); self.assertFalse((self.folder/'installed').exists())
        (self.folder/'cut').touch(); fails('end of response','Download',18); (self.folder/'cut').unlink()
        self.asset['sha256'] = 'a'*64; fails('Download checksum mismatch.','Check the download')
        # On a full disk the last line of tar is cut off, and on a Mac it only says that something went wrong before.
        self.launcher('exit 9'); tar = shutil.which('tar')
        for lines, text in (('tar: a: No space left on device\ntar: Exiting\nlatt','a: No space left on device'),
                            ('x a: Write failed\ntar: Error exit delayed from previous errors.','The download could not be unpacked. Is the disk full?')):
            self.tool('tar',f'case "$1" in -x*) echo "{lines}"; exit 2 ;; esac\nexec {tar} "$@"'); fails(text,'Unpack')

    def test_a_full_disk_ends_the_installation_and_says_so(self):
        # No file may get a byte, not even the one that says which picture comes.
        process, got = self.start(before="trap '' XFSZ; ulimit -f 0; "); rows = self.assertEnd(process,got,(23,)); self.assertIn('  ✗ Download',rows)

    def test_the_script_may_come_from_a_file(self):
        process, got = self.start(piped=False); self.painted(got); self.go(); self.assertInstalled(self.assertEnd(process,got))

    def test_half_a_script_does_nothing(self):
        script = builder.installer_script('2.10.0',{lattora_context.target_platform():self.asset}); self.tool('mktemp',': > "$TEST/began"; exit 1')
        for part in (.3,.6,.9,.999):
            with self.subTest(part=part):
                done = subprocess.run([BASH],input=script[:int(len(script)*part)],env=self.env,capture_output=True,text=True,timeout=20); self.assertNotEqual(0,done.returncode); self.assertFalse((self.folder/'began').exists())

    def test_the_picture_needs_utf_8_and_finds_it(self):
        """In the name of the language, which the computer may not have, or only in what `locale` says."""
        for language, charmap, painted in (('nn_NO.utf8','ANSI_X3.4-1968',True),('en_IN','UTF-8',True),('de_DE','ISO-8859-1',False)):
            with self.subTest(language=language):
                self.tool('locale','echo '+charmap); process, got = self.start(env={'LANG':language}); self.go(); self.assertEnd(process,got); self.assertEqual(painted,'▄' in self.text(got))

    def test_the_terminal_says_what_its_ground_is(self):
        """And the program in the archive does not ask again."""
        self.launcher(f'echo "$LATTORA_TERMINAL" > "$TEST/told"\nexec "{sys.executable}" -B "{Path(__file__).resolve()}" child "$@"')
        for wide, ground, light in ((1,b'ffff/ffff/ffff','light=1'),(1,b'0101/0404/0909','light=0'),(2,b'ffff/ffff/ffff',None)):
            with self.subTest(wide=wide,ground=ground):
                self.answer = b'\x1b[3;1R\x1b[3;%dR\x1b]11;rgb:%s\x1b\\\x1b[?62;22c'%(1+wide,ground); (self.folder/'how').unlink(missing_ok=True)
                process, got = self.start(env={'LATTORA_TERMINAL':''}); self.go(); rows = self.assertEnd(process,got); text = self.text(got)
                self.assertEqual(1,text.count('\x1b]11;?')); self.assertFalse([row for row in rows if 'rgb' in row or ';' in row]); self.assertEqual(self.usual,termios.tcgetattr(self.slave))
                self.assertEqual(f"{'light' if light != 'light=0' else 'dark'} {wide}\n",(self.folder/'told').read_text())
                if light: self.assertIn(light,(self.folder/'how').read_text()); self.assertIn('▄',text)
                else: self.assertNotIn('▄',text); self.assertIn('Checking and unpacking the download',rows)

    def test_ctrl_c_during_the_question(self):
        process, got = self.start(env={'LATTORA_TERMINAL':''},asking=True); os.write(self.master,b'\x03'); self.assertEnd(process,got,(130,-signal.SIGINT))
        self.assertEqual(self.usual,termios.tcgetattr(self.slave)); self.assertFalse((self.folder/'waits').exists())

    def test_where_no_picture_fits_there_are_lines(self):
        for env, columns, lines in (({'NO_COLOR':'1'},80,24),({'LATTORA_MOTION':'off'},80,24),({'LC_ALL':'C'},80,24),({'TERM':'linux'},80,24),({},56,24),({},80,16)):
            with self.subTest(env=env,columns=columns,lines=lines):
                process, got = self.start(columns,lines,env); self.go(); rows = self.assertEnd(process,got,columns=columns,lines=lines)
                self.assertEqual('Checking and unpacking the download',rows[1]); self.assertLines(rows,'+' if 'TERM' in env or 'LC_ALL' in env else '✓')


def wait(file):
    deadline = time.monotonic()+20
    while file.exists() and time.monotonic() < deadline: time.sleep(.02)


def child(folder):
    """The program in the archive: the real screen, and work that is only a file."""
    active = [None]
    with screen.show('install',lambda: active[0],retry='the same installer',new='2.10.0') as steps:
        steps.begin('check'); steps.begin('install'); (Path(folder)/'installed').touch(); wait(Path(folder)/'slow'); steps.begin('switch'); active[0] = '2.10.0'; steps.changed('2.10.0'); steps.hurry = True; steps.then('Start with:','lattora')
        if (Path(folder)/'other').exists(): active[0] = '2.9.0'
        if (Path(folder)/'late').exists(): steps.hurry = False; threading.Timer(.5,active.__setitem__,(0,'2.9.0')).start()
    return steps.code


if __name__ == '__main__': sys.exit(child(os.environ['TEST'])) if sys.argv[1:2] == ['child'] else unittest.main()
