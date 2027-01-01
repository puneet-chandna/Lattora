"""User-scoped, serialized installation management. No experiment data is removed."""
from contextlib import contextmanager, ExitStack
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import uuid

import lattora_agent
from lattora_context import READ_ONLY, REPOSITORY, ExecutionContext, NetworkError, get_context, load_json, sha256, target_platform, verify_distribution, version_tuple, writable
from lattora_screen import Steps

RELEASE_URL = 'https://github.com/'+REPOSITORY+'/releases/download/'
LATEST_URL = 'https://github.com/'+REPOSITORY+'/releases/latest/download/release.json'
API_URL = 'https://api.github.com/repos/'+REPOSITORY+'/releases'


def install_root(env=None):
    env = os.environ if env is None else env
    return Path(env.get('HOME') or Path.home())/'.local/share/lattora'


def command_path(env=None):
    env = os.environ if env is None else env
    return Path(env.get('HOME') or Path.home())/'.local/bin/lattora'


def active_version(env=None):
    current = install_root(env)/'current'
    return current.resolve().name if current.exists() else None


def shim(base):
    return '#!/bin/sh\n# Managed by Lattora installer\nexec '+shlex.quote(str(base/'current/bin/lattora'))+' "$@"\n'


def _atomic_json(path, data):
    temporary = path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        temporary.touch()
        if path.exists(): temporary.chmod(stat.S_IMODE(path.stat().st_mode))          # First, because the file can be private.
        temporary.write_text(json.dumps(data, indent=2)+'\n', encoding='utf-8')
        os.replace(temporary, path)
    finally: temporary.unlink(missing_ok=True)


def _check_layout(base):
    if base.is_symlink() or (base/'versions').is_symlink() or (base/'activations').is_symlink():
        raise ValueError('Managed installation directories must not be symlinks.')
    current = base/'current'
    if current.exists() or current.is_symlink():
        if not current.is_symlink() or not current.resolve().is_relative_to((base/'versions').resolve()):
            raise ValueError('Unrelated current installation path; preserved.')


def _require_changeable(base):
    if not writable(base):
        raise ValueError('The installation cannot be changed from here, because this folder is read-only: '+str(base)
                         +'. Run the command where it can be written, for example outside the sandbox.')


def _open_lock(path):
    """The lock file. Where it cannot be written, a read-only stream can still hold the lock."""
    if path.is_symlink(): raise ValueError('Lock must not be a symlink: '+str(path))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        return path.open('a+b')
    except OSError as error:
        if error.errno not in READ_ONLY: raise
        return path.open('rb')


@contextmanager
def installation_lock(env=None, *, shared=False, base=None):
    base = base or install_root(env)
    if not shared: _require_changeable(base)
    try: stream = _open_lock(base.parent/'.lattora-install.lock')
    except FileNotFoundError as error:
        raise ValueError('The installation lock is missing and cannot be made here. Run "lattora doctor" once where '
                         +str(base.parent)+' can be written.') from error
    with stream:
        deadline = time.monotonic()+120
        while True:
            try:
                fcntl.flock(stream, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX)|fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline: raise ValueError('Another installation operation is busy; retry later.')
                time.sleep(.1)
        try:
            _check_layout(base)
            yield base
        finally: fcntl.flock(stream, fcntl.LOCK_UN)


@contextmanager
def session_lock(root, *, changing=False):
    """While this lasts, nobody removes the version in `root`. `changing` is for a command that changes the installation."""
    # The folder says where it is installed. HOME can be another one, as with sudo.
    root = Path(root).resolve(); base = root.parent.parent
    if root.parent.name != 'versions' or not (base/'activations').is_dir():
        yield
        return
    with ExitStack() as session, ExitStack() as installation:
        installation.enter_context(installation_lock(shared=True,base=base))
        try: fcntl.flock(session.enter_context(_open_lock(base/'sessions'/(root.name+'.lock'))), fcntl.LOCK_SH)
        except FileNotFoundError:           # Older installers made no session lock.
            if changing: raise ValueError('The installation cannot be changed from here, because this folder is read-only: '+str(base/'sessions')) from None
            session.enter_context(installation.pop_all())
        installation.close()
        # An update can remove the version between the start of a command and this lock.
        if not (root/'distribution.json').exists(): raise ValueError('An update removed Lattora '+root.name+' while this command started. Run it again.')
        yield


