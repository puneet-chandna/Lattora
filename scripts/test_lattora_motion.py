"""The pictures of an installation and of an update: what they show, and that they never harm the work."""
import fcntl
import hashlib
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

import build_lattora as builder
import lattora_context
import lattora_motion as motion
import lattora_scene as scene
from test_lattora_screen import shown

BASH = os.environ.get('LATTORA_TEST_BASH','/bin/bash')
AWK = os.environ.get('LATTORA_TEST_AWK') or shutil.which('awk')
END = '\x1b[?25h\x1b[?2026l'


class InstallerTests(unittest.TestCase):
    """install.sh in a real pseudo terminal, with a small archive, a curl that waits for the test, and an awk whose process is known."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='lattora motion '); self.addCleanup(folder.cleanup); self.folder = Path(folder.name).resolve()
        for name in ('home','tools','tmp'): (self.folder/name).mkdir()
        self.closed = []
        self.env = {'HOME':str(self.folder/'home'),'PATH':f'{self.folder}/tools:/usr/bin:/bin:/usr/sbin:/sbin','TMPDIR':str(self.folder/'tmp'),'TERM':'xterm-256color',
                    'COLORTERM':'truecolor','LANG':'en_US.UTF-8','TEST':str(self.folder),'TEST_AWK':AWK}
        self.tool('awk','case "$*" in *columns=*) echo $$ > "$TEST/awk" ;; esac\nexec "$TEST_AWK" "$@"')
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

    def start(self, columns=80, lines=24, env=(), before=''):
        """(process, what the terminal got so far, the terminal). It is the terminal of the process, so the keys work too."""
        for name in ('waits','go','installed'): (self.folder/name).unlink(missing_ok=True)
        (self.folder/'install.sh').write_text(builder.installer_script('2.10.0',{lattora_context.target_platform():self.asset}))
        master, slave = pty.openpty(); fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',lines,columns,0,0)); got = []
        def ready():
            os.setsid(); fcntl.ioctl(0,termios.TIOCSCTTY,0)
            for number in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP): signal.signal(number,signal.SIG_DFL)
        command = [BASH,'-c',before+'exec "$0" "$1"',BASH,str(self.folder/'install.sh')] if before else [BASH,str(self.folder/'install.sh')]
        process = subprocess.Popen(command,stdin=slave,stdout=slave,stderr=slave,env={**self.env,**dict(env)},cwd=self.folder,preexec_fn=ready)
        def read():
            try:
                while data := os.read(master,65536): got.append(data)
            except OSError: pass
        reader = threading.Thread(target=read,daemon=True); reader.start()
        def close():
            try: os.killpg(process.pid,signal.SIGKILL)
            except OSError: pass
            process.wait()
            if process not in self.closed: os.close(slave)
            reader.join(5)
            if process not in self.closed: os.close(master)
        self.master = master; self.addCleanup(close); self.slave = slave; self.until(lambda: (self.folder/'waits').exists() or process.poll() is not None)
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
        text = '\n'.join(rows); self.assertRegex(text,r'(?m)^ +Installed 2\.10\.0  in \d+ s$'); self.assertRegex(text,'▐ ▌ ▐ ▌ ▐ ▌|▐▌▐▌▐▌'); self.assertNotIn('✓',text); self.assertTrue((self.folder/'installed').exists())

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
        self.tool('awk','case "$*" in *columns=*) echo $$ > "$TEST/awk" ;; esac\nexec "$TEST_AWK" "$@"')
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

    def test_after_ctrl_z_the_picture_comes_again_below_the_shell(self):
        process, got = self.start(); self.painted(got)
        os.killpg(process.pid,signal.SIGSTOP); os.waitid(os.P_PID,process.pid,os.WSTOPPED|os.WNOWAIT); time.sleep(.1); os.write(self.slave,b'\r\nshell\r\n'); os.killpg(process.pid,signal.SIGCONT)
        self.painted(got,4); self.go(); rows = self.assertEnd(process,got); place = rows.index('shell')
        self.assertInstalled(rows[place:])

    def test_another_window_during_the_download(self):
        process, got = self.start(); self.painted(got)
        for lines, columns in ((30,100),(10,40),(20,70)):
            fcntl.ioctl(self.slave,termios.TIOCSWINSZ,struct.pack('HHHH',lines,columns,0,0)); time.sleep(.7)
        self.go(); rows = self.assertEnd(process,got,columns=100,lines=30); self.assertInstalled(rows)

    def test_each_failure_is_told_below_the_picture(self):
        def fails(text, title, step=lambda: None):
            process, got = self.start(); self.painted(got); step(); self.go(); rows = self.assertEnd(process,got,(1,))
            self.assertEqual(['  ✗ '+title,'    '+text,'','  Nothing was installed. Try again with the same command.','',''],rows[-6:]); self.assertFalse((self.folder/'installed').exists())
        (self.folder/'cut').touch(); fails('end of response','Download'); (self.folder/'cut').unlink()
        self.asset['sha256'] = 'a'*64; fails('Download checksum mismatch.','Check the download')

    def test_a_full_disk_ends_the_installation_and_says_so(self):
        # No file may get a byte, not even the one that says which picture comes.
        process, got = self.start(before="trap '' XFSZ; ulimit -f 0; "); rows = self.assertEnd(process,got,(1,)); self.assertIn('  ✗ Download',rows)

    def test_where_no_picture_fits_there_are_lines(self):
        for env, columns, lines in (({'NO_COLOR':'1'},80,24),({'LATTORA_MOTION':'off'},80,24),({'LC_ALL':'C'},80,24),({'TERM':'linux'},80,24),({},56,24),({},80,16)):
            with self.subTest(env=env,columns=columns,lines=lines):
                process, got = self.start(columns,lines,env); self.go(); rows = self.assertEnd(process,got,columns=columns,lines=lines)
                self.assertEqual('Checking and unpacking the download',rows[1]); self.assertLines(rows,'+' if 'TERM' in env or 'LC_ALL' in env else '✓')


def child(folder):
    """The program in the archive: the real screen, and work that is only a file."""
    import lattora_screen as screen
    active = [None]
    with screen.show('install',lambda: active[0],retry='the same installer',new='2.10.0') as steps:
        steps.begin('check'); steps.begin('install'); (Path(folder)/'installed').touch(); time.sleep(20 if (Path(folder)/'slow').exists() else 0); steps.begin('switch'); active[0] = '2.10.0'; steps.changed('2.10.0'); steps.hurry = True; steps.then('Start with:','lattora')
    return steps.code


if __name__ == '__main__': sys.exit(child(os.environ['TEST'])) if sys.argv[1:2] == ['child'] else unittest.main()
