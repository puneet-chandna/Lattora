"""Execution paths and integrity for source checkouts and immutable distributions."""
from contextlib import contextmanager
from dataclasses import dataclass, field
import errno
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import sys
import tempfile
import threading
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = 'puneet-chandna/Lattora'
VERSION_PATTERN = r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)'
READ_ONLY = (errno.EROFS, errno.EACCES, errno.EPERM)
DISK_FULL = (errno.ENOSPC, errno.EDQUOT)
# Only the two messages that the system writes for a full disk. A folder can have any name, and a log can warn about anything, so nobody
# may decide from a phrase that somebody else wrote. Both processes of a run print them in the words of the system, not in their own.
DISK_FULL_TEXT = re.compile(r'No space left on device|Dis[ck] quota exceeded', re.IGNORECASE)
READING = threading.local()       # `said`: the text of the command whose options this thread reads now. The app reads options in several threads at once.


def given_run(text):
    """The run that a user names. With a separator it is a path; without one it can also be the name of a run in the library."""
    return Path(text).absolute() if os.sep in text else Path(text)


def option_errors():
    """Where an error of the options is written: into the answer of the command that reads them, otherwise to stderr."""
    return getattr(READING, 'said', None) or sys.stderr


class CodedError(ValueError):
    """An error with one of the codes of lattora_json, so that nobody has to guess it from the text."""
    def __init__(self, code, message):
        super().__init__(message)
        self.error_code = code


class NetworkError(ValueError):
    """GitHub could not be reached or did not send everything."""


def web(request, timeout):
    """Open an address. If the server answers with an error, its connection is closed at once: only the number and the text are of use."""
    import urllib.error     # Only few commands need the network.
    import urllib.request
    try: return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        if error.fp: error.close()
        raise


@contextmanager
def error_code(code):
    """Give this code to every error of a block or function that has none. A full disk is always just that."""
    try: yield
    except (OSError, ValueError, KeyError) as error:
        if not hasattr(error, 'error_code') and getattr(error, 'errno', None) not in DISK_FULL: error.error_code = code
        raise


def writable(path):
    """Can a file or folder be made in this folder, or where it would be made? Other problems are left to the caller."""
    path = Path(path).absolute()
    while not path.exists() and path != path.parent: path = path.parent
    try:
        # A real attempt: a sandbox can forbid what the permissions allow.
        with tempfile.TemporaryFile(dir=path): return True
    except OSError as error: return error.errno not in READ_ONLY


class ReadOnlyFolder(ValueError):
    """Results cannot be written to a folder; option and value would put them in the current folder instead.

    They must stay outside `evidence`, the run that is read.
    """
    def __init__(self, path, option='--output-dir', value='./lattora-results', evidence=None):
        super().__init__(f'Results cannot be written to {path}, because this folder is read-only here.')
        self.option, self.value, self.evidence = option, value, evidence

    def command(self, arguments):
        """The same command, with its results in the current folder. None if they cannot be there either."""
        here = Path.cwd().resolve()
        if not writable(here) or self.evidence and here.is_relative_to(self.evidence): return None
        end = arguments.index('--') if '--' in arguments else len(arguments)
        kept = []; skip = False
        for argument in arguments[:end]:
            if not skip and argument != self.option and not argument.startswith(self.option+'='): kept.append(argument)
            skip = not skip and argument == self.option
        launcher = 'lattora' if get_context().bundled else str(ROOT/'lattora.sh')
        return shlex.join([launcher,*kept,self.option,self.value,*arguments[end:]])

    def advice(self):
        return 'Run the command in a folder that can be written'+(' and is outside the experiment.' if self.evidence else '.')


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(VERSION_PATTERN, value):
        raise ValueError('Invalid stable version: '+str(value))
    return tuple(int(part) for part in value.split('.'))


def target_platform():
    machine = platform.machine().lower()
    arch = {'amd64':'x86_64','x86_64':'x86_64','arm64':'arm64','aarch64':'arm64'}.get(machine)
    if sys.platform == 'linux' and arch in ('x86_64','arm64'):
        if platform.libc_ver()[0] == 'musl' or Path('/etc/alpine-release').exists():
            raise ValueError('Unsupported Linux libc: Lattora requires glibc.')
        return 'linux-'+arch
    if sys.platform == 'darwin' and arch == 'arm64': return 'macos-arm64'
    raise ValueError(f'Unsupported platform: {sys.platform}/{machine}. Use Linux x86-64/ARM64 or Apple Silicon macOS.')


def regular(path):
    """The path of a file that will be opened. A pipe in its place would wait for ever, so it is an OSError. A missing file fails when it is opened."""
    if os.path.exists(path) and not os.path.isfile(path): raise OSError(f'Not a regular file: {path}')
    return path


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def unique_json(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError('Duplicate manifest key: '+key)
        result[key] = value
    return result


def load_json(path):
    try:
        if Path(path).stat().st_size > 16*1024**2: raise ValueError('Oversized manifest')
        value = json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=unique_json)
        if not isinstance(value, dict): raise ValueError('Expected a manifest object')
        return value
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f'Cannot read manifest {path}: {error}') from error


