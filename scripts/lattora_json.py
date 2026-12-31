"""One result object for every command, printed as text or as one line of JSON, and the exact code of every error.

A command returns an `Answer` or raises a `Failure`. The JSON format is beta. Readers must ignore unknown fields
and stop at an unknown first number of `schema_version`. The names of the error codes do not change.
"""
import argparse
from collections import namedtuple
from contextlib import contextmanager
from difflib import get_close_matches
import io
import json
import re
import shlex
import signal
import sys
import threading

import dynamic_model
import lattora_context as context
import research_runner as shared
import scenario_runner as scenario
import lattora_terminal as terminal

SCHEMA_VERSION = '1.0'
ROOM = 1000
JSON_HELP = 'one JSON object on stdout, messages on stderr (beta: fields may still change)'
SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
READING = threading.local()       # `said`: where the errors of the options go that this thread reads now. The app reads options in several threads at once.

# `shown` is called when `text`, or the JSON, has arrived. `more` is text that comes after it: helpful, but nothing depends on it.
Answer = namedtuple('Answer', 'kind data text warnings next exit shown more', defaults=('', (), (), 0, None, ()))
Code = namedtuple('Code', 'exit retry meaning fix')
CODES = {
    'USAGE': Code(2, False, 'The command, an option or a combination of options is wrong.', 'Run the command with --help.'),
    'CONFIG_INVALID': Code(2, False, 'A key or a value in the configuration is wrong.',
                           'Correct the value that the message names. "lattora config schema scenario" and "lattora config schema dynamic" show every key and its limits. '
                           '"--set KEY=null" removes a key that is not allowed here.'),
    'CONFIG_UNREADABLE': Code(1, False, 'The configuration or its list of VMs cannot be read.', 'Check the path.'),
    'PRESET_UNKNOWN': Code(2, False, 'There is no preset with this name.', 'Run "lattora presets" for all names.'),
    'FILE_EXISTS': Code(1, False, 'The output exists already and is not replaced.', 'Choose another output. "config new", "inventory" and "placement" also have --replace.'),
    'INFEASIBLE': Code(1, False, 'It is proven that these VMs do not fit on these hosts.', 'Use more or larger hosts, or fewer or smaller VMs.'),
    'NO_PLACEMENT': Code(1, False, 'The algorithm found no host for some VM, so there is no placement to show.',
                         'Use more or larger hosts, a longer search or another algorithm.'),
    'MEMORY_LOW': Code(1, True, 'Not enough memory is free to start Java.', 'Close other programs, then start the experiment again.'),
    'DISK_LOW': Code(1, True, 'Not enough disk space is free.', 'Free some space, or use --output-dir on another disk.'),
    'DATA_FOLDER_READ_ONLY': Code(1, False, 'The results folder cannot be written, for example in a sandbox.',
                                  'Add --output-dir ./lattora-results in a folder that can be written.'),
    'CONFIRMATION_NEEDED': Code(2, False, 'The run is big, so the user must agree first.', 'Ask the user, then add --yes.'),
    'RUN_NOT_FOUND': Code(2, False, 'No run has this name.', 'Run "lattora results --json" for all runs.'),
    'RUN_AMBIGUOUS': Code(2, False, 'More than one run has this name.', 'Use the full path of the run.'),
    'RUN_NOT_COMPLETE': Code(1, False, 'The run has not finished, so it has no result.', 'Wait for it with "lattora wait RUN --json".'),
    'NOT_SUPPORTED': Code(1, False, 'This command cannot do that for this kind of run, or has no JSON output.',
                          'Run "lattora agent" for what is possible.'),
    'VALIDATION_FAILED': Code(1, False, 'The independent check disagrees with the run, or its files were changed.',
                              'Do not use the numbers of this run.'),
    'TIME_LIMIT': Code(124, False, 'The run reached its --time-limit. Its partial files are no evidence.', 'Use a longer --time-limit or a smaller run.'),
    'CANCELLED': Code(130, False, 'The run was stopped by "lattora cancel", Ctrl+C or another signal. Its partial files are no evidence.',
                      'Somebody stopped this run. Ask the user before you start it again.'),
    'RUN_LOST': Code(1, True, 'The program that ran the experiment ended without a result: it was killed, or the disk was full. Its partial files are no evidence.',
                     'Start the experiment again with the command that "lattora explain RUN" gives. In a sandbox use "lattora run", not "lattora start".'),
    'ENGINE_FAILED': Code(1, False, 'The Java engine stopped with an error.', 'Read the log lines of "lattora explain RUN".'),
    'BUILD_FAILED': Code(1, False, 'The build or its tests failed. Only a source checkout builds.', 'Read the build log.'),
    'JAVA_MISSING': Code(1, False, 'No usable Java 21 was found. Only a source checkout needs one.', 'Run "./lattora.sh --setup", or set JAVA_HOME to a JDK 21.'),
    'RUN_MOVED': Code(1, False, 'The run was moved or copied, so the paths that it recorded no longer fit. This does not mean that it is damaged.',
                      'Use the original folder, or put the run back there.'),
    'INSTALL_DAMAGED': Code(1, False, 'Files of the installed app are missing or changed.', 'Run "lattora uninstall", then install Lattora again. Results and settings stay.'),
    'FAILED': Code(1, False, 'The command could not do its work. The message says why.', 'Follow the message.'),
    'INTERNAL': Code(1, False, 'A bug in Lattora.', 'Report it at https://github.com/puneet-chandna/Lattora/issues.')}
