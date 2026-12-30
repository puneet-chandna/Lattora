"""The screen of an update in a real pseudo terminal, with small packages and without a network."""
import fcntl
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
import lattora_context
import lattora_install as install
import lattora_screen as screen


def shown(written, width, height):
    """All rows of a terminal after this output, also those that left the window at the top. It knows only what the screen uses."""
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
        elif end in 'KJ':
            del rows[row][column:]
            if end == 'J': rows[row+1:] = [[] for _ in rows[row+1:]]
        elif code == '?7': wrap = end == 'h'
        else: assert end in 'mhl', end
    return [''.join(line).rstrip() for line in above+rows[:row+1]]


class ScreenTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.addCleanup(signal.signal,signal.SIGINT,signal.signal(signal.SIGINT,signal.default_int_handler))    # A shell turns Ctrl+C off for its background jobs.
        self.folder = Path(folder.name).resolve(); self.home = self.folder/'home'; self.home.mkdir()
        self.env = {'HOME':str(self.home),'PATH':os.environ['PATH'],'TERM':'xterm-256color','COLORTERM':'truecolor','LANG':'en_US.UTF-8','SHELL':'/bin/bash'}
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
        with patch.dict(os.environ,{**self.env,**dict(env)},clear=True), patch('sys.stdout',stream):
            patches = self.patched(**options)
            try:
                for item in patches: item.start()
                return lattora.main(arguments)
            finally:
                for item in reversed(patches): item.stop()

    def terminal(self, *arguments, columns=80, lines=24, env=(), animation=False, live=True, **options):
        """(exit code, everything written, the rows at the end) of a command in a terminal."""
        master, slave = pty.openpty(); kept = os.dup(slave); fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',lines,columns,0,0)); got = []
        def read():
            while not got or not got[-1].endswith(b'\0'): got.append(os.read(master,65536))
        reader = threading.Thread(target=read); reader.start(); finish = screen.Terminal.finish
        def quick(steps): steps.hurry = not animation; finish(steps)
        try:
            with patch.object(screen.Terminal,'finish',quick), open(slave,'w',encoding='utf-8',newline='') as stream: code = self.run_in(stream,list(arguments),env,**options)
        finally: os.write(kept,b'\0'); reader.join(10); os.close(kept); os.close(master)     # macOS may drop what is unread at the last close.
        written = b''.join(got).decode().removesuffix('\0')
        self.assertEqual(live,written.endswith('\x1b[?25h'),'The cursor is given back')
        # A busy computer can need some seconds.
        return code, written, [re.sub(r'(, in)? +\d+ s$','',row) for row in shown(written,columns,lines)]

    def drawn(self): return screen.Terminal('update',lambda: '2.8.0','again',None,io.StringIO(),self.env)

    def active(self): return (self.base/'current').resolve().name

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
        expected = self.terminal('update','--check')[2]
        for env in ({'NO_COLOR':'1'},{'COLORTERM':''},{'COLORTERM':'','TERM':'xterm'}):
            with self.subTest(env=env):
                _, written, rows = self.terminal('update','--check',env=env)
                self.assertEqual(expected,rows); self.assertNotIn('38;2;',written)
                self.assertEqual('NO_COLOR' in env,not re.search(r'\x1b\[[\d;]*3\d',written))
        for env in ({'LC_ALL':'C'},{'TERM':'linux'}): self.assertTrue(''.join(self.terminal('update',env=env)[2]).isascii()); self.back()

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
        self.assertEqual('  Lattora 2.10.0 is available. You have 2.8.0.',rows[1]); self.assertIn('  Update with: lattora update',rows)
        for arguments in (['update'],['update','--check']):
            self.assertEqual(['','  ✓ Lattora 2.8.0 is up to date.','',''],[row for row in self.terminal(*arguments,version='2.8.0')[2] if 'skill' not in row])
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
        self.assertNotIn('✗',''.join(rows)); self.assertIn('  ✓ Switched to the new version',rows)

    def test_ctrl_c_at_the_end_only_ends_the_animation(self):
        draw = screen.Terminal.draw
        def interrupted(steps, now):
            if steps.lit: os.kill(os.getpid(),signal.SIGINT)
            draw(steps,now)
        with patch.object(screen.Terminal,'draw',interrupted): code, _, rows = self.terminal('update',animation=True)
        self.assertEqual((0,'2.10.0'),(code,self.active())); self.assertIn('  Go back with: lattora rollback',rows)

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

    def test_advice_fits_the_error(self):
        with tempfile.TemporaryDirectory(dir=self.folder) as home:
            _, _, rows = self.terminal('update',env={'HOME':home})
            self.assertIn('    No managed installation; use the installer first.',rows)
            self.assertFalse([row for row in rows if 'Try again' in row or 'not installed' in row])
        code, written, rows = self.terminal('update','2.9\t\x1b[31m0')
        self.assertEqual((1,'  ✗ Invalid stable version: 2.9 0'),(code,rows[3])); self.assertNotIn('Try again',''.join(rows)); self.assertNotIn('\t',written)
        # A file that cannot be written is not a problem of the network.
        with self.assertRaises(ValueError) as caught: real_download((self.folder/'bundle-2.8.0/files/1').as_uri(),self.folder/'none/x',{'size':1,'sha256':''})
        self.assertNotIsInstance(caught.exception,lattora_context.NetworkError); self.assertNotIn('GitHub',screen.reason(caught.exception)[0])
        with patch.object(install.urllib.request,'urlopen',return_value=io.BytesIO(b'no json')), self.assertRaises(ValueError) as caught: install.fetch_json('https://example.invalid')
        self.assertNotIsInstance(caught.exception,lattora_context.NetworkError)

    def test_a_thread_that_stood_still_draws_on(self):
        drawn = self.drawn(); drawn.begin('find'); early = time.monotonic(); drawn.begin('download')
        for step in drawn.steps[:2]: self.assertTrue(drawn.step_line(step,early-9,80))

    def test_the_bar_can_be_read_on_white_and_on_black(self):
        def light(colour): return sum(share*((value/255+.055)/1.055)**2.4 for share, value in zip((.2126,.7152,.0722),colour))+.05
        for colour in (screen.DEEP[0],screen.MINT[0]): self.assertGreater(1.05/light(colour),3); self.assertGreater(light(colour)/.05,3)

    # Signals in a process of its own.
    def child(self, point, stdout=None):
        """An update that waits at `point`. (process, what the terminal got so far, the terminal)"""
        master, slave = pty.openpty(); fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',24,80,0,0)); got = []
        process = subprocess.Popen([sys.executable,'-B',__file__,'child',str(self.folder),point],stdout=stdout or slave,stderr=subprocess.PIPE,env=self.env,process_group=0)
        def read():
            try:
                while data := os.read(master,65536): got.append(data)
            except OSError: pass
        threading.Thread(target=read,daemon=True).start()
        self.addCleanup(process.stderr.close); self.addCleanup(process.wait); self.addCleanup(process.kill); self.addCleanup(os.close,slave)
        if not stdout: self.until(lambda: (self.folder/'waits').exists())
        return process, got, slave

    def until(self, ready):
        deadline = time.monotonic()+20
        while not ready(): self.assertLess(time.monotonic(),deadline); time.sleep(.01)

    def assertCursor(self, got): self.until(lambda: b''.join(got).endswith(b'\x1b[?25h'))

    def test_a_signal_gives_the_cursor_back_and_removes_the_download(self):
        for number, code in ((signal.SIGTERM,143),(signal.SIGHUP,129),(signal.SIGINT,130)):
            with self.subTest(number=number):
                process, got, _ = self.child('health_check'); process.send_signal(number)
                self.assertEqual((code,b''),(process.wait(10),process.stderr.read())); self.assertCursor(got); self.assertClean(); self.assertEqual('2.8.0',self.active())
                (self.folder/'waits').unlink()

    def test_ctrl_c_in_the_first_and_last_line_gives_the_cursor_back(self):
        for point in ('__enter__','__exit__'):
            process, got, _ = self.child(point); self.assertEqual(130,process.wait(10)); self.assertCursor(got); (self.folder/'waits').unlink()
        # Nothing draws over the line that says so.
        drawn = self.drawn(); start = drawn.thread.start; before = signal.getsignal(signal.SIGINT)
        with patch.object(drawn.thread,'start',lambda: (start(),signal.raise_signal(signal.SIGINT))), self.assertRaises(KeyboardInterrupt): drawn.__enter__()
        self.assertFalse(drawn.thread.is_alive()); self.assertEqual(before,signal.getsignal(signal.SIGINT))

    def test_ctrl_z_gives_the_cursor_back_and_draws_again(self):
        process, got, slave = self.child('health_check'); process.send_signal(signal.SIGTSTP)
        self.assertTrue(os.WIFSTOPPED(os.waitpid(process.pid,os.WUNTRACED)[1])); self.assertCursor(got)
        os.write(slave,b'shell\r\n'); process.send_signal(signal.SIGCONT); (self.folder/'go').touch()
        self.assertEqual(0,process.wait(10)); self.assertCursor(got)
        rows = shown(b''.join(got).decode(),80,24); after = rows[rows.index('shell'):]
        self.assertEqual(['shell','','  Lattora  2.8.0 → 2.10.0'],after[:3])

    def test_ctrl_c_ends_a_program_whose_terminal_stands_still(self):
        process, _, slave = self.child('health_check'); termios.tcflow(slave,termios.TCOOFF); time.sleep(.3)
        process.send_signal(signal.SIGINT)
        self.until(lambda: not [*self.base.glob('.download-*')]); time.sleep(.3); process.send_signal(signal.SIGINT)
        self.assertEqual((130,b''),(process.wait(10),process.stderr.read())); self.assertClean(); self.assertEqual('2.8.0',self.active())
        (self.folder/'waits').unlink()
        process, got, slave = self.child('follow_version')
        # The switch is over before the rest is.
        self.until(lambda: '✓ Switched' in re.sub(r'\x1b\[[^m]*m','',b''.join(got).decode(errors='ignore')))
        termios.tcflow(slave,termios.TCOOFF); (self.folder/'go').touch(); time.sleep(1.5)
        self.assertIsNone(process.poll()); process.send_signal(signal.SIGINT)
        self.assertEqual((0,b''),(process.wait(10),process.stderr.read())); self.assertEqual('2.10.0',self.active())

    def test_an_update_goes_on_when_nobody_reads(self):
        (self.folder/'go').touch(); read, closed = os.pipe(); os.close(read)
        for output in (closed,*([os.open('/dev/full',os.O_WRONLY)] if Path('/dev/full').exists() else [])):
            process = self.child('follow_version',output)[0]; os.close(output)
            self.assertEqual((0,b''),(process.wait(20),process.stderr.read())); self.assertEqual('2.10.0',self.active())
            self.assertTrue((self.folder/'waits').exists(),'The skill is updated too'); (self.folder/'waits').unlink(); self.back()
        with patch('sys.stdout',None): self.assertIsInstance(screen.show('update',lambda: None,retry=''),screen.Plain)


real_download = install.download


def child(folder, point):
    """The other process: a real `lattora update` that stops at one place until the test goes on."""
    for number in (signal.SIGTERM,signal.SIGHUP,signal.SIGTSTP): signal.signal(number,signal.SIG_DFL)      # `nohup` turns one off.
    case = ScreenTests(); case.folder = Path(folder); case.home = case.folder/'home'; case.notes = []
    def wait(*_, **__):
        (case.folder/'waits').touch()
        while not (case.folder/'go').exists(): time.sleep(.01)
    for item in case.patched(health=wait if point == 'health_check' else None,follow=wait if point == 'follow_version' else None): item.start()
    def interrupted(*_):
        (case.folder/'waits').touch(); time.sleep(.2); raise KeyboardInterrupt
    if point == '__exit__': screen.Terminal.__exit__ = interrupted
    if point == '__enter__':
        start = threading.Thread.start
        threading.Thread.start = lambda thread: (start(thread),interrupted())
    return lattora.main(['update'])


if __name__ == '__main__': sys.exit(child(*sys.argv[2:])) if sys.argv[1:2] == ['child'] else unittest.main()