def verify_distribution(root, *, check_platform=True, progress=lambda done, total: None):
    root = Path(root).resolve()
    manifest = load_json(root/'distribution.json')
    if manifest.get('schema') != 1 or manifest.get('product') != 'lattora':
        raise ValueError('Unsupported Lattora distribution manifest')
    version_tuple(manifest.get('version'))
    if not re.fullmatch(r'[0-9a-f]{40}', str(manifest.get('source_revision'))):
        raise ValueError('Invalid distribution source revision')
    if type(manifest.get('source_dirty')) is not bool: raise ValueError('Missing source cleanliness')
    verification = manifest.get('verification', {})
    if verification.get('java') != 'PASS' or verification.get('python') != 'PASS':
        raise ValueError('Distribution has no passing release verification')
    if check_platform and manifest.get('platform') != target_platform():
        raise ValueError('Distribution platform does not match this machine')
    files = manifest.get('files')
    if not isinstance(files, dict) or not files: raise ValueError('Missing distribution file inventory')
    for number, (name, record) in enumerate(files.items(), 1):
        path = Path(name)
        if path.is_absolute() or '..' in path.parts or not path.parts or name == 'distribution.json':
            raise ValueError('Invalid distribution path: '+name)
        item = root/path
        if not item.resolve().is_relative_to(root): raise ValueError('Distribution path escapes installation: '+name)
        if not isinstance(record, dict): raise ValueError('Invalid inventory record: '+name)
        if 'symlink' in record:
            if not item.is_symlink() or os.readlink(item) != record['symlink'] or not item.exists():
                raise ValueError('Distribution link integrity failed: '+name)
        elif (not item.is_file() or item.is_symlink() or item.stat().st_size != record.get('size')
              or sha256(item) != record.get('sha256')):
            raise ValueError('Distribution integrity failed: '+name)
        progress(number, len(files))
    actual = {item.relative_to(root).as_posix() for item in root.rglob('*')
              if (item.is_file() or item.is_symlink()) and item != root/'distribution.json'}
    if actual != set(files): raise ValueError('Distribution file inventory is incomplete or has unexpected files')
    return manifest


def jar_provenance(jar):
    try:
        with zipfile.ZipFile(jar) as archive:
            text = archive.read('META-INF/MANIFEST.MF').decode('utf-8').replace('\r\n', '\n').replace('\n ', '')
    except (OSError, zipfile.BadZipFile, KeyError, UnicodeError) as error:
        raise ValueError('Cannot read engine provenance: '+str(error)) from error
    return dict(line.split(': ', 1) for line in text.splitlines() if ': ' in line)


_verified = {}


@dataclass
class ExecutionContext:
    root: Path = ROOT
    bundled: bool = False
    env: dict = field(default_factory=lambda: dict(os.environ))

    @property
    def data(self):
        home = Path(self.env.get('HOME') or Path.home())
        if not self.bundled: return self.root/'.cloudsim'
        if sys.platform == 'darwin': return home/'Library/Application Support/lattora'
        return Path(self.env.get('XDG_DATA_HOME') or home/'.local/share')/'lattora'

    @property
    def config(self):
        if not self.bundled: return self.root/'.cloudsim/settings.json'
        if sys.platform == 'darwin': return self.data/'settings.json'
        home = Path(self.env.get('HOME') or Path.home())
        return Path(self.env.get('XDG_CONFIG_HOME') or home/'.config')/'lattora/settings.json'

    @property
    def cache(self):
        if not self.bundled: return self.root/'.cloudsim'
        home = Path(self.env.get('HOME') or Path.home())
        if sys.platform == 'darwin': return home/'Library/Caches/lattora'
        return Path(self.env.get('XDG_CACHE_HOME') or home/'.cache')/'lattora'

    @property
    def results(self): return self.data/'results' if self.bundled else self.root/'results'
    @property
    def java(self): return self.root/'runtime/java/bin/java'
    @property
    def protocol(self): return self.root/'src/main/resources/protocol.properties'
    @property
    def version(self):
        if self.bundled: return load_json(self.root/'distribution.json')['version']
        return ET.parse(self.root/'pom.xml').findtext('{http://maven.apache.org/POM/4.0.0}version')

    @error_code('INSTALL_DAMAGED')
    def manifest(self):
        """The manifest, after one check of the whole application in this process."""
        if self.root not in _verified:
            _verified[self.root] = verify_distribution(self.root), sha256(self.root/'distribution.json')
        return _verified[self.root][0]

    def verify(self):
        """Needed before Java or a validator starts. It takes seconds, so commands that only read or plan skip it."""
        if self.bundled: self.manifest()

    def release_metadata(self):
        manifest = self.manifest()
        return {'source_revision':manifest['source_revision'], 'source_dirty':manifest['source_dirty'],
                'source_status':'Diagnostic local release; source verification is not publication acceptance' if manifest.get('diagnostic') else 'Release built from dirty source' if manifest['source_dirty'] else '',
                'distribution_diagnostic':bool(manifest.get('diagnostic')),
                'distribution_version':manifest['version'], 'distribution_platform':manifest['platform'],
                'distribution_manifest_sha256':_verified[self.root][1],
                'release_verification':manifest['verification'], 'tests':'NOT_RUN', 'build':'RELEASE_VERIFIED'}


def get_context(root=None):
    return ExecutionContext(Path(root or ROOT).resolve(), os.environ.get('LATTORA_BUNDLED') == '1')