def health_check(root):
    env = dict(os.environ)
    env.pop('PYTHONHOME',None); env.pop('PYTHONPATH',None)
    result = subprocess.run([str(Path(root)/'bin/lattora'),'_health'], env=env,
                            capture_output=True, text=True, timeout=60)
    if result.returncode: raise ValueError('Installation health check failed: '+(result.stderr or result.stdout)[-4000:])


def _check_command(base, env):
    command = command_path(env)
    if command.exists() or command.is_symlink():
        if command.is_symlink() or not command.is_file() or command.read_text() != shim(base):
            raise ValueError('An unrelated lattora command already exists; it was preserved: '+str(command))
    return command


def configure_path(env=None):
    env = os.environ if env is None else env
    directory = command_path(env).parent
    if str(directory) in env.get('PATH','').split(os.pathsep): return None
    home = Path(env.get('HOME') or Path.home())
    shell = Path(env.get('SHELL','/bin/bash')).name
    if shell == 'fish':
        config = Path(env.get('XDG_CONFIG_HOME') or home/'.config')/'fish/conf.d/lattora-path.fish'
        block = '# >>> lattora PATH >>>\nfish_add_path '+shlex.quote(str(directory))+'\n# <<< lattora PATH <<<\n'
    else:
        if shell not in ('bash','zsh'): return None
        config = (Path(env.get('ZDOTDIR') or home)/'.zshrc') if shell == 'zsh' else home/('.bash_profile' if os.sys.platform == 'darwin' else '.bashrc')
        quoted = shlex.quote(str(directory))
        block = '# >>> lattora PATH >>>\ncase ":$PATH:" in\n  *:'+quoted+':*) ;;\n  *) export PATH='+quoted+':"$PATH" ;;\nesac\n# <<< lattora PATH <<<\n'
    if config.is_symlink(): raise ValueError('Shell configuration is a symlink; configure PATH manually: '+str(config))
    existing = config.read_text(encoding='utf-8') if config.exists() else ''
    if '# >>> lattora PATH >>>' in existing: return config
    config.parent.mkdir(parents=True, exist_ok=True)
    # Only the block is written, so what is there cannot be lost. The file can also be a mount.
    data = (('\n' if existing and not existing.endswith('\n') else '')+'\n'+block).encode()
    with config.open('ab',buffering=0) as stream:
        size = stream.tell(); written = 0
        try:
            while written < len(data): written += stream.write(data[written:])
        except BaseException:       # Not if another program has written here too.
            if os.fstat(stream.fileno()).st_size == size+written: stream.truncate(size)
            raise
    return config


def _active_state(base):
    current = base/'current'
    if not current.exists(): return {}
    target = Path(os.readlink(current))
    # Version and rollback history belong to one immutable activation record.
    if (target.is_absolute() or len(target.parts) != 3 or target.parts[0] != 'activations'
            or not re.fullmatch(r'[a-f0-9]{32}',target.parts[1]) or target.parts[2] != 'release'):
        raise ValueError('Missing managed activation metadata; reinstall from a trusted archive.')
    record = base/target.parent/'state.json'
    if not _regular(record): raise ValueError('Invalid activation state path')
    state = load_json(record)
    version_tuple(state.get('current'))
    if state.get('previous') is not None: version_tuple(state['previous'])
    if state.get('schema') != 1 or state['current'] != current.resolve().name:
        raise ValueError('Activation metadata does not match active version')
    return state


