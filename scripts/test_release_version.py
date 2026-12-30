from pathlib import Path
import shutil
import tempfile
import unittest

import release_version as release


class ReleaseVersionTests(unittest.TestCase):
    def test_every_place_has_the_same_version_and_a_changelog_text(self):
        self.assertRegex(release.check(release.ROOT), release.VERSION_PATTERN)

    def test_set_changes_every_place_or_none(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for file in {'CHANGELOG.md', *(place[0] for place in release.PLACES)}:
                (root/file).parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(release.ROOT/file, root/file)
            release.set_version(root, '98.7.6', '2031-02-03')
            with self.assertRaisesRegex(ValueError, 'no text for 98.7.6'): release.check(root)
            with (root/'CHANGELOG.md').open('a', encoding='utf-8') as stream: stream.write('\n## 98.7.6 (2031-02-03)\n\n- New.\n')
            self.assertEqual(release.check(root), '98.7.6')
            self.assertEqual(release.notes(root, '98.7.6'), '- New.\n')
            self.assertIn('date-released: 2031-02-03\n', (root/'CITATION.cff').read_text())
            # Only the project's own version changes, not that of a dependency.
            old, new = ((folder/'pom.xml').read_text().splitlines() for folder in (release.ROOT, root))
            self.assertEqual(sum(a != b for a, b in zip(old, new, strict=True)), 1)

            before = {file: (root/file).read_bytes() for file, *_ in release.PLACES}
            (root/'SOURCES.md').write_text('no version here')
            before['SOURCES.md'] = b'no version here'
            with self.assertRaisesRegex(ValueError, 'SOURCES.md'): release.set_version(root, '98.7.7', '2031-02-03')
            with self.assertRaisesRegex(ValueError, 'Invalid stable version'): release.set_version(root, '98.7', '2031-02-03')
            self.assertEqual(before, {file: (root/file).read_bytes() for file in before})

    def test_release_page_says_what_lattora_is_and_has_complete_addresses(self):
        page = release.release_page('- [Guide](A.md#b) and [web](https://example.org/).\n\n![Two servers](media/a.svg)\n'
                                    '<source srcset="media/b.svg"><img src="https://example.org/c.png">\n', '1.2.3')
        self.assertTrue(page.startswith('Lattora is a test bench for '))
        files = f'https://github.com/{release.REPOSITORY}/'
        self.assertEqual(page.partition('\n\n')[2],
                         f'- [Guide]({files}blob/v1.2.3/A.md#b) and [web](https://example.org/).\n\n![Two servers]({files}raw/v1.2.3/media/a.svg)\n'
                         f'<source srcset="{files}raw/v1.2.3/media/b.svg"><img src="https://example.org/c.png">\n')
        self.assertIn(f'({files}blob/v1.2.3/README.md)', page.partition('\n\n')[0])


if __name__ == '__main__': unittest.main()
