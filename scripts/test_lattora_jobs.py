"""The worker that the app supervises: how it ends, what it leaves, and which Java is used."""
import asyncio
import json
import os
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from textual.app import App

from lattora_jobs import Jobs, failed, tail
import research_runner as shared
from test_research_runner import process_alive

SLEEPS = 'import time; time.sleep(60)'


class Alone(Jobs, App):
    """An app without screens."""
    def __init__(self):
        super().__init__()
        self.preferences, self.ended = {}, []

    def job_ended(self, job, result, java):
        self.ended.append((job, result))


class JobTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        jdk = self.root/'jdk/bin'
        jdk.mkdir(parents=True)
        for name, version in (('java', 'openjdk version "21.0.1"'), ('javac', 'javac 21.0.1')):
            (jdk/name).write_text(f'#!{sys.executable}\nprint({version!r})\n')
            (jdk/name).chmod(0o755)
        # The guards for the real memory have their own tests.
        self.worker(f'import sys\nsys.path.insert(0, {str(Path(__file__).resolve().parent)!r})\nimport cloudsim_worker\n'
                    'cloudsim_worker.cloudsim.shared.require_memory = lambda heap: 4 << 30\nsys.exit(cloudsim_worker.main())\n')
        for change in (patch('lattora_jobs.WORKER', self.root/'worker.py'),
                       patch.dict(os.environ, {'JAVA_HOME': str(self.root/'jdk'), 'JAVA_TOOL_OPTIONS': '', 'JDK_JAVA_OPTIONS': '', '_JAVA_OPTIONS': ''})):
            change.start()
            self.addCleanup(change.stop)

    def worker(self, text):
        (self.root/'worker.py').write_text(text)

    async def done(self, app):
        async with asyncio.timeout(30):
            while app.job:
                await asyncio.sleep(.01)

    async def gone(self, number):
        async with asyncio.timeout(10):
            while process_alive(number):
                await asyncio.sleep(.01)

    async def test_a_check_makes_the_computer_ready_and_leaves_no_folder(self):
        app = Alone()
        async with app.run_test():
            app.check()
            self.assertFalse(app.ready)
            await self.done(app)
            self.assertTrue(app.ready, app.checked)
            self.assertNotIn('output_directory', app.checked)

    async def test_another_java_is_kept_only_if_it_works(self):
        with patch.dict(os.environ, {'JAVA_HOME': str(self.root/'missing')}), patch('cloudsim_runtime.save_java_home') as save:
            app = Alone()
            async with app.run_test():
                app.check()
                await self.done(app)
                self.assertFalse(app.ready)
                app.check(self.root/'nowhere')
                await self.done(app)
                self.assertEqual((app.ready, app.java), (False, None))
                save.assert_not_called()
                app.check(self.root/'jdk')
                await self.done(app)
                self.assertEqual((app.ready, app.java), (True, self.root/'jdk'))
                save.assert_called_once_with(self.root/'jdk')

    async def test_a_worker_that_dies_or_talks_nonsense_is_a_failure(self):
        for text, said in (('import sys; print("bad thing", file=sys.stderr); sys.exit(9)', 'bad thing'), ('print("no json")', 'Expecting value'),
                           ('import json; print(json.dumps({"event": "complete", "metadata": {"exit_code": 0}})); raise SystemExit(4)', 'contradicts')):
            self.worker(text)
            app = Alone()
            async with app.run_test():
                app.start_job('validate', [])
                await self.done(app)
            (job, result), = app.ended
            self.assertEqual((job, result['status'], result['validation']), ('validate', 'failed', 'NOT_RUN'))
            self.assertNotEqual(result['exit_code'], 0)
            self.assertIn(said, result['error'])

    async def test_leaving_the_app_ends_its_worker_and_what_that_has_started(self):
        self.worker(f'import json, subprocess, sys, time\nchild = subprocess.Popen([sys.executable, "-c", {SLEEPS!r}], start_new_session=True)\n'
                    'print(json.dumps({"event": "child", "pid": child.pid}), flush=True)\ntime.sleep(60)')
        app = Alone()
        async with app.run_test():
            app.start_job('build', [])
            async with asyncio.timeout(10):
                while not app.child:
                    await asyncio.sleep(.01)
            worker, child = app.process.pid, app.child['pid']
        await self.gone(worker)
        await self.gone(child)

    async def test_a_signal_ends_the_app_with_its_code(self):
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            app = Alone()
            # Its thread stays until the program ends, and here that would be in all other tests.
            with patch('lattora_splash.hung_up') as hung_up:
                async with app.run_test():
                    app.watch_signals()
                    signal.raise_signal(number)
                    async with asyncio.timeout(20):
                        while app.return_code is None:
                            await asyncio.sleep(.01)
            self.assertEqual(app.return_code, 128 + number)
            self.assertEqual([one.args for one in hung_up.call_args_list], [(app,)] if number == signal.SIGHUP else [])

    async def test_a_dead_leader_does_not_hide_what_it_has_started(self):
        leader = (f'import subprocess, sys, time; child = subprocess.Popen([sys.executable, "-c", {SLEEPS!r}]);'
                  f'open({str(self.root/"number")!r}, "w").write(str(child.pid) + "\\n"); time.sleep(60)')
        worker = await asyncio.create_subprocess_exec(sys.executable, '-c', 'import subprocess, sys, time\n'
                                                      'leader = subprocess.Popen([sys.executable, "-c", sys.argv[1]], start_new_session=True, stdout=subprocess.DEVNULL)\n'
                                                      'print(leader.pid, flush=True); leader.wait(); print("ended", flush=True); time.sleep(60)', leader, stdout=asyncio.subprocess.PIPE)
        number = int(await asyncio.wait_for(worker.stdout.readline(), 20))
        try:
            async with asyncio.timeout(10):
                while not (self.root/'number').exists() or not (self.root/'number').read_text().endswith('\n'):
                    await asyncio.sleep(.01)
            other, app = int((self.root/'number').read_text()), Alone()
            app.process = worker
            app.track_child({'pid': number})
            os.kill(number, signal.SIGTERM)
            await asyncio.wait_for(worker.stdout.readline(), 20)
            self.assertTrue(process_alive(other))
            await app.stop_worker()
            await self.gone(other)
        finally:
            for end in (worker.kill, lambda: os.killpg(number, signal.SIGKILL)):
                try:
                    end()
                except ProcessLookupError:
                    pass
            await asyncio.wait_for(worker.wait(), 20)

    def test_the_record_of_a_dead_worker_keeps_what_was_there(self):
        (self.root/'runner.json').write_text('{"profile": "smoke", "status": "build"}')
        result = failed(str(self.root), 137, 'It died.')
        self.assertEqual((result['profile'], result['status'], result['exit_code'], result['validation']), ('smoke', 'failed', 137, 'NOT_RUN'))
        self.assertEqual(json.loads((self.root/'runner.json').read_text())['error'], 'It died.')
        self.assertEqual(failed(None, 0, 'It died.')['exit_code'], 1)

    def test_the_record_of_a_dead_worker_gets_the_room_that_the_worker_kept(self):
        reserve, save = self.root/shared.RESERVE, shared.save_metadata
        shared.reserve(self.root, {})
        def full(folder, record):           # A full disk: only the room of the reserve is there.
            if reserve.exists():
                raise OSError(28, 'No space left on device')
            save(folder, record)
        with patch.object(shared, 'save_metadata', full):
            failed(str(self.root), 137, 'It died.')
        self.assertEqual(json.loads((self.root/'runner.json').read_text())['error'], 'It died.')
        self.assertFalse(reserve.exists())

    def test_a_log_is_plain_text_and_only_its_end_is_read(self):
        path = self.root/'console.log'
        path.write_text('first\n' + 'x' * 100 + '\n' * 80000 + "\x1b[31mred\x1b[0m [bold]\n[production] {'detail': 'HO works', 'total': 4}\n")
        text = tail(path)
        self.assertNotIn('\x1b', text)
        self.assertNotIn('first', text)
        self.assertIn('[bold]', text)
        self.assertTrue(text.endswith('[production] HO works'))
        self.assertEqual((tail(self.root/'none'), tail(None)), ('', ''))


if __name__ == '__main__':
    unittest.main()