def _activate(base, version, previous, env):
    command = _check_command(base, env)
    directory = base/'activations'; directory.mkdir(parents=True,exist_ok=True)
    activation = directory/uuid.uuid4().hex; activation.mkdir(mode=0o700)
    _atomic_json(activation/'state.json', {'schema':1,'current':version,'previous':previous})
    (activation/'release').symlink_to('../../versions/'+version)
    current = base/'current'
    target = 'activations/'+activation.name+'/release'
    link = base/('.current-'+uuid.uuid4().hex); link.symlink_to(target)
    temporary = command.with_name('.lattora-'+uuid.uuid4().hex)
    made = None
    try:
        if not command.exists():        # Before the switch, so an active version always has its command.
            command.parent.mkdir(parents=True,exist_ok=True)
            temporary.write_text(shim(base),encoding='utf-8'); temporary.chmod(0o755)
            made = temporary.stat().st_ino
            try: os.link(temporary,command)         # Never over a file that somebody puts there now.
            except FileExistsError: _check_command(base,env)
            except OSError:         # No hard links here.
                with command.open('x',encoding='utf-8') as stream:
                    made = os.fstat(stream.fileno()).st_ino
                    os.fchmod(stream.fileno(),0o755); stream.write(shim(base))
        # One pointer commits version and its already-complete rollback history.
        os.replace(link,current)
    finally:
        switched = current.is_symlink() and os.readlink(current) == target
        if not switched and command.exists() and command.stat().st_ino == made: command.unlink()
        link.unlink(missing_ok=True); temporary.unlink(missing_ok=True)


def _install_locked(staged, base, env, health, modify_path, steps=Steps(), move=False):
    """(The folder of the version, the shell configuration with its PATH or None.)
    `move` takes the staged folder instead of copying it, which is most of the time on a slow disk."""
    steps.begin('check')
    manifest = verify_distribution(staged,progress=steps.part('Checking'))
    steps.begin('install')
    version = manifest['version']
    _check_command(base, env)
    versions = base/'versions'; versions.mkdir(parents=True, exist_ok=True)
    destination = versions/version
    old = (base/'current').resolve().name if (base/'current').exists() else None
    state = _active_state(base)
    if destination.exists():
        if destination.is_symlink() or verify_distribution(destination,progress=steps.part('Checking')) != manifest:
            raise ValueError('Existing version differs or is damaged; preserved: '+str(destination))
        steps.part('Testing the new version'); health(destination)
    else:
        with tempfile.TemporaryDirectory(prefix='.staging-',dir=versions) as temporary:
            payload = Path(temporary)/'bundle'
            if move: shutil.move(staged,payload)
            else: _copy(staged,payload,len(manifest['files']),steps.part('Installing',0,.7))
            verify_distribution(payload,progress=steps.part('Installing',0 if move else .7))
            steps.part('Testing the new version'); health(payload)
            payload.rename(destination)
    steps.begin('switch')
    # A later session may run where this file can be read but not created.
    _open_lock(base/'sessions'/(version+'.lock')).close()
    # PATH preparation happens before activation so failure does not switch versions.
    config = configure_path(env) if modify_path else None
    _activate(base,version,old if old != version else state.get('previous'),env)
    steps.changed(version)
    return destination, config


def _copy(source, target, total, progress):
    done = 0
    def copy(one, other):
        nonlocal done
        shutil.copy2(one,other); done += 1; progress(done,total)
    try: shutil.copytree(source,target,symlinks=True,copy_function=copy)
    except shutil.Error as error:       # It lists every file, thousands on a full disk.
        raise ValueError(f'The application could not be copied: {error.args[0][0][2]}') from error


def install_staged(staged, *, env=None, health=health_check, modify_path=True, steps=Steps()):
    env = dict(os.environ) if env is None else dict(env)
    with installation_lock(env) as base:
        return _install_locked(Path(staged),base,env,health,modify_path,steps)


def extract_bundle(archive, destination, progress=lambda done, total: None):
    destination = Path(destination); destination.mkdir(parents=True, exist_ok=True)
    size = os.path.getsize(archive)
    with open(archive,'rb') as raw, tarfile.open(fileobj=raw,mode='r:gz') as stream:
        def members():
            for member in stream: progress(raw.tell(),size); yield member
        stream.extractall(destination, members(), filter='data')
    roots = list(destination.iterdir())
    if len(roots) != 1 or not roots[0].is_dir() or roots[0].is_symlink():
        raise ValueError('Unexpected distribution archive layout')
    return roots[0]


