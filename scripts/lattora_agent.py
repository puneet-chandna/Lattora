"""What an AI agent reads about Lattora: the guide, and a short skill file for Claude Code and Codex.

The installed app writes the skill by itself. It never touches a file that it did not write or that somebody changed, and
`lattora agent remove` is remembered. Behind a symbolic link it writes only after `lattora agent install`. The app works without the skill, so automatic work is silent
about every problem of the file system.
"""
from contextlib import contextmanager
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import uuid

GUIDE = Path(__file__).with_name('agent_guide.md')
SKILL = Path(__file__).with_name('agent_skill.md')
NAME = 'lattora-vm-placement'
OPT_OUT = 'LATTORA_NO_AGENT_SKILL'
# `files`: the hash of the text that was written last to a path, and none if the user deleted the file. While a file is replaced,
# it has the old and the new one. `linked`: the paths behind a link that the user asked for.
EMPTY = {'schema': 1, 'enabled': True, 'files': {}, 'linked': [], 'told': {}}


def places(env):
    """{agent: its skill file}, for the agents that have a folder on this computer."""
    home = Path(env.get('HOME') or Path.home())
    chosen = lambda name, default: Path(env[name]) if Path(env.get(name) or '.').is_absolute() else home/default
    claude, codex = chosen('CLAUDE_CONFIG_DIR', '.claude'), chosen('CODEX_HOME', '.codex')
    found = {}
    if claude.is_dir():
        found['Claude Code'] = claude/'skills'/NAME/'SKILL.md'
    if codex.is_dir() or (home/'.agents').is_dir():     # Codex reads user skills here, wherever CODEX_HOME is.
        found['Codex'] = home/'.agents/skills'/NAME/'SKILL.md'
    return found


@contextmanager
def state(ctx):
    """What Lattora wrote and what the user chose. Changes are kept only by save()."""
    folder = ctx.config.parent
    folder.mkdir(parents=True, exist_ok=True)
    lock = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield load(ctx)
    finally:
        os.close(lock)


def state_file(ctx):
    return ctx.config.parent/'agent-skills.json'


def load(ctx):
    """An unreadable state is None: then nobody knows what the user chose."""
    try:
        found = json.loads(state_file(ctx).read_text(encoding='utf-8'))
        return found if found['schema'] == 1 and all(type(found[key]) is type(value) for key, value in EMPTY.items()) else None
    except FileNotFoundError:
        return copy.deepcopy(EMPTY)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save(ctx, found):
    replace(state_file(ctx), json.dumps(found, indent=2).encode() + b'\n')


def replace(path, content, check=lambda: True):
    """Write a whole file at once, if `check` still allows it when only the last step is left."""
    temporary = path.with_name('.' + path.name + '.' + uuid.uuid4().hex)
    try:
        temporary.write_bytes(content)
        if check():
            os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def link(path, follow=False):
    """The first symbolic link from the agent's folder down to the file. `follow`: only the skill's own folder and file count."""
    return next((part for part in (*(() if follow else (path.parents[2], path.parents[1])), path.parent, path) if part.is_symlink()), None)


def digest(content):
    return hashlib.sha256(content).hexdigest()


def look(path, files, follow):
    """(`missing`, `ours` or `kept`, why it is kept). Ours is the last text written to this file, also by another path, because links can join two."""
    linked = link(path, follow)
    if linked:
        return 'kept', f'The skill file was not touched, because {linked} is a symbolic link: {path}' + (
            '' if link(path, follow=True) else '. To write it there, run: lattora agent install')
    if not path.exists():
        return 'missing', None
    if path.is_file() and digest(path.read_bytes()) in {known for name, texts in files.items() if Path(name).resolve() == path.resolve() for known in texts}:
        return 'ours', None
    return 'kept', f'This skill file was changed or is not from Lattora, so it was not touched: {path}'


def write(ctx, found, path, content, follow, before):
    """Write the skill, unless the file changed since the look that gave `before`. Return (kept | deleted, why) then, else None.

    The new hash is recorded before the file: a stopped command never leaves a file that nobody knows.
    """
    folder, old, late = path.parent, found['files'].get(str(path), []), []
    new = not folder.exists()

    def check():
        found['files'][str(path)] = [*old, digest(content)]
        save(ctx, found)
        now, why = look(path, found['files'], follow)
        if now not in ('ours', before):
            late.append(('deleted' if now == 'missing' else now, why))
        return not late
    folder.mkdir(parents=True, exist_ok=True)
    try:
        replace(path, content, check)
    except OSError:
        if new:
            folder.rmdir()
        raise
    found['files'][str(path)] = [digest(content)] if not late else old if late[0][0] == 'kept' else []
    save(ctx, found)
    if late and not any(folder.iterdir()):
        folder.rmdir()
    return late[0] if late else None