# New errors carry their code. These texts serve the runs of older versions, which recorded only the text. The first match counts.
TEXTS = tuple((re.compile(pattern), code) for pattern, code in (
    ('^Insufficient usable memory', 'MEMORY_LOW'), ('No space left on device|Dis[ck] quota exceeded', 'DISK_LOW'),
    ('child failed with exit .*SCENARIO_INFEASIBLE', 'INFEASIBLE'), ('child failed with exit', 'ENGINE_FAILED'),
    ('^Independent .*validation failed|^Validation did not report its replay status', 'VALIDATION_FAILED'),
    ('^(Build/check failed|Build inputs changed|Maven wrapper setup failed|Java verification|Invalid Java test report|Packaged JAR changed'
     '|Source revision changed|Expected exactly one packaged)', 'BUILD_FAILED'),
    ('^(Distribution |Cannot read manifest|Installed engine provenance|Retained engine integrity|Bundled Java)', 'INSTALL_DAMAGED'),
    ('^Java setup required|select a full JDK 21', 'JAVA_MISSING')))
FIELD = re.compile(r'(?:unknown field: |duplicate field: )?((?:' + '|'.join({*scenario.TOP_KEYS, *dynamic_model.TOP_KEYS}) + r')(?:\[\d+\])?(?:\.\w+)*)')


class Failure(Exception):
    """An error with one of the CODES. `next` has commands that can help."""
    def __init__(self, code, message, *, fix=None, next=(), run=None, exit=None, field=None, value=None, allowed=None, more=None, lines=()):
        super().__init__(message)
        self.code, self.message, self.next = code, clip(message), tuple(next)
        self.fix = fix or CODES[code].fix
        self.exit = CODES[code].exit if exit is None else exit
        self.details = {'field': field, 'value': value, 'allowed': allowed}
        self.more, self.lines = more or {}, lines      # The same facts for JSON and for people.
        self.run = run
        self.usage = ''         # All that a reader of options has said, see `in_short`.

    def facts(self):
        return {'code': self.code, 'message': self.message, **self.details, 'fix': self.fix, 'retry': CODES[self.code].retry, 'run': self.run, **self.more}


def clip(text):
    text = shared.sanitize(text)
    return text if len(text) <= ROOM else text[:ROOM] + ' …'


def command(*arguments):
    """A complete command for a shell."""
    launcher = 'lattora' if context.get_context().bundled else str(context.ROOT/'lattora.sh')
    return shlex.join([launcher, *map(str, arguments)])


def add_json(parser):
    parser.add_argument('--json', action='store_true', help=JSON_HELP)


def table(rows):
    rows = list(rows)
    widths = [max(len(str(cell)) for cell in column) for column in zip(*rows)]
    return ['  '.join(str(cell).ljust(width) for cell, width in zip(row, widths)).rstrip() for row in rows]


def from_stdin(arguments):
    """What to add to a command that reads its configuration from stdin, if somebody shall use it again."""
    return ' with the same configuration on stdin' if '--config=-' in arguments or ('--config', '-') in zip(arguments, arguments[1:]) else ''


def code_of(text):
    return next((code for pattern, code in TEXTS if pattern.search(text)), 'FAILED')


def memory(text):
    """Value, limit and fix of a memory error, if its text has them."""
    found = re.search(r'(\d+) MiB available, (\d+) MiB required', text)
    if not found:
        return {}
    free, needed = map(int, found.groups())
    fix = CODES['MEMORY_LOW'].fix + (' A smaller --heap-mib also helps.' if needed > 3072 else ' A smaller --heap-mib does not help.')
    return {'value': free, 'allowed': f'{needed} MiB or more', 'fix': fix}


