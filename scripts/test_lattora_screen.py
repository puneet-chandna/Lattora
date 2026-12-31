"""The screen of an update in a real pseudo terminal, with small packages and without a network."""
import fcntl
import hashlib
import io
import json
import os
import pty
import re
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
import urllib.error
from pathlib import Path
from unittest.mock import patch

import lattora
import lattora_ask
import lattora_context
import lattora_install as install
import lattora_motion as motion
import lattora_screen as screen


def shown(written, width, height):
    """All rows of a terminal after this output, also those that left the window at the top. It knows only what the screen uses."""
    written = written.replace(lattora_ask.QUESTION.decode(),'')          # It leaves nothing.
    above, rows, row, column, wrap = [], [[] for _ in range(height)], 0, 0, True
    for code, end, char in re.findall(r'\x1b\[([?\d;]*)([A-Za-z])|([^\x1b])', written):
        if char == '\r': column = 0
        elif char:
            if char == '\n' or column == width and wrap:
                if row == height-1: above.append(rows.pop(0)); rows.append([])
                else: row += 1
                if char == '\n': continue
                column = 0
            column = min(column,width-1); rows[row] += [' ']*(column+1-len(rows[row])); rows[row][column] = char; column += 1
        elif end == 'A': row = max(0,row-int(code))
        elif end == 'G': column = int(code)-1
        elif end in 'KJ':
            del rows[row][column:]
            if end == 'J': rows[row+1:] = [[] for _ in rows[row+1:]]
        elif code == '?7': wrap = end == 'h'
        else: assert end in 'mhl', end
    return [''.join(line).rstrip() for line in above+rows[:row+1]]


