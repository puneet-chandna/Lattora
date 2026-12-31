"""The terminal of a command that has to reach its end, whatever happens to the window.

If somebody closes the window, every write to it is an error, of a kind that depends on the system, and Python would even end with an exit code
of its own (120) for the text that it could not write. So this is handled where the text leaves the program, and nowhere else: from the first
error on, the terminal is replaced by /dev/null for this program and for all that it starts.
"""
import io
import os
import sys


class Output(io.RawIOBase):
    """stdout or stderr on a terminal. `lost` has the error once the terminal is gone."""
    def __init__(self, number, name):
        self.number, self.name, self.mode, self.lost = number, name, 'wb', None
        self.device = os.fstat(number).st_rdev

    def fileno(self): return self.number
    def isatty(self): return not self.lost and os.isatty(self.number)
    def writable(self): return True

    def write(self, data):
        try:
            return os.write(self.number, data)
        except BlockingIOError:
            return None
        except OSError as error:
            self.lost = error
            forget(number for number in range(3) if same(number, self.device))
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
    nothing = os.open(os.devnull, os.O_RDWR)
    for number in numbers:
        os.dup2(nothing, number)
    if nothing > 2:
        os.close(nothing)


def lost(stream):
    """The error with which this stream lost its terminal, or None."""
    return getattr(getattr(getattr(stream, 'buffer', None), 'raw', None), 'lost', None)


def keep():
    """From now on this program works on without its terminal. A file or a pipe stays what it is: there an error is an error."""
    for name in ('stdout', 'stderr'):
        stream = getattr(sys, name)
        try:
            number = stream.fileno()
            if isinstance(stream.buffer.raw, Output) or not os.isatty(number):
                continue
            stream.flush()
            setattr(sys, name, io.TextIOWrapper(io.BufferedWriter(Output(number, stream.name)), stream.encoding, stream.errors, line_buffering=True))
        except (AttributeError, OSError, ValueError):       # No stream at all, or one that a test has put there.
            continue


def settle():
    """Write what is left. False if a file or a pipe did not take it: then it is dropped, because Python would try it again and end with 120."""
    good = True
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except AttributeError:
            continue
        except (OSError, ValueError):
            good = False
            try:
                forget([stream.fileno()])
            except (OSError, ValueError):
                continue
    return good
