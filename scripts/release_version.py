#!/usr/bin/env python3
"""The project version: change it everywhere at once, check it, and print its release notes (stdlib only).

Usage: python3 scripts/release_version.py set 2.3.0 [--date 2026-12-30]
       python3 scripts/release_version.py check
       python3 scripts/release_version.py notes

pom.xml decides the version. `set` also changes every place that repeats it. CHANGELOG.md is written by hand.
"""
import argparse
from datetime import date
from pathlib import Path
import re
import sys

from lattora_context import REPOSITORY, ROOT, VERSION_PATTERN, version_tuple

# File, then the text around the version, with how often it occurs.
PLACES = [
    ('pom.xml', r'(?m)^(    <version>)VERSION(</version>)$', 1),
    ('CITATION.cff', r'(?m)^(version: )VERSION()$', 1),
    ('README.md', r'(?m)^(  )VERSION( · Linux)', 1),
    ('SOURCES.md', r'(lattora-)VERSION(-sources\.tar\.gz)', 1),
    ('SOURCES.md', r'(\[v)VERSION(\])', 1),
    ('SOURCES.md', r'(/tree/v)VERSION(\))', 1),
    ('SOURCES.md', r'(--branch v)VERSION( )', 1),
    ('DISTRIBUTION.md', r'(lattora-)VERSION(-linux-x86_64)', 1),
    ('DISTRIBUTION.md', r'(--version )VERSION()$', 1),
    ('src/test/java/org/puneet/cloudsimplus/hiippo/PackagedCliIT.java', r'(target/lattora-)VERSION(\.jar)', 1),
]


def matches(root, file, pattern, count):
    text = (root/file).read_text(encoding='utf-8')
    pattern = re.compile(pattern.replace('VERSION', f'({VERSION_PATTERN})'), re.MULTILINE)
    found = [match.group(2) for match in pattern.finditer(text)]
    if len(found) != count: raise ValueError(f'{file}: expected {count} of {pattern.pattern}, found {len(found)}')
    return text, pattern, found


def set_version(root, version, day):
    """Change every place, or nothing if one of them is not as expected."""
    version_tuple(version)
    texts = {}
    for file, pattern, count in PLACES:
        _, compiled, _ = matches(root, file, pattern, count)
        texts[file] = compiled.sub(lambda match: match.group(1)+version+match.group(3), texts.get(file) or
                                   (root/file).read_text(encoding='utf-8'))
    texts['CITATION.cff'], dates = re.subn(r'(?m)^date-released: .*$', 'date-released: '+day, texts['CITATION.cff'])
    if dates != 1: raise ValueError('CITATION.cff: expected one date-released')
    for file, text in texts.items(): (root/file).write_text(text, encoding='utf-8')


def notes(root, version):
    """The changelog text of one version, without its heading."""
    text = (root/'CHANGELOG.md').read_text(encoding='utf-8')
    section = re.search(rf'(?ms)^## {re.escape(version)} \(\d{{4}}-\d\d-\d\d\)\n(.*?)(?=^## |\Z)', text)
    if section is None or not section.group(1).strip(): raise ValueError(f'CHANGELOG.md has no text for {version}')
    return section.group(1).strip()+'\n'


def check(root):
    """The version, after making sure that every place agrees and that the changelog describes it."""
    found = {version for file, pattern, count in PLACES for version in matches(root, file, pattern, count)[2]}
    if len(found) != 1: raise ValueError('Different versions: '+', '.join(sorted(found))+'. Run release_version.py set')
    version = found.pop()
    notes(root, version)
    return version


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    change = commands.add_parser('set'); change.add_argument('version')
    change.add_argument('--date', default=date.today().isoformat(), help='release date, today by default')
    commands.add_parser('check'); commands.add_parser('notes')
    args = parser.parse_args()
    try:
        if args.command == 'set':
            set_version(ROOT, args.version, date.fromisoformat(args.date).isoformat())
            print(f'Version is now {args.version}. Describe it in CHANGELOG.md.')
        elif args.command == 'check': print(check(ROOT))
        else:
            version = check(ROOT)
            # The release page is not in the repository, so its links to files must be complete.
            print(re.sub(r'\]\((?!https?:)', f'](https://github.com/{REPOSITORY}/blob/v{version}/', notes(ROOT, version)), end='')
    except (OSError, ValueError) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__': sys.exit(main())