def fetch_json(url):
    request = urllib.request.Request(url, headers={'Accept':'application/vnd.github+json','User-Agent':'lattora'})
    try:
        with urllib.request.urlopen(request,timeout=30) as response:
            data = response.read(4*1024**2+1)
        if len(data) > 4*1024**2: raise ValueError('Release metadata exceeded size limit')
        return json.loads(data)
    except (OSError, http.client.HTTPException) as error:
        raise NetworkError('Cannot fetch release metadata: '+str(error)) from error
    except ValueError as error: raise ValueError('Cannot fetch release metadata: '+str(error)) from error


def _releases(version, fetch):
    """The releases as GitHub lists them. Its list allows only some requests per hour for everybody behind one address, such as an office;
    its downloads have no such limit. They name the same newest release, only without what is new in it."""
    try: return [fetch(API_URL+'/tags/v'+version)] if version else fetch(API_URL+'?per_page=100')
    except NetworkError as error:
        if getattr(error.__cause__,'code',None) not in (403,429): raise
    if not version:
        newest = fetch(LATEST_URL); version = newest.get('version') if isinstance(newest,dict) else None
    return [{'tag_name':f'v{version}','assets':[{'name':'release.json'}]}]


def discover_release(version=None, *, fetch=None):
    fetch = fetch or fetch_json
    if version: version_tuple(version.removeprefix('v')); version = version.removeprefix('v')
    releases = _releases(version,fetch)
    if not isinstance(releases, list): raise ValueError('Invalid release listing')
    candidates = []; notes = {}
    for release in releases:
        if not isinstance(release,dict) or release.get('draft') or release.get('prerelease'): continue
        tag = release.get('tag_name','')
        try: parsed = version_tuple(tag.removeprefix('v'))
        except ValueError: continue
        if not any(a.get('name') == 'release.json' for a in release.get('assets',[]) if isinstance(a,dict)): continue
        candidates.append((parsed,tag)); notes[parsed] = str(release.get('body') or '')
    platform = target_platform()
    for _, tag in sorted(candidates,reverse=True):
        manifest = fetch(RELEASE_URL+tag+'/release.json')
        if (not isinstance(manifest,dict) or manifest.get('schema') != 1 or manifest.get('product') != 'lattora'
                or manifest.get('version') != tag.removeprefix('v')):
            raise ValueError('Unsupported release manifest')
        asset = manifest.get('assets',{}).get(platform)
        if asset is None: continue
        expected = 'lattora-'+manifest['version']+'-'+platform+'.tar.gz'
        if (not isinstance(asset,dict) or asset.get('name') != expected
                or not re.fullmatch(r'[0-9a-f]{64}',str(asset.get('sha256')))
                or type(asset.get('size')) is not int or not 0 < asset['size'] <= 1024**3):
            raise ValueError('Invalid release asset')
        manifest['notes'] = [('.'.join(map(str,parsed)),notes[parsed]) for parsed in sorted(notes,reverse=True)]
        return manifest, asset
    raise ValueError('No stable Lattora release is available for '+platform)


def _received(url):
    """The pieces of a download. Only its own errors are errors of the network, not those of the file they go to."""
    try:
        with urllib.request.urlopen(url,timeout=30) as response:
            while chunk := response.read(64*1024): yield chunk
    except (OSError, http.client.HTTPException) as error: raise NetworkError('Release download failed: '+str(error)) from error


def download(url, destination, asset, progress=lambda done, total: None):
    digest = hashlib.sha256(); received = 0
    try:
        with Path(destination).open('xb') as output:
            for chunk in _received(url):
                received += len(chunk)
                if received > asset['size']: raise ValueError('Release download exceeded its declared size')
                digest.update(chunk); output.write(chunk); progress(received,asset['size'])
    except OSError as error: raise ValueError('The download could not be saved: '+str(error)) from error
    if received < asset['size']:        # A cut connection is not an error of read().
        raise NetworkError(f'The download stopped after {received/1e6:.0f} of {asset["size"]/1e6:.0f} MB.')
    if digest.hexdigest() != asset['sha256']: raise ValueError('Release download checksum/size mismatch')