def failure(error, arguments=()):
    """The Failure of any exception. `arguments` is the command that raised it."""
    text = str(error)
    if isinstance(error, Failure):
        return error
    if isinstance(error, context.ReadOnlyFolder):
        better = error.command(arguments)
        return Failure('DATA_FOLDER_READ_ONLY', text, fix='Run: ' + better + from_stdin(arguments) if better else error.advice(),
                       next=[better] if better and not from_stdin(arguments) else ())
    if isinstance(error, scenario.UnreadableConfig):
        return Failure('CONFIG_UNREADABLE', text)
    if isinstance(error, scenario.ConfigError) or getattr(error, 'error_code', None) == 'CONFIG_INVALID':
        field, allowed = FIELD.match(text), getattr(error, 'allowed', None) or (re.search(' must be (.+)', text) or [None, None])[1]
        return Failure('CONFIG_INVALID', text, field=getattr(error, 'field', None) or field and field[1], allowed=allowed and clip(allowed))
    if isinstance(error, FileExistsError):
        return Failure('FILE_EXISTS', text)
    if isinstance(error, OSError) and error.errno in context.DISK_FULL:
        return Failure('DISK_LOW', text)
    if isinstance(error, KeyboardInterrupt):
        number = getattr(error, 'number', signal.SIGINT)
        return Failure('CANCELLED', f'Stopped by the signal {signal.Signals(number).name}.', exit=128 + number,
                       fix='Somebody stopped this command. Ask the user before you use it again.')
    code = getattr(error, 'error_code', None)
    if not code and not isinstance(error, (OSError, ValueError, KeyError)):
        return Failure('INTERNAL', f'{type(error).__name__}: {text}')
    if isinstance(error, KeyError):
        text = f'A file has no entry {text}'
    code = code or code_of(text)
    return Failure(code, text, **(memory(text) if code == 'MEMORY_LOW' else {}))


def wrong_option(parser, message, usual=argparse.ArgumentParser.error):
    """`ArgumentParser.error`: inside `parsed` only that thread gets the text, so nothing changes sys.stderr for the others and nobody has to wait."""
    said = getattr(READING, 'said', None)
    if said is None:
        usual(parser, message)
    parser.print_usage(said)
    said.write(f'{parser.prog}: error: {message}\n')
    raise SystemExit(2)


argparse.ArgumentParser.error = wrong_option


def parsed(parse, arguments):
    """The options of a command. A wrong option becomes a Failure instead of the usage text; --help still prints."""
    before, said = getattr(READING, 'said', None), io.StringIO()
    READING.said = said
    try:
        return parse(arguments)
    except SystemExit as stop:
        if not stop.code:
            raise
        cause = stop.__context__
        if isinstance(cause, scenario.ConfigError):
            raise failure(cause) from stop
        text = said.getvalue().strip()
        text = text.rpartition(': error: ')[2] or text
        if isinstance(cause, (OSError, UnicodeError)):
            raise Failure('CONFIG_UNREADABLE', text) from stop
        if type(cause) is ValueError:
            raise Failure('CONFIG_INVALID', text) from stop
        found = Failure('PRESET_UNKNOWN' if text.startswith('argument --preset: invalid choice') else 'USAGE', text)
        found.usage = said.getvalue().strip()
        raise found from stop
    finally:
        READING.said = before


def asked(parse, arguments):
    """The same without JSON: the exit code is the one that the reader of the options has chosen."""
    try:
        return parsed(parse, arguments)
    except Failure as error:
        if isinstance(error.__cause__, SystemExit):
            error.exit = error.__cause__.code
        raise


def did_you_mean(name, known, most=1, near=.8):
    close = get_close_matches(name, known, most, near)
    return close, 'Did you mean ' + ' or '.join(close) + '?' if close else ''


