"""What the app does outside of itself.

A run gets its own session, as `lattora start` gives it one, so it outlives the app, its terminal and a crash. A job (the check of this
computer, a validation, a build, its tests, the installation of Java) is of no use without the app: its worker and the processes of that
worker end with the app.
"""
import asyncio
from contextlib import suppress
import json
import os
from pathlib import Path
import signal
import sys
import threading

from textual import work

import cloudsim
import cloudsim_runtime as runtime
import lattora_commands as commands
from lattora_json import Failure, parsed
import lattora_runs as runs
import lattora_splash as splash
import research_runner as shared

WORKER = cloudsim.ROOT/'scripts/cloudsim_worker.py'
LAST_BYTES, LAST_LINES = 65536, 500


def clean(value):
    """Text from files and programs without control characters."""
    return '\n'.join(shared.sanitize(line) for line in str(value).splitlines())


def tail(path):
    """The end of a log."""
    try:
        with Path(path).open('rb') as file:
            file.seek(max(0, file.seek(0, os.SEEK_END) - LAST_BYTES))
            return clean('\n'.join(map(runs.short, file.read().decode('utf-8', 'replace').splitlines()[-LAST_LINES:])))
    except (OSError, TypeError):
        return ''


def prepare(options):
    """(the plan of a run, what the user should know and agree to first). What cannot work is a Failure, before anything is written."""
    try:
        plan, reasons = commands.planned(options)
    except Failure as error:
        if error.code != 'INFEASIBLE' or error.more:        # `more` are the hosts that the placement of the user overloads. Such a run stops before it has a folder.
            raise
        return None, []         # The run records the proof, so that it can be looked at later.
    options.yes = True
    commands.allow('run', (), options, plan, reasons)
    shared.require_memory(options.heap_mib)
    others = len(commands.working(options.output_dir))
    return plan, [*(['This is a big run: ' + '; '.join(reasons) + '.'] if reasons else []),
                  *([f'{others} other {"run works" if others == 1 else "runs work"} now. Two at the same time are slower, and each one needs its own memory.'] if others else [])]


class Order:
    """A run that somebody has asked for, until it has a folder. It can be stopped in every moment of that time, and at once: nothing waits for the folder, so the
    stop also holds if this app is closed or killed directly after it."""
    def __init__(self):
        self.lock, self.stopped, self.process = threading.Lock(), False, None

    def begin(self, start):
        with self.lock:
            if self.stopped:
                raise Failure('CANCELLED', 'The run was stopped before it started.')
            self.process = start()
        return self.process

    def stop(self):
        with self.lock:
            self.stopped = True
            if self.process:
                self.process.send_signal(signal.SIGTERM)


def launch(options, arguments, order):
    """The folder of a run that has started. It goes on without this process, and that from the first moment: the user has asked for it here, so nobody
    has to hear its name first. The byte that says so follows the configuration at once, see `Started`."""
    folder, pipe = commands.launch(commands.inputs(options), [argument for argument in arguments if argument != '--plain'], (options.stdin or b'') + b'1', order.begin)
    pipe.close()
    threading.Thread(target=order.process.wait, daemon=True).start()        # So that no ended process stays in the list of the system while the app is open.
    return folder


def ask_to_stop(data):
    """Ask a run to stop, also one that this app has not started. This takes no time, and nothing after it depends on this app. `cancel` says why it did not work."""
    if runs.here(data) and runs.locked(Path(data['output_directory']), 'runner.lock'):
        with suppress(Failure, OSError):
            commands.leave_request(data)


def cancel(folder):
    """Stop a run, and wait until it has ended."""
    commands.cancel([str(folder)], lambda parser, given: parsed(parser.parse_args, given))