def update(version=None, *, check=False, env=None, steps=Steps()):
    env = dict(os.environ) if env is None else dict(env)
    if version: version_tuple(version.removeprefix('v'))
    if not check: _require_changeable(install_root(env))
    steps.begin('find'); steps.part('Looking for a new version')
    manifest, asset = discover_release(version)
    with installation_lock(env, shared=check) as base:
        if not (base/'current').exists(): raise ValueError('No managed installation; use the installer first.')
        current = load_json((base/'current').resolve()/'distribution.json')['version']
        change = not check and current != manifest['version'] and (version is not None or version_tuple(manifest['version']) > version_tuple(current))
        steps.found(current,manifest['version'],manifest.get('notes',()),change)
        steps.say(f'Installed: {current}; available: {manifest["version"]}')
        if not check:       # Only a killed update or installation leaves these, and the lock says that no other one works.
            for old in (*base.glob('.download-*'),*(base/'versions').glob('.staging-*')): shutil.rmtree(old,ignore_errors=True)
        if not change: return current
        with tempfile.TemporaryDirectory(prefix='.download-',dir=base) as temporary:
            archive = Path(temporary)/'bundle.tar.gz'
            steps.begin('download'); steps.say(f'Downloading {asset["size"]/1e6:.0f} MB ...')
            download(RELEASE_URL+'v'+manifest['version']+'/'+asset['name'],archive,asset,steps.part('Downloading'))
            steps.begin('unpack'); steps.say('Checking and installing it ...')
            staged = extract_bundle(archive,Path(temporary)/'extracted',steps.part('Unpacking'))
            # The installation below checks every file.
            if load_json(staged/'distribution.json').get('version') != manifest['version']: raise ValueError('Downloaded distribution version mismatch')
            destination, _ = _install_locked(staged,base,env,health_check,False,steps,move=True)
            steps.say('Installed Lattora '+destination.name+'. New commands use this version; running sessions keep theirs.')
            return destination.name


def rollback(*, env=None, health=health_check, steps=Steps()):
    env = dict(os.environ) if env is None else dict(env)
    with installation_lock(env) as base:
        state = _active_state(base)
        previous = state.get('previous')
        if not previous: raise ValueError('No previously active version is available.')
        version_tuple(previous)
        destination = base/'versions'/previous
        current = (base/'current').resolve().name
        steps.found(current,previous); steps.begin('check')
        verify_distribution(destination,progress=steps.part('Checking'))
        steps.begin('test'); steps.part('Testing it'); health(destination)
        steps.begin('switch'); _activate(base,previous,current,env); steps.changed(previous)
        return previous


def remove_old_versions(*, env=None, say=print):
    """Keep the active version, the one before it and every version that still works. Only a folder that was active here
    and has exactly the files that Lattora installed is removed, and nothing if there is no good version to go back to.
    A problem here is never an error, and neither is Ctrl+C."""
    env = dict(os.environ) if env is None else dict(env)
    removed = []; working = []; changed = []; left = []; freed = 0; stopped = False
    try:
        with installation_lock(env) as base:
            state = _active_state(base); versions = base/'versions'
            if not state: return
            old = [folder for folder in sorted(versions/name for name in _once_active(base)-{state['current'],state.get('previous')})
                   if folder.is_dir() and not folder.is_symlink()]
            if not old: return
            # Every byte of this one counts, because after this there may be no other way back.
            try: good = (state.get('previous') not in (None,state['current']) and _regular(versions/state['previous']/'distribution.json')
                        and verify_distribution(versions/state['previous'])['version'] == state['previous'])
            except (OSError,ValueError,KeyError,TypeError,AttributeError): good = False
            if not good:
                say('Old versions stay, because the version for "lattora rollback" is missing or not as it was installed.'); return
            for folder in old:
                with _open_lock(base/'sessions'/(folder.name+'.lock')) as lock:
                    try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    except BlockingIOError: working.append(folder.name); continue
                    if not _as_installed(folder): changed.append(str(folder)); continue
                    # Under this name the next update removes the rest, and half a version never looks like a whole one.
                    place = folder
                    try:
                        size = sum(path.lstat().st_blocks*512 for path in folder.rglob('*'))
                        place = folder.rename(versions/('.staging-'+uuid.uuid4().hex)); shutil.rmtree(place)
                        removed.append(folder.name); freed += size
                    except OSError: left.append(str(place))
    except (OSError,ValueError): pass
    except KeyboardInterrupt: stopped = True
    if removed:
        space = f'{freed/1e9:.1f} GB' if freed >= 1e9 else f'{freed/1e6:.0f} MB'
        say(('Removed the old version ' if len(removed) == 1 else 'Removed the old versions ')+_listed(removed)+f'. {space} are free again.')
    if working: say(f'Kept {_listed(working)}, because {"it is" if len(working) == 1 else "they are"} still in use. A later update removes {"it" if len(working) == 1 else "them"}.')
    for path in changed: say('This old version stays, because its files are not as they were installed: '+path)
    if stopped: say('Stopped before all old versions were removed. The next update goes on with it.')
    for path in left: say('This old version could not be removed completely: '+path)


