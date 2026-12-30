#!/usr/bin/env python3
"""The project version: change it everywhere at once, check it, and print its release notes (stdlib only).

Usage: python3 scripts/release_version.py set 2.3.0 [--date 2026-12-30]
       python3 scripts/release_version.py check
       python3 scripts/release_version.py notes

pom.xml decides the version. `set` also changes every place that repeats it. CHANGELOG.md is written by hand.
A picture there, such as ![What it shows](media/office-light.svg), also appears on the release page.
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

# People come to a release page from a link, so it first says what this is.
INTRODUCTION = ('Lattora compares, in a simulation, the rules that decide which server each virtual machine runs on. '
                '[See what it does](README.md).\n\n')
# In this order: code, which stays as it is, then a picture or a link (also `[name]: path`), and an address in HTML. A path in <> stands for itself.
ADDRESSES = re.compile(r'''(?P<code>^[ ]*(?P<fence>```+|~~~+).*?(?:^[ ]*(?P=fence)[`~]*[ ]*$|\Z)|(?P<ticks>`+)(?!`)(?:(?!\n\n).)*?(?<!`)(?P=ticks)(?!`))'''
                       r'''|(?P<start>(?P<picture>!\[(?:[^\[\]]|\[[^\[\]]*\])*)?\]\(<?|^[ ]{0,3}\[[^\]\n]+\]:[ ]+<?)(?P<path>(?<=<)[^<>\n]+|(?<!<)[^)\s<>]+)'''
                       r'''|(?P<name>\b(?:src|srcset|href)=)(?P<quote>["'])(?P<value>.*?)(?P=quote)''', re.DOTALL | re.MULTILINE)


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
    section = re.search(rf'(?ms)^## {re.escape(version)} \(\d{{4}}-\d\d-\d\d\)\n(.*?)(?=^## \d+\.\d+\.\d+ \(|\Z)', text)
    if section is None or not section.group(1).strip(): raise ValueError(f'CHANGELOG.md has no text for {version}')
    return section.group(1).strip()+'\n'


def release_page(text, version):
    """Release notes with complete addresses: the release page is not in the repository, so it cannot follow short links."""
    def full(path, kind):
        # Only a path of the repository changes, not #heading, /path, mailto: or https:.
        return path if re.match(r'[#/]|[A-Za-z][A-Za-z0-9+.-]*:', path) else f'https://github.com/{REPOSITORY}/{kind}/v{version}/{path}'

    def complete(match):
        if match['code']: return match[0]
        # A page about a file (blob) is not a picture, so pictures need the file itself (raw).
        if match['path']: return match['start']+full(match['path'], 'raw' if match['picture'] else 'blob')
        kind = 'blob' if match['name'] == 'href=' else 'raw'
        parts = re.split(r'(,\s*)', match['value']) if match['name'] == 'srcset=' else [match['value']]
        value = ''.join(part if part.startswith(',') or not part else full(part, kind) for part in parts)
        return match['name']+match['quote']+value+match['quote']

    return ADDRESSES.sub(complete, INTRODUCTION+text)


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
            print(release_page(notes(ROOT, version), version), end='')
    except (OSError, ValueError) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__': sys.exit(main())
