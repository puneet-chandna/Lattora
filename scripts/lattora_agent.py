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
# `files`: the hashes of every text that was written to a path. `linked`: the paths behind a link that the user asked for.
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


def replace(path, content, before=None):
    """Write a whole file at once. `before` runs when only the last step is left."""
    temporary = path.with_name('.' + path.name + '.' + uuid.uuid4().hex)
    try:
        temporary.write_bytes(content)
        if before:
            before()
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def link(path, follow=False):
    """The first symbolic link from the agent's folder down to the file. `follow`: only the skill's own folder and file count."""
    return next((part for part in (*(() if follow else (path.parents[2], path.parents[1])), path.parent, path) if part.is_symlink()), None)


def digest(content):
    return hashlib.sha256(content).hexdigest()


def look(path, files, follow):
    """(`missing`, `ours` or `kept`, why it is kept). A text that Lattora wrote to any place is ours: links can join two places."""
    linked = link(path, follow)
    if linked:
        return 'kept', f'The skill file was not touched, because {linked} is a symbolic link: {path}' + (
            '' if link(path, follow=True) else '. To write it there, run: lattora agent install')
    if not path.exists():
        return 'missing', None
    if path.is_file() and any(digest(path.read_bytes()) in known for known in files.values()):
        return 'ours', None
    return 'kept', f'This skill file was changed or is not from Lattora, so it was not touched: {path}'


def write(ctx, found, path, content):
    """Record the file first: a stopped command may forget to write it, but never leaves a file that nobody knows."""
    folder = path.parent
    new = not folder.exists()
    folder.mkdir(parents=True, exist_ok=True)
    known = found['files'].setdefault(str(path), [])
    if digest(content) not in known:
        known.append(digest(content))
    try:
        replace(path, content, lambda: save(ctx, found))
    except OSError:
        if new:
            folder.rmdir()
        raise


def install(ctx, *, asked):
    """Write the skill of this version. Return [(agent, path, added | updated | current | kept | deleted, why it is kept)].

    Not `asked`: only if the user did not remove it, a file that the user deleted stays deleted, and links are not followed.
    """
    content, done = SKILL.read_bytes(), []
    with state(ctx) as found:
        if asked:
            found = {**(found or copy.deepcopy(EMPTY)), 'enabled': True, 'told': {}}
            save(ctx, found)
        elif not found or not found['enabled']:
            return []
        for agent, path in places(ctx.env).items():
            now, why = look(path, found['files'], follow=asked or str(path) in found['linked'])
            if asked and now != 'kept' and link(path) and str(path) not in found['linked']:
                found['linked'].append(str(path))
                found['files'].setdefault(str(path), [])
                save(ctx, found)
            if now == 'missing':
                now = 'deleted' if not asked and str(path) in found['files'] else 'added'
            elif now == 'ours':
                now = 'current' if path.read_bytes() == content else 'updated'
            if now in ('added', 'updated'):
                write(ctx, found, path, content)
            done.append((agent, path, now, why))
    return done


def remove(ctx, *, remember):
    """Delete the unchanged files that Lattora wrote. Return [(path, removed | kept, why)]. `remember` that the user wants none."""
    done = []
    with state(ctx) as found:
        found = found or EMPTY
        for path in map(Path, found['files']):
            now, why = look(path, found['files'], follow=True)
            if now == 'ours':
                path.unlink()
                if not any(path.parent.iterdir()):
                    path.parent.rmdir()
                now = 'removed'
            if now != 'missing':
                done.append((path, now, why))
        save(ctx, {**EMPTY, 'enabled': found['enabled'] and not remember})
    return done


def refresh(ctx):
    """Keep the skill of the active version up to date. Return lines for the user, each said only once. Never an error."""
    try:
        if ctx.env.get(OPT_OUT) or not places(ctx.env):
            return []
        done = install(ctx, asked=False)
        added = [agent for agent, _, now, _ in done if now == 'added']
        lines = [f'Added the skill "{NAME}" for ' + ' and '.join(added) + '. Remove it with: lattora agent remove'] if added else []
        news = {str(path): why for _, path, now, why in done if now == 'kept'}
        if news != load(ctx)['told']:
            with state(ctx) as found:
                lines += [line for path, line in news.items() if found['told'].get(path) != line]
                save(ctx, {**found, 'told': news})
        return lines
    except (OSError, ValueError, KeyError, TypeError):
        return []


def after_install(ctx):
    """For an installer that starts the version it has just activated. The opt-out counts for all later commands too."""
    try:
        if ctx.env.get(OPT_OUT):
            remove(ctx, remember=True)
    except OSError:
        pass
    return refresh(ctx)


def withdraw(ctx):
    """Take the skill away with the app, or for a version without `lattora agent`. The choice of the user stays."""
    try:
        return [why or f'Removed: {path}' for path, _, why in remove(ctx, remember=False)] if state_file(ctx).exists() else []
    except OSError as error:
        return [f'The skill for AI agents could not be removed: {error}']