def _regular(path): return path.is_file() and not path.is_symlink()         # To open a pipe could wait forever.


def _as_installed(folder):
    """If this version has all of its files and no other ones. Of the few large files only the size counts, so this is quick."""
    def fail(error): raise error        # A folder that cannot be read can hold anything.
    try:
        if not _regular(folder/'distribution.json'): return False
        manifest = load_json(folder/'distribution.json'); files = manifest['files']; found = set()
        if (manifest['product'],manifest['version']) != ('lattora',folder.name): return False
        for place, folders, names in os.walk(folder,onerror=fail):
            for path in (Path(place)/name for name in (*folders,*names)):
                if path.is_dir() and not path.is_symlink() or path == folder/'distribution.json': continue
                name = path.relative_to(folder).as_posix(); record = files[name]; found.add(name)
                if 'symlink' in record: same = path.is_symlink() and os.readlink(path) == record['symlink']
                else: same = (path.is_file() and not path.is_symlink() and path.stat().st_size == record['size']
                              and (record['size'] > 1e6 or sha256(path) == record['sha256']))
                if not same: return False
        return found == set(files)
    except (OSError,ValueError,KeyError,TypeError,AttributeError): return False


def _once_active(base):
    """The versions that the records of all activations name."""
    names = set()
    for record in (base/'activations').glob('*/state.json'):
        try:
            if not _regular(record): continue
            state = load_json(record)
            for name in filter(None,(state['current'],state.get('previous'))): version_tuple(name); names.add(name)
        except (OSError,ValueError,KeyError,TypeError,AttributeError): continue
    return names


def _listed(names): return ' and '.join(filter(None,(', '.join(names[:-1]),names[-1])))


def follow_version(*, env=None, say=None):
    """After a change of the active version, make the skill for AI agents fit it. A problem with the skill is never an error."""
    env = dict(os.environ) if env is None else dict(env)
    root = (install_root(env)/'current').resolve()
    if not (root/'scripts/lattora_agent.py').is_file():      # This version has no guide that the skill could name.
        lines = lattora_agent.withdraw(ExecutionContext(root,True,env))
    else:
        try:
            result = subprocess.run([str(root/'bin/lattora'),'_skill'],env=env,capture_output=True,text=True,timeout=60)
            lines = result.stdout.splitlines() if result.returncode == 0 else []
        except (OSError,subprocess.SubprocessError): lines = []
    for line in lines: (say or print)(line)


def uninstall(*, env=None):
    env = dict(os.environ) if env is None else dict(env)
    with installation_lock(env) as base, ExitStack() as stack:
        command = _check_command(base,env)
        for lock in (base/'sessions').glob('*.lock'):
            if lock.is_symlink(): raise ValueError('Invalid session lock')
            stream = stack.enter_context(lock.open('a+b'))
            try: fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: raise ValueError('Lattora is running; close its sessions before uninstalling.')
        command.unlink(missing_ok=True)
        (base/'current').unlink(missing_ok=True)
        if (base/'activations').exists(): shutil.rmtree(base/'activations')
        if (base/'versions').exists(): shutil.rmtree(base/'versions')
        for line in lattora_agent.withdraw(ExecutionContext(base,True,env)): print(line)
        print('Lattora uninstalled. Experiments, configuration and PATH setup were retained.')