class Jobs:
    """The part of the app that has one supervised worker. `job` is what it does now, or None."""
    def __init__(self, **more):
        super().__init__(**more)
        self.job = self.process = self.child = self.java = self.checked = self.log_path = None
        self.said, self.handlers = {}, {}

    @property
    def ready(self):
        return bool(self.checked) and self.checked.get('status') == 'checked' and self.checked.get('exit_code') == 0

    def watch_signals(self):
        loop = asyncio.get_running_loop()
        for number in (signal.SIGTERM, signal.SIGINT):
            self.handlers[number] = signal.getsignal(number)
            loop.add_signal_handler(number, self.leave, number)
        if signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:           # `nohup`
            # Not in the loop, because that can stand still together with the terminal.
            self.handlers[signal.SIGHUP] = signal.signal(signal.SIGHUP, lambda number, frame: (splash.hung_up(self), loop.call_soon_threadsafe(self.leave, number)))
        if splash.asked:            # One came before this.
            self.leave(splash.asked)

    def leave(self, number):
        """A signal ends the app with the code that a shell expects."""
        self.exit(return_code=128 + number)

    async def on_unmount(self):
        await self.stop_worker()
        for number, handler in self.handlers.items():
            asyncio.get_running_loop().remove_signal_handler(number)
            signal.signal(number, handler)

    def check(self, java=None):
        """Look at Java and the memory. `java` is another JDK that is used from now on if it works."""
        if self.job is None:
            self.checked = None
            self.start_job('check', ['--check', '--plain', '--heap-mib', str(self.preferences.get('heap_mib', 1024))], java)

    def start_job(self, job, arguments, java=None):
        self.job, self.said, self.log_path = job, {}, None
        self.run_job(job, arguments, java)

    @work(exclusive=True, group='job', exit_on_error=False)
    async def run_job(self, job, arguments, java):
        folder, errors, result, env = None, bytearray(), None, dict(os.environ)
        if java or self.java:
            env['JAVA_HOME'] = str(java or self.java)
        try:
            self.process = await asyncio.create_subprocess_exec(sys.executable, '-B', str(WORKER), *arguments, env=env, limit=1 << 20,
                                                                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)

            async def listen():
                while part := await self.process.stderr.read(8192):
                    errors.extend(part)
                    del errors[:-LAST_BYTES]
            listener = asyncio.create_task(listen())
            try:
                async for line in self.process.stdout:
                    event = json.loads(line)
                    if event['event'] == 'progress':
                        self.said = {**event.get('progress', {}), 'stage': event['stage']}
                    elif event['event'] == 'child':
                        self.track_child(event)
                    elif event['event'] == 'log':
                        folder, self.log_path = event.get('output_directory') or folder, event['path']
                    elif event['event'] == 'complete':
                        result = event['metadata']
                code = await self.process.wait()
                await self.stop_worker()
            finally:
                if self.process.returncode is None:
                    listener.cancel()
                await asyncio.gather(listener, return_exceptions=True)
            code = 128 - code if code < 0 else code
            if not result:
                result = failed(folder, code, 'The program that did this ended without a result. ' + clean(errors.decode('utf-8', 'replace')))
            elif code != result.get('exit_code'):
                result = failed(folder, code, 'The program that did this contradicts its own record.')
        except asyncio.CancelledError:
            await self.stop_worker()
            raise
        except Exception as error:
            await self.stop_worker()
            result = failed(folder, 1, clean(error))
        finally:
            self.job = self.child = None
        if job == 'check':
            self.checked = result
            if java and self.ready:
                self.java = java
                runtime.save_java_home(java)
        self.job_ended(job, result, java)

    def track_child(self, event):
        """The process that the worker started, with its birth time: its number alone could belong to another process later."""
        pid = event.get('pid')
        found = pid and self.process and (event.get('identity') or runtime.owned_child_identity(pid, self.process.pid))
        self.child = found if found and found['pid'] == pid and found['parent'] == self.process.pid else None

    async def stop_worker(self):
        if not self.process:
            return
        if self.process.returncode is None:
            try:
                self.process.send_signal(signal.SIGTERM)
                await asyncio.wait_for(self.process.wait(), 8)
            except ProcessLookupError:
                pass
            except asyncio.TimeoutError:
                runtime.stop_owned_child(self.child)
                self.process.kill()
                await self.process.wait()
        runtime.stop_owned_child(self.child)
        self.child = None

    def drop_job(self):
        """The first step of `stop_worker`, for an app that ends at once. It may come from a thread. The worker ends what it has started itself."""
        if self.process and self.process.returncode is None:
            self.process.send_signal(signal.SIGTERM)

    def interrupt_job(self):
        if self.process and self.process.returncode is None:
            self.process.send_signal(signal.SIGINT)


def failed(folder, code, error):
    """The record of a job whose worker died. What the worker had written stays."""
    path, found = folder and Path(folder)/'runner.json', {}
    try:
        found = json.loads(path.read_text(encoding='utf-8')) if path and path.stat().st_size <= runs.MAX_BYTES else {}
    except (OSError, ValueError):
        pass
    found = {**(found if isinstance(found, dict) else {}), 'status': 'failed', 'exit_code': code or 1, 'validation': 'NOT_RUN', 'error': error, 'finished_at': shared.stamp()}
    if folder:
        found['output_directory'] = str(folder)
        shared.release_reserve(Path(folder))        # The worker kept this room for its last status, and could not use it.
        try:
            shared.save_metadata(Path(folder), found)
        except OSError as problem:
            found['error'] += ' Its record could not be written: ' + clean(problem)
    return found
