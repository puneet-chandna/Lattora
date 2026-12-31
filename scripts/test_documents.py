"""The documents that people read on GitHub: every link of them must lead somewhere."""
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


def headings(text):
    """The names that GitHub gives to the headings of a page."""
    lines = re.findall(r'^#+ +(.+?) *$', re.sub(r'^```.*?^```', '', text, flags=re.M | re.S), re.M)
    return {re.sub(r'[^\w\- ]', '', re.sub(r'\[([^]]*)\]\([^)]*\)', r'\1', line).lower()).replace(' ', '-') for line in lines}


def broken(tracked, read):
    """Every relative link in the tracked Markdown files that does not lead to a tracked file or folder, or not to one of its headings."""
    folders, found = {str(parent) for file in tracked for parent in Path(file).parents}, []
    for page in (file for file in tracked if file.endswith('.md')):
        text = re.sub(r'^```.*?^```|`[^`\n]*`', '', read(page), flags=re.M | re.S)
        links = re.findall(r'\]\(<?([^)\s>]+)', text) + re.findall(r'^\[[^]]+\]: *(\S+)', text, re.M) + re.findall(r'(?:src|href|srcset)="([^"\s]+)', text)
        for link in links:
            if re.match(r'[a-z][a-z+.-]*:|//', link):
                continue
            name, _, part = link.partition('#')
            target = str((ROOT/page).parent.joinpath(name).resolve().relative_to(ROOT)) if name else page
            if target not in tracked and target not in folders or part and target.endswith('.md') and part not in headings(read(target)):
                found.append(f'{page}: {link}')
    return found


class DocumentTest(unittest.TestCase):
    def test_every_link_in_a_tracked_page_leads_to_a_tracked_file(self):
        if not (ROOT/'.git').exists():
            self.skipTest('This is no checkout.')
        tracked = subprocess.run(['git', 'ls-files', '-z'], cwd=ROOT, capture_output=True, text=True, check=True, timeout=30).stdout.split('\0')[:-1]
        self.assertIn('README.md', tracked)
        self.assertEqual([], broken(tracked, lambda page: (ROOT/page).read_text(encoding='utf-8')))

    def test_a_link_to_a_file_or_a_heading_that_is_missing_is_found(self):
        pages = {'README.md': '# Start\n[a](docs/b.md#two-words) [b](docs/no.md) [c](docs/b.md#no) [d](#start) [e](https://example.org/x) `[f](no)` ![g](media)\n', 'docs/b.md': '## Two words\n[h](../README.md) <img src="no.png">\n',
                 'media/x.png': ''}
        self.assertEqual(['README.md: docs/no.md', 'README.md: docs/b.md#no', 'docs/b.md: no.png'], broken(list(pages), pages.get))


if __name__ == '__main__':
    unittest.main()