def install(ctx, *, asked, active=lambda: True):
    """Write the skill of this version. Return [(agent, path, added | updated | current | kept | deleted | failed, why it is kept or failed)].

    Not `asked`: only if the user did not remove it, a file that the user deleted stays deleted, and links are not followed.
    `active` says if this is still the active version. The answer counts until the state is free again: an installer changes
    the active version first and the skill afterwards.
    """
    content, done = SKILL.read_bytes(), []
    with state(ctx) as found:
        if not active():
            return []
        if asked:
            found = {**(found or copy.deepcopy(EMPTY)), 'enabled': True, 'told': {}}
            save(ctx, found)
        elif not found or not found['enabled']:
            return []
        for agent, path in places(ctx.env).items():
            name = str(path)
            follow = asked or name in found['linked']
            now, why = look(path, found['files'], follow)
            if asked and now != 'kept' and link(path) and name not in found['linked']:
                found['linked'].append(name)
            before = now
            try:
                if now == 'missing':
                    now = 'deleted' if not asked and name in found['files'] else 'added'
                elif now == 'ours':
                    now = 'current' if path.read_bytes() == content else 'updated'
                if now in ('added', 'updated'):
                    now, why = write(ctx, found, path, content, follow, before) or (now, None)
            except OSError as error:        # The other agent can still get its file.
                linked = link(path)
                now, why = 'failed', f'The skill file could not be written: {path}: ' + (
                    f'{linked} is a link to a folder that does not exist.' if linked and not linked.exists() else f'{error.strerror}.')
            if now == 'current' and (asked or found['files'].get(name) != [digest(content)]):
                found['files'][name] = [digest(content)]
                save(ctx, found)
            done.append((agent, path, now, why))
    return done


def remove(ctx, *, remember):
    """Delete the unchanged files that Lattora wrote. Return [(path, removed | kept, why)]. `remember` that the user wants none.

    A file that the user deleted is remembered either way, so it does not come back with a later version.
    """
    done = []
    with state(ctx) as found:
        found = found or EMPTY
        # All looks come first, because links can join two places.
        looks = [(path, *look(path, found['files'], follow=True)) for path in map(Path, found['files'])]
        removed, deleted = set(), {}
        for path, now, why in looks:
            if now == 'ours' and path.resolve() not in removed:
                now, why = look(path, found['files'], follow=True)
                if now == 'ours':
                    removed.add(path.resolve())
                    path.unlink()
                    if not any(path.parent.iterdir()):
                        path.parent.rmdir()
                    now = 'removed'
            if now in ('removed', 'kept'):
                done.append((path, now, why))
            elif now == 'missing':
                deleted[str(path)] = []
        save(ctx, {**EMPTY, 'enabled': found['enabled'] and not remember, 'files': deleted,
                   'linked': [] if remember else found['linked']})
    return done


def refresh(ctx, active=lambda: True):
    """Keep the skill of the active version up to date. Return lines for the user, each said only once. Never an error."""
    try:
        if ctx.env.get(OPT_OUT) or not places(ctx.env):
            return []
        done = install(ctx, asked=False, active=active)
        added = [agent for agent, _, now, _ in done if now == 'added']
        lines = [f'Added the skill "{NAME}" for ' + ' and '.join(added) + '. Remove it with: lattora agent remove'] if added else []
        news = {str(path): why for _, path, now, why in done if now == 'kept'}
        if news != load(ctx)['told']:
            with state(ctx) as found:
                lines += [line for path, line in news.items() if found['told'].get(path) != line]
                save(ctx, {**found, 'told': news})
        return lines
    except Exception:       # The command that the user asked for must work whatever is wrong here.
        return []


def after_install(ctx, active=lambda: True):
    """For an installer that starts the version it has just activated. The opt-out counts for all later commands too."""
    try:
        if ctx.env.get(OPT_OUT):
            remove(ctx, remember=True)
    except OSError:
        pass
    return refresh(ctx, active)


def withdraw(ctx):
    """Take the skill away with the app, or for a version without `lattora agent`. The choice of the user stays."""
    try:
        return [why or f'Removed: {path}' for path, _, why in remove(ctx, remember=False)] if state_file(ctx).exists() else []
    except OSError as error:
        return [f'The skill for AI agents could not be removed: {error}']
