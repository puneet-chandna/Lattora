"""The screen of an update in a real pseudo terminal, with small packages and without a network."""
import fcntl
import io
import json
import os
import pty
import re
import signal
import struct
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


def shown(written, width):
    """What a terminal shows after this output. It knows only what the screen uses."""
    rows = [[]]; row = column = 0
    for code, end, char in re.findall(r'\x1b\[([?\d;]*)([A-Za-z])|([^\x1b])', written):
        if char == '\r': column = 0
        elif char == '\n': row += 1
        elif char:
            if column == width: row, column = row+1, 0
            while len(rows) <= row: rows.append([])
            rows[row] += [' ']*(column+1-len(rows[row])); rows[row][column] = char; column += 1
        elif end == 'A': row = max(0,row-int(code))
        elif end == 'K': rows[row:row+1] = [rows[row][:column]] if row < len(rows) else []
        elif end == 'J': rows[row:] = [rows[row][:column]] if row < len(rows) else []
        else: assert end in 'mhl', end
        while len(rows) <= row: rows.append([])
    return [''.join(line).rstrip() for line in rows]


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
        root = self.folder/('bundle-'+version); (root/'files').mkdir(parents=True,exist_ok=True); files = {}
        for number in range(40):
            path = root/f'files/{number}'; path.write_text(version*(number+1))
            files[f'files/{number}'] = {'sha256':lattora_context.sha256(path),'size':path.stat().st_size}
        (root/'distribution.json').write_text(json.dumps({'schema':1,'product':'lattora','version':version,'platform':lattora_context.target_platform(),
            'source_revision':'a'*40,'source_dirty':False,'verification':{'java':'PASS','python':'PASS'},'files':files}))
        return root

    def patched(self, version='2.10.0', health=None, download=None):
        archive = self.folder/'archive.tar.gz'
        with tarfile.open(archive,'w:gz') as stream: stream.add(self.bundle(version),arcname='bundle')
        asset = {'name':'archive.tar.gz','sha256':lattora_context.sha256(archive),'size':archive.stat().st_size}
        return (patch.object(install,'discover_release',return_value=({'version':version,'notes':self.notes},asset)),
                patch.object(install,'RELEASE_URL',self.folder.as_uri()+'/'), patch.object(install,'health_check',health or (lambda root: None)),
                patch.object(install,'follow_version',lambda say: say('Added a skill.')),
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

    def terminal(self, *arguments, columns=80, lines=24, env=(), animation=False, **options):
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
        self.assertTrue(written.endswith('\x1b[?25h'),'The cursor is given back')
        # A busy computer can need some seconds.
        return code, written, [re.sub(r'(, in)? +\d+ s$','',row) for row in shown(written,columns)]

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
        for columns, lines in ((40,24),(12,24),(80,6),(300,50)):
            with self.subTest(columns=columns,lines=lines):
                code, written, rows = self.terminal('update',columns=columns,lines=lines)
                self.assertEqual(0,code); self.back()
                self.assertEqual(1,sum('Go back' in row for row in rows)); self.assertLessEqual(max(map(len,rows)),columns)
                if columns == 40: self.assertIn('    2.10.0  Very very very very very v…',rows)
        with patch.object(screen,'FRAME',.001):
            for columns in range(34,120):
                drawn = screen.Terminal('update',lambda: '2.8.0','again',None,io.StringIO(),self.env); drawn.found('2.8.0','2.10.0'); drawn.begin('download')
                drawn.part('Downloading')(3e8,9e8)
                for moment in range(30):
                    line = drawn.lines(drawn.began+moment/10,columns)[4]
                    self.assertLessEqual(len(''.join(text for text,*_ in line)),columns)

    def test_check_says_what_is_new_and_changes_nothing(self):
        code, _, rows = self.terminal('update','--check')
        self.assertEqual((0,'2.8.0'),(code,self.active()))
        self.assertEqual('  Lattora 2.10.0 is available. You have 2.8.0.',rows[1]); self.assertIn('  Update with: lattora update',rows)
        for arguments in (['update'],['update','--check']):
            self.assertEqual(['','  ✓ Lattora 2.8.0 is up to date.','',''],[row for row in self.terminal(*arguments,version='2.8.0')[2] if 'skill' not in row])
            self.assertIn('  ✓ Lattora 2.8.0 is newer than the release 2.7.0.',self.terminal(*arguments,version='2.7.0')[2])

    def test_rollback_and_a_first_installation_look_the_same(self):
        code, _, rows = self.terminal('rollback')
        self.assertEqual((1,['','  Lattora  2.8.0','','  ✗ No previously active version is available.','','  Lattora 2.8.0 still works and was not changed.','','']),(code,rows))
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
                self.assertIn('  Lattora 2.8.0 still works and was not changed.',rows); self.assertIn('  Try again with: lattora update',rows)
                self.assertFalse([row for row in rows if '·' in row or 'ready' in row])

    def test_ctrl_c_stops_cleanly_and_never_says_what_is_not_true(self):
        def interrupt(*_, **__): os.kill(os.getpid(),signal.SIGINT); time.sleep(10)
        code, _, rows = self.terminal('update',health=interrupt)
        self.assertEqual((130,'2.8.0'),(code,self.active())); self.assertClean()
        self.assertIn('    Stopped.',rows); self.assertIn('  Lattora 2.8.0 still works and was not changed.',rows)
        # After the switch the new version is there, and the screen says so.
        patches = self.patched()
        with patch.object(self,'patched',return_value=(*patches,patch.object(install,'follow_version',interrupt))):
            code, _, rows = self.terminal('update')
        self.assertEqual((130,'2.10.0'),(code,self.active())); self.assertIn('  Lattora 2.10.0 is active now.',rows)
        self.assertNotIn('still works',''.join(rows))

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
        drawn = screen.Terminal('update',lambda: '2.8.0','again',None,io.StringIO(),self.env); frames = []
        def slow(now): frames.append(now); time.sleep(.1)
        with patch.object(drawn,'draw',slow): drawn.thread.start(); time.sleep(.7); drawn.stop.set(); drawn.thread.join()
        self.assertLessEqual(len(frames),4)


real_download = install.download

if __name__ == '__main__': unittest.main()
