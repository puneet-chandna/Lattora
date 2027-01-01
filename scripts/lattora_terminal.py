"""What Lattora writes on stdout and stderr. One rule holds for every command, and it is kept here:

**Words never decide about work.** A write to stdout or stderr never raises, whatever is behind it: a window, a file or a pipe. The first error
is kept, and later words are dropped. A letter that the encoding does not have is written as \\xe9. Only the files of a run are evidence, and there an error ends the run. At the end, `settle` asks once:
did the answer arrive? A run keeps its own exit code, also if nobody could read its answer. For every other command the answer is the work, so
it ends with an error if a file or a pipe did not take it. A window that was closed is not an error: nobody was there to read.

Python itself would raise in the middle of the work, and would even end with an exit code of its own (120) for text that it could not write. When
a window is gone, /dev/null replaces it for this program and for all that it starts.
"""
import errno
import fcntl
import io
import os
import select
import stat
import struct
import sys
import termios
import time

NEVER = errno.ENOTTY, errno.EINVAL, errno.ENODEV        # What /dev/null and other devices say that never were a terminal.
GONE = errno.EIO, errno.ENXIO, errno.EBADF              # What a closed terminal says. With another error, such as that of a sandbox, it may still show text.


class Output(io.RawIOBase):
    """stdout or stderr. `lost` has the error once nothing arrives any more. `window`: this is a terminal, or was one.
    `since`: when the write has begun that is not done yet."""
    since = None

    def __init__(self, number, name, window, lost=None):
        self.number, self.name, self.mode, self.window, self.lost = number, name, 'wb', window, lost
        try:
            self.device = os.fstat(number).st_rdev
        except OSError:
            self.device = None

    def fileno(self): return self.number
    def isatty(self): return not self.lost and os.isatty(self.number)
    def writable(self): return True

    def write(self, data):
        while not self.lost:
            self.since = time.monotonic()
            try:
                return os.write(self.number, data)
            except BlockingIOError:         # Somebody has made it so, and reads slowly.
                select.select([], [self.number], [])
            except OSError as error:
                self.lost = error
                if self.window:
                    forget(number for number in range(3) if same(number, self.device))
            finally:
                self.since = None
        return len(data)


class Nowhere(io.TextIOBase):
    """For what must be written and nobody reads. Unlike /dev/null it needs no file, so nobody has to close it."""
    def write(self, text): return len(text)


def same(number, device):
    """Is this the terminal that was lost? A closed one may not even tell what it is."""
    try:
        return os.fstat(number).st_rdev == device
    except OSError:
        return True


def forget(numbers):
    if not (numbers := list(numbers)):
        return
    nothing = os.open(os.devnull, os.O_RDWR)
    for number in numbers:
        os.dup2(nothing, number)
        os.set_inheritable(number, True)        # `dup2` does not do it if this number was free and is `nothing` itself.
    if nothing > 2:
        os.close(nothing)


def lost(stream):
    """The error since which nothing arrives at this stream, or None."""
    return getattr(raw(stream), 'lost', None)


def raw(stream):
    buffer = getattr(stream, 'buffer', None)
    return getattr(buffer, 'raw', buffer)           # With PYTHONUNBUFFERED there is nothing between them.


def stuck(stream):
    """The seconds that the present write to this terminal takes already, because the terminal stands still or is slow. 0 if there is none."""
    since = getattr(raw(stream), 'since', None)
    return time.monotonic() - since if since else 0


def undelivered():
    """The error if a file or a pipe did not take the answer, else None. For a command that must know it before its end."""
    return lost(sys.stdout) if getattr(raw(sys.stdout), 'window', None) is False else None


def terminal(number):
    """True for a terminal that works, None for a file or a pipe, and the error of a terminal that cannot be used, for example because it was
    closed before this program started: `isatty` calls that a file."""
    try:
        if not stat.S_ISCHR(os.fstat(number).st_mode):
            return None
        termios.tcgetattr(number)
    except OSError as error:            # On macOS a closed terminal may not even tell what it is.
        return error
    except termios.error as error:
        return None if error.args[0] in NEVER else OSError(*error.args)
    return True


def keep():
    """From now on nothing that is said can stop the work."""
    found = {number: terminal(number) for number in range(3)}
    closed = {number: error for number, error in found.items() if isinstance(error, OSError) and error.errno in GONE}
    forget(closed)          # First, so that no process that this one starts gets such a terminal.
    for name, number in (('stdout', 1), ('stderr', 2)):
        stream = getattr(sys, name)
        if stream is None and number in closed:         # Python has seen it, too.
            setattr(sys, name, Nowhere())
        try:
            number, below = stream.fileno(), raw(stream)
            if below is None or isinstance(below, Output):
                continue
            window = bool(found[number] if number in found else terminal(number))
            stream.flush()
            setattr(sys, name, io.TextIOWrapper(io.BufferedWriter(Output(number, stream.name, window, closed.get(number))), stream.encoding, 'backslashreplace',
                                                line_buffering=window or stream.line_buffering or stream.write_through))
        except (AttributeError, OSError, ValueError):       # No stream at all, or one that a test has put there.
            continue


def keep_app():
    """The same for the app, which draws on the first stderr of Python."""
    keep()
    if isinstance(raw(sys.stderr), Output):
        sys.__stderr__ = sys.stderr


def ended(number):
    """Is this terminal gone, which the app reads key by key? Then there is always something to read, and it is nothing. Some systems give an
    error instead. It must be so twice, because one wrong answer would end the app."""
    try:
        for _ in range(2):
            if not select.select([number], [], [], 0)[0] or struct.unpack('i', fcntl.ioctl(number, termios.FIONREAD, bytes(4)))[0]:
                return False
            time.sleep(.02)
    except (OSError, ValueError):
        pass
    return True


def settle():
    """Write what is left. Return the error if a file or a pipe did not take all of the answer."""
    error = None
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except AttributeError:
            continue
        except (OSError, ValueError) as problem:            # A command without `keep`. Python would try it again and end with 120.
            error = error or (problem if stream is sys.stdout else None)
            try:
                forget([stream.fileno()])
            except (OSError, ValueError):
                continue
    return error or undelivered()