class ScreenTests(unittest.TestCase):
    """All of this with the list of steps, and what is not about the list again with the picture, in PictureTests."""
    picture = False

    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.addCleanup(signal.signal,signal.SIGINT,signal.signal(signal.SIGINT,signal.default_int_handler))    # A shell turns Ctrl+C off for its background jobs.
        self.folder = Path(folder.name).resolve(); self.home = self.folder/'home'; self.home.mkdir()
        self.env = {'HOME':str(self.home),'PATH':os.environ['PATH'],'TERM':'xterm-256color','COLORTERM':'truecolor','LANG':'en_US.UTF-8','LATTORA_TERMINAL':'unknown 1','SHELL':'/bin/bash'}
        self.base = self.home/'.local/share/lattora'
        self.notes = [('2.10.0','**New: a better `screen`**\n\n- Text.\n'),('2.9.0','**New: which VM is where**\n'),('2.8.0','**New: old**')]
        install.install_staged(self.bundle('2.8.0'),env=self.env,health=lambda root: None,modify_path=False)

    def bundle(self, version):
        root = self.folder/('bundle-'+version); (root/'files').mkdir(parents=True,exist_ok=True); (root/'bin').mkdir(exist_ok=True); files = {}
        (root/'bin/lattora').write_text('#!/bin/sh\n'); (root/'bin/lattora').chmod(0o755)
        for number in range(40):
            (root/f'files/{number}').write_text(version*(number+1))
        for path in (*(root/'files').iterdir(),root/'bin/lattora'):
            files[path.relative_to(root).as_posix()] = {'sha256':lattora_context.sha256(path),'size':path.stat().st_size}
        (root/'distribution.json').write_text(json.dumps({'schema':1,'product':'lattora','version':version,'platform':lattora_context.target_platform(),
            'source_revision':'a'*40,'source_dirty':False,'verification':{'java':'PASS','python':'PASS'},'files':files}))
        return root

    def patched(self, version='2.10.0', health=None, download=None, follow=None):
        archive = self.folder/'archive.tar.gz'
        with tarfile.open(archive,'w:gz') as stream: stream.add(self.bundle(version),arcname='bundle')
        asset = {'name':'archive.tar.gz','sha256':lattora_context.sha256(archive),'size':archive.stat().st_size}
        return (patch.object(install,'discover_release',return_value=({'version':version,'notes':self.notes},asset)),
                patch.object(install,'RELEASE_URL',self.folder.as_uri()+'/'), patch.object(install,'health_check',health or (lambda root: None)),
                patch.object(install,'follow_version',follow or (lambda say: say('Added a skill.'))),
                patch.object(install,'download',download or (lambda url, target, record, progress: real_download(archive.as_uri(),target,record,progress))))

    def run_in(self, stream, arguments, env=(), **options):
        """The exit code of one command whose output goes to this stream."""
        with patch.dict(os.environ,{**self.env,**dict(env)},clear=True), patch('sys.stdout',stream), patch.object(motion,'room',motion.room if self.picture else lambda window: False):
            patches = self.patched(**options)
            try:
                for item in patches: item.start()
                return lattora.main(arguments)
            finally:
                for item in reversed(patches): item.stop()

    def terminal(self, *arguments, columns=80, lines=24, env=(), animation=False, live=True, whole=True, **options):
        """(exit code, everything written, the rows at the end) of a command in a terminal."""
        master, slave = pty.openpty(); kept = os.dup(slave); fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',lines,columns,0,0)); got = []
        def read():
            while not got or not got[-1].endswith(b'\0'): got.append(os.read(master,65536))
        reader = threading.Thread(target=read); reader.start(); finish = motion.Motion.finish if self.picture else screen.Terminal.finish
        def quick(steps): steps.hurry = not animation; finish(steps)
        try:
            with patch.object(motion.Motion if self.picture else screen.Terminal,'finish',quick), open(slave,'w',encoding='utf-8',newline='') as stream: code = self.run_in(stream,list(arguments),env,**options)
        finally: os.write(kept,b'\0'); reader.join(10); os.close(kept); os.close(master)     # macOS may drop what is unread at the last close.
        written = b''.join(got).decode(errors='strict' if whole else 'replace').removesuffix('\0')
        if whole: self.assertCursor(written)
        self.assertEqual(live,'\x1b' in written)
        # A busy computer can need some seconds.
        return code, written, [re.sub(r'(, in)? +\d+ s$','',row) for row in shown(written,columns,lines)]

    def words(self, rows):
        """What stands below the picture."""
        return ['',*rows[next(index for index, row in enumerate(rows) if re.match(r'  ([✓✗+x] |Lattora )',row)):]] if self.picture else rows

    def drawn(self): return screen.Terminal('update',lambda: '2.8.0','again',None,io.StringIO(),self.env)

    def active(self): return (self.base/'current').resolve().name

    def assertCursor(self, written):
        """It is hidden only inside one picture, and that comes as a whole."""
        self.assertEqual('',re.sub(r'\x1b\[\?2026h\x1b\[\?25l((?!\?25|\?2026).)*\x1b\[\?25h\x1b\[\?2026l','',written,flags=re.DOTALL) if '\x1b' in written else '')

    def assertClean(self):
        self.assertEqual([],[*self.base.glob('.download-*'),*(self.base/'versions').glob('.staging-*')])

    def test_an_update_shows_every_step_and_what_is_new(self):
        code, written, rows = self.terminal('update',animation=True)
        self.assertEqual((0,'2.10.0'),(code,self.active())); self.assertClean()
        platform = screen.PLATFORMS[lattora_context.target_platform()]
        self.assertEqual(['','  Lattora  2.8.0 → 2.10.0','','  ✓ Found 2.10.0 for '+platform,'  ✓ Downloaded 0 MB','  ✓ Unpacked','  ✓ Checked every file',
                          '  ✓ Installed and tested','  ✓ Switched to the new version','','  ✓ Lattora 2.10.0 is ready','    Added a skill.','',
                          '  New since 2.8.0','    2.10.0  A better screen','    2.9.0   Which VM is where',
                          '  All changes: https://github.com/puneet-chandna/Lattora/releases/tag/v2.10.0','  Go back with: lattora rollback','',''],rows)
        self.assertIn('\x1b[38;2;',written); self.assertEqual(written.count('\x1b[?2026h'),written.count('\x1b[?2026l'))

    def test_other_terminals_get_the_same_text(self):
        expected = self.words(self.terminal('update','--check')[2])
        for env in ({'NO_COLOR':'1'},{'COLORTERM':''},{'COLORTERM':'','TERM':'xterm'}):
            with self.subTest(env=env):
                _, written, rows = self.terminal('update','--check',env=env)
                self.assertEqual(expected,self.words(rows)); self.assertNotIn('38;2;',written)
                self.assertEqual('NO_COLOR' in env,not re.search(r'\x1b\[[\d;]*3\d[\d;]*m',written))
        for env in ({'LC_ALL':'C'},{'TERM':'linux'}): self.assertTrue(''.join(self.terminal('update',env=env)[2]).isascii()); self.back()

    def test_an_update_removes_old_versions_and_a_failed_one_does_not(self):
        for version in ('2.7.0','2.8.0'): install.install_staged(self.bundle(version),env=self.env,health=lambda root: None,modify_path=False)
        install.install_staged(self.bundle('2.9.0'),env=self.env,health=lambda root: None,modify_path=False)
        def fail(root): raise ValueError('It does not start.')
        self.assertEqual(1,self.terminal('update',health=fail)[0]); self.assertTrue((self.base/'versions/2.7.0').exists())
        self.terminal('update','--check'); self.assertTrue((self.base/'versions/2.7.0').exists())
        rows = self.terminal('update')[2]; place = rows.index('    Added a skill.')
        self.assertEqual('    Removed the old versions 2.7.0 and 2.8.0. 0 MB are free again.',re.sub(r'\d+ MB','0 MB',rows[place+1]))
        self.assertEqual(['2.10.0','2.9.0'],sorted(os.listdir(self.base/'versions')))

    def back(self): install.rollback(env=self.env,health=lambda root: None)

    def test_narrow_and_low_terminals(self):
        self.notes[0] = ('2.10.0','**New: '+'very '*30+'long**\n')
        for columns, lines in ((40,24),(20,24),(80,6),(80,3),(300,50)):
            with self.subTest(columns=columns,lines=lines):
                code, written, rows = self.terminal('update',columns=columns,lines=lines)
                self.assertEqual(0,code); self.back()
                self.assertEqual(1,sum('Go back' in row for row in rows)); self.assertLessEqual(max(map(len,rows)),columns)
                self.assertLessEqual(sum('Download' in row or 'Unpack' in row for row in rows),2 if lines >= 24 else 0)
                if columns == 40: self.assertIn('    2.10.0  Very very very very very v…',rows)
        for columns, lines in ((19,24),(80,2),(1,1)):      # No room for a frame.
            output = self.terminal('update','--check',columns=columns,lines=lines,live=False)[1]
            self.assertEqual('Installed: 2.8.0; available: 2.10.0\r\n',output)
        for columns in range(34,120):
            drawn = self.drawn(); drawn.found('2.8.0','2.10.0'); drawn.begin('download'); drawn.part('Downloading')(3e8,9e8)
            for moment in range(30): self.assertLessEqual(len(''.join(text for text,*_ in drawn.lines(drawn.began+moment/10,columns)[4])),columns)

    def test_check_says_what_is_new_and_changes_nothing(self):
        code, _, rows = self.terminal('update','--check')
        self.assertEqual((0,'2.8.0'),(code,self.active()))
        self.assertEqual('  Lattora 2.10.0 is available. You have 2.8.0.',self.words(rows)[1]); self.assertIn('  Update with: lattora update',rows)
        for arguments in (['update'],['update','--check']):
            self.assertEqual(['','  ✓ Lattora 2.8.0 is up to date.','',''],[row for row in self.words(self.terminal(*arguments,version='2.8.0')[2]) if 'skill' not in row])
            self.assertIn('  ✓ Lattora 2.8.0 is newer than the release 2.7.0.',self.terminal(*arguments,version='2.7.0')[2])

    def test_rollback_and_a_first_installation_look_the_same(self):
        code, _, rows = self.terminal('rollback')
        self.assertEqual((1,['','  Lattora  2.8.0','','  ✗ No previously active version is available.','','  Lattora 2.8.0 is still the active version and was not changed.','','']),(code,rows))
        self.terminal('update')
        with patch.object(install.rollback,'__kwdefaults__',{**install.rollback.__kwdefaults__,'health':lambda root: None}):
            code, _, rows = self.terminal('rollback')
        self.assertEqual((0,'2.8.0'),(code,self.active()))
        self.assertEqual(['  Lattora  2.10.0 → 2.8.0','','  ✓ Checked every file','  ✓ Tested','  ✓ Switched to the new version','',
                          '  ✓ Lattora 2.8.0 is active again'],rows[1:8])

    def test_each_failure_leaves_the_old_version_and_says_so(self):
        def refuse(error): return lambda *_, **__: (_ for _ in ()).throw(error)
        def cut(url, target, record, progress): real_download((self.folder/'short').as_uri(),target,record,progress)
        (self.folder/'short').write_bytes(b'x'*10)
        cases = [('find','discover_release',lattora_context.NetworkError('Cannot fetch'),'Cannot fetch'),
                 ('download','download',None,'The download stopped after 0 of 0 MB.'),
                 ('unpack','extract_bundle',OSError(28,'No space left on device'),'The disk is full.'),
                 ('check','verify_distribution',ValueError('Distribution integrity failed: files/1'),'Distribution integrity failed: files/1'),
                 ('install','health_check',ValueError('Installation \x1b[31mhealth\x07 check failed'),'Installation health  check failed'),
                 ('switch','_activate',OSError(13,'Permission denied'),'[Errno 13] Permission denied')]
        for step, function, error, text in cases:
            with self.subTest(step=step):
                patches = self.patched(download=cut if step == 'download' else None)
                with patch.object(self,'patched',return_value=(*patches,*([patch.object(install,function,refuse(error))] if error else []))):
                    code, _, rows = self.terminal('update')
                self.assertEqual((1,'2.8.0'),(code,self.active())); self.assertClean()
                self.assertIn('  ✗ '+screen.STEPS[step][0],rows); self.assertIn('    '+' '.join(text.split()),rows)
                self.assertIn('  Lattora 2.8.0 is still the active version and was not changed.',rows); self.assertIn('  Try again with: lattora update',rows)
                self.assertFalse([row for row in rows if '·' in row or 'ready' in row])

    def test_ctrl_c_stops_cleanly_and_never_says_what_is_not_true(self):
        def interrupt(*_, **__): os.kill(os.getpid(),signal.SIGINT); time.sleep(10)
        code, _, rows = self.terminal('update',health=interrupt)
        self.assertEqual((130,'2.8.0'),(code,self.active())); self.assertClean()
        self.assertIn('    Stopped.',rows); self.assertIn('  Lattora 2.8.0 is still the active version and was not changed.',rows)
        # After the switch the new version is there, and the screen says so.
        code, _, rows = self.terminal('update',follow=interrupt)
        self.assertEqual((130,'2.10.0'),(code,self.active())); self.assertIn('  Lattora 2.10.0 is active now. Only the skill for AI agents may still be old.',rows)
        self.assertNotIn('✗',''.join(rows)); self.assertEqual(not self.picture,'  ✓ Switched to the new version' in rows)

    def test_ctrl_c_at_the_end_only_ends_the_animation(self):
        draw = screen.Terminal.draw; keys = []
        def interrupted(steps, now):
            draw(steps,now)
            # Only once: a second one could come when this test is over.
            if steps.lit and not keys: keys.append(threading.Timer(.02,os.kill,(os.getpid(),signal.SIGINT))); keys[0].start()
        with patch.object(screen.Terminal,'draw',interrupted): code, _, rows = self.terminal('update',animation=True)
        self.assertTrue(keys); keys[0].join()
        self.assertEqual((0,'2.10.0'),(code,self.active())); self.assertIn('  Go back with: lattora rollback',rows)

    def test_ctrl_c_at_the_end_loses_no_line_wherever_it_comes(self):
        """In the middle of drawing, and between the last lines."""
        kind = motion.Motion if self.picture else screen.Terminal
        for name in ('draw','print'):
            method = getattr(kind,name); keys = []
            def interrupted(steps, *given, **more):
                if threading.current_thread() is threading.main_thread() and not steps.now and not keys: keys.append(1); signal.raise_signal(signal.SIGINT)
                method(steps,*given,**more)
            with self.subTest(at=name), patch.object(kind,name,interrupted): code, _, rows = self.terminal('update',animation=True)
            self.assertTrue(keys); self.assertEqual((0,'2.10.0'),(code,self.active()))
            self.assertIn('  Go back with: lattora rollback',rows); self.assertIs(signal.getsignal(signal.SIGINT),signal.default_int_handler)
            install.rollback(env=self.env,health=lambda root: None)

    def ending(self, during, whole=True):
        """The end of an update that calls `during(presses, terminal)` once in its first pause. (what it said, the handler of Ctrl+C is back)"""
        kind = motion.Motion if self.picture else screen.Terminal; pause = kind.pause; called = []
        def pressed(steps, wait):
            if steps.now or called: return pause(steps,wait)
            called.append(1)
            # Both come while it waits, as from a hand.
            with patch.object(screen.time,'sleep',lambda _: during(lambda: signal.raise_signal(signal.SIGINT),steps.stream)): pause(steps,wait)
        with patch.object(kind,'pause',pressed): code, _, rows = self.terminal('update',animation=True,whole=whole)
        self.assertTrue(called); self.assertEqual((0,'2.10.0'),(code,self.active())); self.assertIs(signal.getsignal(signal.SIGINT),signal.default_int_handler)
        install.rollback(env=self.env,health=lambda root: None); return '  Go back with: lattora rollback' in rows

    def test_ctrl_c_in_a_pause_of_the_end(self):
        """The first one leaves only the movement out, the second one the lines too."""
        self.assertTrue(self.ending(lambda press, _: press())); self.assertFalse(self.ending(lambda press, _: (press(),press())))

    def stopped_at_the_end(self, *then):
        """Stops the terminal in a pause of the end, presses Ctrl+C, and does `then` (seconds, what) as long as the end has not come. (it said the last lines, what it did)"""
        self.stopped_now = False; kept = []; did = []; timers = []; leave = screen.Terminal.__exit__; main = threading.get_ident()
        what = {'on':lambda: termios.tcflow(kept[0],termios.TCOON),'press':lambda: signal.pthread_kill(main,signal.SIGINT)}
        def still(press, terminal):
            kept.append(os.dup(terminal.fileno())); termios.tcflow(kept[0],termios.TCOOFF); self.stopped_now = True
            for seconds, name in (*then,(8,'on')): timers.append(threading.Timer(seconds,lambda name=name: did.append(name) or what[name]())); timers[-1].start()
            press()
        def left(steps, *error):
            try: return leave(steps,*error)
            finally:
                for timer in timers: timer.cancel(); timer.join()
                self.stopped_now = False; what['on']()
        with patch.object(screen.Terminal,'__exit__',left): said = self.ending(still,whole=False)       # It can end inside a picture.
        os.close(kept[0]); return said, did

    def test_one_ctrl_c_keeps_the_lines_on_a_terminal_that_is_only_busy(self):
        said, did = self.stopped_at_the_end((.2,'on')); self.assertTrue(said); self.assertLessEqual(len(did),1)

    def test_ctrl_c_at_the_end_on_a_terminal_that_stands_still(self):
        """One is enough where the system says that nothing can be written. macOS still takes some lines and then waits: there the second one ends it."""
        said, did = self.stopped_at_the_end((2,'press'))
        if sys.platform == 'darwin': self.assertNotIn('on',did); return
        self.assertEqual((False,[]),(said,did))
        write = os.write
        for more in (0,60,300,1000):
            left = [more]
            def some(number, data):
                # A terminal that is stopped, and takes this many more.
                if not self.stopped_now or not left[0]: return write(number,data)
                part = data[:left[0]]; left[0] -= len(part); termios.tcflow(number,termios.TCOON)
                try: return write(number,part)
                finally: termios.tcflow(number,termios.TCOOFF)
            with self.subTest(more=more), patch.object(screen.os,'write',some), patch.object(screen.select,'select',lambda _, files, *__: ([],files,[])):
                self.assertNotIn('on',self.stopped_at_the_end((.5,'press'))[1])

    def test_nothing_moves_after_ctrl_c_at_the_end(self):
        """Not even the light over the version in the last lines."""
        kind = motion.Motion if self.picture else screen.Terminal; pause = kind.pause; light = kind.light; pressed = []; after = []
        def paused(steps, wait):
            if steps.stop.is_set() and not pressed: pressed.append(1); signal.raise_signal(signal.SIGINT)
            pause(steps,wait)
        def lit(steps, *given): after.extend(pressed); return light(steps,*given)
        for arguments in (['update','--check'],['update']):
            pressed.clear(); after.clear()
            with self.subTest(arguments), patch.object(kind,'pause',paused), patch.object(kind,'light',lit):
                self.assertEqual(0,self.terminal(*arguments,animation=True)[0]); self.assertTrue(pressed); self.assertLessEqual(len(after),1)        # The list once more, standing still.
        install.rollback(env=self.env,health=lambda root: None)

    def test_ctrl_c_always_gets_its_usual_meaning_back(self):
        """Also when it comes on a terminal that stands still, directly after its meaning has changed."""
        steps = screen.Terminal('update',lambda: '2.10.0','again','2.10.0',io.StringIO(),self.env); steps.thread = threading.Thread(); usual = signal.signal; changes = []
        def set_signal(number, handler):
            before = usual(number,handler)
            if number == signal.SIGINT: changes.append(handler); len(changes) == 1 and os.kill(os.getpid(),signal.SIGINT)
            return before
        steps.usual = signal.getsignal(signal.SIGTSTP); steps.stream = open(os.devnull,'w'); self.addCleanup(steps.stream.close)
        with patch.object(screen.signal,'signal',set_signal), patch.object(screen.select,'select',lambda *_: ([],[],[])): self.assertTrue(steps.__exit__(None,None,None))
        self.assertEqual(2,len(changes)); self.assertIs(signal.getsignal(signal.SIGINT),signal.default_int_handler)

    def test_without_a_terminal_the_lines_stay_plain(self):
        for arguments, lines in ((['update','--check'],['Installed: 2.8.0; available: 2.10.0']),
                                 (['update'],['Installed: 2.8.0; available: 2.10.0','Downloading 0 MB ...','Checking and installing it ...',
                                  'Installed Lattora 2.10.0. New commands use this version; running sessions keep theirs.','Added a skill.']),
                                 (['update'],['Installed: 2.10.0; available: 2.10.0','Added a skill.'])):
            output = io.StringIO()
            self.assertEqual(0,self.run_in(output,arguments)); self.assertEqual(lines,output.getvalue().splitlines())
        self.assertIsInstance(screen.show('update',lambda: None,retry=''),screen.Plain)
        with patch('sys.stdout') as stream, patch.dict(os.environ,{'TERM':'dumb'}):
            stream.isatty.return_value = True
            self.assertIsInstance(screen.show('update',lambda: None,retry=''),screen.Plain)

    def test_downloaded_text_is_only_text(self):
        text = '**New: \x1b]0;title\x07evil \x1b[2J\x9b31m [link](https://example.com) `code` \u202eback\r\n**New: second**\n- point\n'
        found = screen.titles(text)
        self.assertEqual(2,len(found)); self.assertEqual('Second',found[1]); self.assertTrue(found[0].startswith('Evil')); self.assertIn('link code',found[0])
        self.assertTrue(all(char.isprintable() for title in found for char in title)); self.assertNotIn('example.com',found[0])
        self.assertEqual(['Fixed: one thing works'],screen.titles('**Fixed**\n\n- one thing works. More text.\n'))
        self.assertEqual(['One thing'],screen.titles('- `one` thing. More.\n- two')); self.assertEqual([],screen.titles('')); self.assertEqual([],screen.titles('**New: **'))
        self.assertEqual(['One thing'],screen.titles('- ![The hall](media/hall.gif)\n- one thing. More.')); self.assertEqual([],screen.titles('![A](b.gif)\n- ![C](d.gif)\n'))
        self.assertEqual(['One thing'],screen.titles('- ![C](d.gif) one thing.'))
        self.notes = [(f'2.10.{number}',f'**New: number {number}**') for number in range(20,-1,-1)]
        _, _, rows = self.terminal('update','--check',version='2.10.20')
        self.assertEqual(8,sum('Number' in row for row in rows)); self.assertIn('    and 13 more',rows)

    def test_a_connection_error_says_what_to_do(self):
        def told(cause):
            try: raise lattora_context.NetworkError('Cannot fetch release metadata') from cause
            except ValueError as error: return screen.reason(error)
        self.assertEqual(('The connection to GitHub failed: name or service not known.','Check your internet connection.'),
                         told(urllib.error.URLError(OSError(-2,'Name or service not known'))))
        self.assertEqual('The connection to GitHub failed: timed out.',told(TimeoutError('timed out'))[0])
        for code, text in ((404,'does not exist'),(403,'only some requests'),(502,'error 502')):
            error = urllib.error.HTTPError('https://example.com',code,'x',{},io.BytesIO()); self.assertIn(text,told(error)[0]); error.close()

    def test_a_slow_terminal_gets_fewer_frames(self):
        drawn = self.drawn(); frames = []
        def slow(now): frames.append(now); time.sleep(.1)
        with patch.object(drawn,'draw',slow): drawn.thread.start(); time.sleep(.7); drawn.stop.set(); drawn.thread.join()
        self.assertLessEqual(len(frames),4)

    def test_the_end_tells_what_is_true_at_that_moment(self):
        code, _, rows = self.terminal('update',follow=lambda say: self.back())
        self.assertEqual((0,'2.8.0'),(code,self.active())); self.assertIn('  Lattora 2.8.0 is active now, because another command changed it.',rows)
        self.assertNotIn('ready',''.join(rows))

    def test_a_first_installation(self):
        for flags, start in (([],'  First open a new terminal, or run: '),(['--no-modify-path'],'  First run: ')):
            with self.subTest(flags=flags), tempfile.TemporaryDirectory(dir=self.folder) as home, \
                 patch.object(lattora.context,'get_context',return_value=lattora_context.ExecutionContext(self.bundle('2.10.0'),True)):
                code, _, rows = self.terminal('_install',*flags,env={'HOME':home},columns=200)
                self.assertEqual(0,code)
                self.assertEqual(['','  Lattora  2.10.0','','  ✓ Checked every file','  ✓ Installed and tested','  ✓ Switched to the new version','',
                                  '  ✓ Lattora 2.10.0 is installed','    Added a skill.','',f'{start}export PATH="{home}/.local/bin:$PATH"','  Start with: lattora','',''],rows)
                self.assertEqual(not flags,(Path(home)/('.bash_profile' if sys.platform == 'darwin' else '.bashrc')).exists())
                self.assertEqual(0,subprocess.run([Path(home)/'.local/bin/lattora']).returncode)
                output = io.StringIO(); configure = install.configure_path; asked = []
                with patch.object(install,'configure_path',lambda env: asked.append(env) or configure(env)): self.assertEqual(0,self.run_in(output,['_install',*flags],{'HOME':home}))
                self.assertEqual(('Activate now' if flags else 'Open a new terminal, or activate now')+f': export PATH="{home}/.local/bin:$PATH"',output.getvalue().splitlines()[1])
                self.assertEqual(0 if flags else 1,len(asked))

    def test_advice_fits_the_error(self):
        with tempfile.TemporaryDirectory(dir=self.folder) as home:
            _, _, rows = self.terminal('update',env={'HOME':home})
            self.assertIn('    No managed installation; use the installer first.',rows)
            self.assertFalse([row for row in rows if 'Try again' in row or 'not installed' in row])
        code, written, rows = self.terminal('update','2.9\t\x1b[31m0')
        self.assertEqual((1,'  ✗ Invalid stable version: 2.9 0'),(code,(self.words(rows) if self.picture else rows[2:])[1])); self.assertNotIn('Try again',''.join(rows)); self.assertNotIn('\t',written)
        # A file that cannot be written is not a problem of the network.
        with self.assertRaises(ValueError) as caught: real_download((self.folder/'bundle-2.8.0/files/1').as_uri(),self.folder/'none/x',{'size':1,'sha256':''})
        self.assertNotIsInstance(caught.exception,lattora_context.NetworkError); self.assertNotIn('GitHub',screen.reason(caught.exception)[0])
        with patch.object(install.urllib.request,'urlopen',return_value=io.BytesIO(b'no json')), self.assertRaises(ValueError) as caught: install.fetch_json('https://example.invalid')
        self.assertNotIsInstance(caught.exception,lattora_context.NetworkError)

    def test_a_step_that_ends_while_a_low_window_is_drawn(self):
        class Ends(screen.Terminal):        # The other thread is always faster.
            now = property(lambda self: self.__dict__.pop('last_step',None),lambda self, step: self.__dict__.update(last_step=step))
        drawn = Ends('update',lambda: '2.8.0','again',None,io.StringIO(),self.env); written = []
        with patch.object(screen,'size',return_value=(80,3)), patch.object(drawn,'write',written.append):
            drawn.now = drawn.steps[0]; drawn.draw(time.monotonic()); drawn.draw(time.monotonic())
        self.assertIn('Look for',written[0])

    def test_a_thread_that_stood_still_draws_on(self):
        drawn = self.drawn(); drawn.begin('find'); early = time.monotonic(); drawn.begin('download')
        for step in drawn.steps[:2]: self.assertTrue(drawn.step_line(step,early-9,80))

    def test_the_bar_can_be_read_on_white_and_on_black(self):
        def light(colour): return sum(share*((value/255+.055)/1.055)**2.4 for share, value in zip((.2126,.7152,.0722),colour))+.05
        for colour in (screen.DEEP[0],screen.MINT[0]): self.assertGreater(1.05/light(colour),3); self.assertGreater(light(colour)/.05,3)

    # Signals in a process of its own.
    def child(self, point, stdout=None, ignored=()):
        """An update that waits at `point`. (process, what the terminal got so far, the terminal)"""
        master, slave = pty.openpty(); fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',24,80,0,0)); got = []
        for name in ('waits','go'): (self.folder/name).unlink(missing_ok=True)
        # The shell that runs the tests can have switched off some signals.
        def signals():
            for number in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP,signal.SIGTSTP): signal.signal(number,signal.SIG_IGN if number in ignored else signal.SIG_DFL)
        process = subprocess.Popen([sys.executable,'-B',__file__,'child',str(self.folder),point,'picture'*self.picture],stdout=stdout or slave,stderr=subprocess.PIPE,env=self.env,process_group=0,preexec_fn=signals)
        def read():
            try:
                while data := os.read(master,65536): got.append(data)
            except OSError: pass
        reader = threading.Thread(target=read,daemon=True); reader.start()
        def close(): termios.tcflow(slave,termios.TCOON); process.kill(); process.wait(20); process.stderr.close(); os.close(slave); reader.join(5); os.close(master)
        self.addCleanup(close)
        if not stdout: self.until(lambda: (self.folder/'waits').exists())
        return process, got, slave

    def until(self, ready):
        deadline = time.monotonic()+20
        while not ready(): self.assertLess(time.monotonic(),deadline); time.sleep(.01)

    def stopped(self, process):
        """Waits until it is stopped, but not forever."""
        status = []; self.until(lambda: status.append(os.waitpid(process.pid,os.WUNTRACED|os.WNOHANG)) or status[-1][0]); self.assertTrue(os.WIFSTOPPED(status[-1][1]))

    def assertEnd(self, process, code, said=''):
        self.assertEqual((code,said),(process.wait(20),process.stderr.read().decode()))

    def test_a_killed_update_leaves_the_cursor_and_the_next_one_cleans_up(self):
        for number in (signal.SIGTERM,signal.SIGHUP):
            # On macOS a picture goes to the terminal in pieces, so the signal comes after a whole one.
            process, got, _ = self.child('health_check'); time.sleep(.2); had = len(got); self.until(lambda: len(got) > had and got[-1].endswith(b'\x1b[?2026l')); process.send_signal(number); self.assertEnd(process,-number)
            self.until(lambda: b''.join(got).endswith(b'\x1b[?2026l')); self.assertCursor(b''.join(got).decode()); self.assertEqual('2.8.0',self.active())
        self.assertTrue([*self.base.glob('.download-*')]); self.terminal('update'); self.assertClean()

    def test_after_ctrl_z_and_fg_the_list_is_drawn_below_the_shell(self):
        for point in ('health_check','long'):       # The other thread is busy, or waits.
            process, got, slave = self.child(point)
            for turn in range(4):
                process.send_signal(signal.SIGTSTP); self.stopped(process)
                os.write(slave,b'shell %d\r\n' % turn); time.sleep(.45); process.send_signal(signal.SIGCONT)
                self.until(lambda: b'Lattora' in b''.join(got).partition(b'shell %d' % turn)[2])        # The whole list again.
            (self.folder/'go').touch(); self.assertEnd(process,0); self.until(lambda: b'Go back' in b''.join(got)); self.back()
            written = b''.join(got).decode(); self.assertCursor(re.sub(r'shell \d\r\r?\n','',written)); rows = shown(written,80,24)
            for turn in range(4):
                place = rows.index(f'shell {turn}'); after = rows[place:rows.index(f'shell {turn+1}') if turn < 3 else None]
                if self.picture: self.assertIn('  Lattora 2.8.0 → 2.10.0 ' if turn < 3 else '  ✓ Lattora 2.10.0 is ready','\n'.join(after)); self.assertGreater(len(after),15)
                else: self.assertEqual([f'shell {turn}','','  Lattora  2.8.0 → 2.10.0'],after[:3])

    def test_after_fg_in_another_window_the_lines_of_the_shell_stay(self):
        process, got, slave = self.child('health_check'); process.send_signal(signal.SIGTSTP); self.stopped(process)
        os.write(slave,b'shell\r\n'); fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',24,70,0,0)); process.send_signal(signal.SIGCONT)
        after = lambda: b''.join(got).partition(b'shell')[2]; self.until(lambda: b'Lattora' in after()); self.assertNotRegex(after().decode().partition('Lattora')[0],r'\x1b\[\d+A')
        (self.folder/'go').touch(); self.assertEnd(process,0); self.back()

    def test_ctrl_z_many_times_and_at_the_end(self):
        process, got, slave = self.child('health_check')
        for turn in range(30):
            process.send_signal(signal.SIGTSTP); self.stopped(process); process.send_signal(signal.SIGCONT)
            if turn % 2: time.sleep(.03)
        (self.folder/'go').touch(); self.until(lambda: b'2.10.0' in b''.join(got)); process.send_signal(signal.SIGTSTP); time.sleep(.3); process.send_signal(signal.SIGCONT); self.assertEnd(process,0); self.back()

    def test_ctrl_z_that_is_switched_off_stays_off(self):
        process, _, _ = self.child('health_check',ignored=[signal.SIGTSTP])
        process.send_signal(signal.SIGTSTP); time.sleep(.3); self.assertEqual(0,os.waitpid(process.pid,os.WUNTRACED|os.WNOHANG)[0]); (self.folder/'go').touch(); self.assertEnd(process,0); self.back()

    def test_ctrl_z_waits_for_the_end_of_a_picture(self):
        process, got, slave = self.child('health_check'); termios.tcflow(slave,termios.TCOOFF); time.sleep(1); process.send_signal(signal.SIGTSTP); time.sleep(.3)
        self.assertEqual(0,os.waitpid(process.pid,os.WUNTRACED|os.WNOHANG)[0]); termios.tcflow(slave,termios.TCOON)
        self.stopped(process); self.until(lambda: b''.join(got).endswith(b'\x1b[?2026l'))
        process.send_signal(signal.SIGCONT); (self.folder/'go').touch(); self.assertEnd(process,0); self.back()

    def test_one_ctrl_c_ends_a_program_whose_terminal_stands_still(self):
        # While it works.
        process, _, slave = self.child('health_check'); termios.tcflow(slave,termios.TCOOFF); time.sleep(.3)
        began = time.monotonic(); process.send_signal(signal.SIGINT); self.assertEnd(process,130)
        self.assertLess(time.monotonic()-began,3); self.assertClean(); self.assertEqual('2.8.0',self.active())
        # After an error and after the end of the work. Only then it waits.
        for point, code, active in (('failure',1,'2.8.0'),('follow_version',0,'2.10.0')):
            process, got, slave = self.child(point)
            # The switch is over before the rest is.
            if not code: self.until(lambda: 'Switched' in re.sub(r'\x1b\[[^m]*m','',b''.join(got).decode(errors='ignore')))
            termios.tcflow(slave,termios.TCOOFF); (self.folder/'go').touch(); time.sleep(1.2)
            # macOS takes the last lines even now, so there the program may be over already.
            if sys.platform != 'darwin': self.assertIsNone(process.poll())
            process.send_signal(signal.SIGINT); self.assertEnd(process,code); self.assertEqual(active,self.active())

    def test_ctrl_c_that_is_switched_off_stays_so(self):
        process, _, _ = self.child('health_check',ignored=(signal.SIGINT,)); process.send_signal(signal.SIGINT); time.sleep(.2)
        self.assertIsNone(process.poll()); (self.folder/'go').touch(); time.sleep(.1); process.send_signal(signal.SIGINT)
        self.assertEnd(process,0); self.assertEqual('2.10.0',self.active())

    def test_an_error_is_told_when_the_terminal_is_gone(self):
        def gone(steps, *_): raise OSError(5,'Input/output error')
        def refuse(root): raise ValueError('no health')
        for health, code, said in ((refuse,1,'Lattora: no health\n'),(None,0,'')):
            with patch.object(screen.Terminal,'write',gone), patch('sys.stderr',io.StringIO()) as errors:
                master, slave = pty.openpty()
                with open(slave,'w') as stream: self.assertEqual(code,self.run_in(stream,['update'],health=health))
                os.close(master); self.assertEqual(said,errors.getvalue())

    def test_an_update_goes_on_when_nobody_reads(self):
        read, closed = os.pipe(); os.close(read)
        for output in (closed,*([os.open('/dev/full',os.O_WRONLY)] if Path('/dev/full').exists() else [])):
            process = self.child('follow_version',output)[0]; os.close(output); (self.folder/'go').touch(); self.assertEnd(process,0); self.assertEqual('2.10.0',self.active())
            self.assertTrue((self.folder/'waits').exists(),'The skill is updated too'); self.back()
        with patch('sys.stdout',None): self.assertIsInstance(screen.show('update',lambda: None,retry=''),screen.Plain)