def in_short(error, arguments):
    """(what is wrong, what helps) with an option, for people. The reader of the options says it in its own words, after a list of all options that nobody can
    read; JSON has only those words."""
    usage, _, text = error.usage.rpartition(': error: ')
    name = usage.rpartition('\n')[2]
    if name == 'lattora run' or not name.startswith('lattora '):        # Many commands use the reader of `lattora run`.
        name = f'lattora {"run" if arguments[0].startswith("-") else arguments[0]}'
    helps, close, options = f'Run "{name} --help" for all options.', '', sorted(set(re.findall('--[a-z-]+', usage)))
    if text == 'argument --validate: expected one argument' and arguments[0] == 'validate' and arguments[1:]:       # The user has never written --validate.
        first = arguments[1].partition('=')[0]
        text, helps = (f'unrecognized arguments: {first}', helps) if first not in options else ('"lattora validate" needs the run before its options.', 'For example: lattora validate latest --replay')
    if found := re.match(r'argument (\S+): invalid choice: (.+?) \(choose from (.+)\)$', text):
        option, value, known = found[1], found[2].strip('\'"'), re.findall(r'[^\s,\'"]+', found[3])
        _, close = did_you_mean(value, known, 3)
        if option == '--preset':
            text, helps = f'No preset is called "{value}".', CODES['PRESET_UNKNOWN'].fix
        else:
            text, helps = f'{option} cannot be "{value}".' if option[0] == '-' else f'"{name}" does not know "{value}".', '' if close else f'Use one of these: {", ".join(known)}.'
    elif found := re.match('unrecognized arguments: (.+)$', text):
        first = next((word for word in found[1].split() if word[0] == '-'), found[1].split()[0]).partition('=')[0]
        text = f'"{name}" has no option {first}.' if first[0] == '-' else f'"{name}" does not know "{first}".'
        _, close = did_you_mean(first, options)
    elif found := re.match('the following arguments are required: (.+)$', text):
        text = f'"{name}" needs {", ".join(word if word[0] == "-" else word.replace("|", " or ") if "|" in word else word.upper() for word in found[1].split(", "))}.'
    elif found := re.match(r'argument (\S+): (.+)$', text):
        why = {'expected one argument': 'needs a value'}.get(found[2], found[2])
        text = found[1] + (' is ' if why.startswith('not ') else ' ' if why.startswith(('must ', 'needs ', 'cannot ')) else ': ') + why
    text = text[:1].upper() + text[1:]
    return text if text[-1:] in '.?!' else text + '.', ' '.join(filter(None, (close, helps)))


class Stopped(KeyboardInterrupt):
    """A signal that ends the command."""
    def __init__(self, number):
        super().__init__()
        self.number = number


@contextmanager
def one_answer():
    """Turn the signals that end a program into an exception, so a stopped command also prints its object. A runner that starts
    puts its own handling in place and gives this one back at its end. A signal that is ignored, as with nohup, stays ignored."""
    def stop(number, frame):
        ignore_signals()
        raise Stopped(number)
    before = {number: signal.signal(number, stop) for number in SIGNALS if signal.getsignal(number) != signal.SIG_IGN}
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


def ignore_signals():
    for number in SIGNALS:
        signal.signal(number, signal.SIG_IGN)


def show(answer, as_json):
    if answer.shown:        # From here on no signal can come between the answer and what depends on it.
        ignore_signals()
    if as_json:
        print_json({'kind': answer.kind, 'ok': True, 'data': answer.data, 'warnings': list(answer.warnings), 'next': list(answer.next)})
    else:
        say(answer.text.split('\n'), flush=bool(answer.shown))
    if answer.shown:
        if terminal.undelivered():
            print('Lattora: nobody was told where the run is, so it stops again.', file=sys.stderr)
        else:
            answer.shown()
    if not as_json:
        say([*answer.more, *('Warning: ' + text for text in answer.warnings)])
    return answer.exit


def say(lines, flush=False):
    if lines:
        print('\n'.join(map(shared.sanitize, lines)), flush=flush)


def show_failure(error, arguments, as_json):
    """Show any exception. With JSON there is always one object, even if the error itself cannot be described."""
    try:
        error = failure(error, arguments)
    except Exception as bug:
        error = Failure('INTERNAL', f'{type(error).__name__}, and {type(bug).__name__} while it was described')
    if as_json:
        try:
            print_json({'kind': 'error', 'ok': False, 'error': error.facts(), 'warnings': [], 'next': list(error.next)})
        except (TypeError, ValueError):     # A value that JSON cannot hold.
            error = Failure(error.code, error.message, fix=CODES[error.code].fix, exit=error.exit)
            print_json({'kind': 'error', 'ok': False, 'error': error.facts(), 'warnings': [], 'next': []})
    message, fix = in_short(error, arguments) if error.usage and not as_json else (error.message, error.fix)
    print('Lattora: ' + clip(message), file=sys.stderr)
    if not as_json:
        print('\n'.join(map(shared.sanitize, (*error.lines, fix))), file=sys.stderr)
    return error.exit


def print_json(frame):
    """One line of ASCII, because the bytes of a path need not be UTF-8. From here on no signal can add a second object."""
    text = json.dumps({'schema_version': SCHEMA_VERSION, **frame}, allow_nan=False)
    ignore_signals()
    print(text, flush=True)