class PictureTests(ScreenTests):
    """The same promises with the picture of an update."""
    picture = True
    test_an_update_shows_every_step_and_what_is_new = test_narrow_and_low_terminals = test_rollback_and_a_first_installation_look_the_same = None
    test_ctrl_c_at_the_end_only_ends_the_animation = test_a_first_installation = test_a_slow_terminal_gets_fewer_frames = None
    test_a_step_that_ends_while_a_low_window_is_drawn = test_a_thread_that_stood_still_draws_on = test_the_bar_can_be_read_on_white_and_on_black = None
    test_downloaded_text_is_only_text = test_a_connection_error_says_what_to_do = test_without_a_terminal_the_lines_stay_plain = None


real_download = install.download


def child(folder, point, picture):
    """The other process: a real `lattora update` that stops at one place until the test goes on."""
    if not picture: motion.room = lambda window: False
    case = ScreenTests(); case.folder = Path(folder); case.home = case.folder/'home'; case.notes = []
    def wait(*_, **__):
        (case.folder/'waits').touch()
        if point == 'long': time.sleep(3); return      # As while the new version is tested.
        while not (case.folder/'go').exists(): hashlib.sha256(bytes(3_000_000))     # Busy, as in a real update.
    def fail(*_): wait(); raise ValueError('no health')
    for item in case.patched(health={'health_check':wait,'long':wait,'failure':fail}.get(point),follow=wait if point == 'follow_version' else None): item.start()
    return lattora.main(['update'])


if __name__ == '__main__': sys.exit(child(*sys.argv[2:])) if sys.argv[1:2] == ['child'] else unittest.main()
