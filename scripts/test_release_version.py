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
            with (root/'CHANGELOG.md').open('a', encoding='utf-8') as stream: stream.write('\n## 98.7.6 (2031-02-03)\n\n- New.\n\n## Example\n\n## 98.7.5 (2031-02-02)\n')
            self.assertEqual(release.check(root), '98.7.6')
            self.assertEqual(release.notes(root, '98.7.6'), '- New.\n\n## Example\n')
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

    def test_release_page_says_what_lattora_is_and_completes_only_paths_of_the_repository(self):
        introduction, _, page = release.release_page('{}', '1.2.3').partition('\n\n')
        self.assertTrue(introduction.startswith('Lattora compares'))
        blob, raw = (f'https://github.com/{release.REPOSITORY}/{kind}/v1.2.3/' for kind in ('blob', 'raw'))
        self.assertIn(f'({blob}README.md)', introduction)
        self.assertEqual(page, '{}')
        for text, expected in (
                ('[Guide](A.md#b), [`code`](docs/B.md)', f'[Guide]({blob}A.md#b), [`code`]({blob}docs/B.md)'),
                ('![Two](media/a.svg) [![x](b.png)](C.md)', f'![Two]({raw}media/a.svg) [![x]({raw}b.png)]({blob}C.md)'),
                ('<source srcset="a.svg, b.svg 2x,https://example.org/c.svg 3x">', f'<source srcset="{raw}a.svg, {raw}b.svg 2x,https://example.org/c.svg 3x">'),
                ("<a href='A.md'><img src=\"media/a.svg\"></a>", f"<a href='{blob}A.md'><img src=\"{raw}media/a.svg\"></a>"),
                ('[Later](A.md) `[a](b.md)` [then](B.md)', f'[Later]({blob}A.md) `[a](b.md)` [then]({blob}B.md)'),
                ('![Mean [W]](media/a.svg) and [[1]](A.md)', f'![Mean [W]]({raw}media/a.svg) and [[1]]({blob}A.md)'),
                ('[a](<docs/A b.md>) and [c][d]\n\n[d]: docs/D.md\n[e]: <E.md> "Title"', f'[a](<{blob}docs/A b.md>) and [c][d]\n\n[d]: {blob}docs/D.md\n[e]: <{blob}E.md> "Title"'),
                ('One ` alone.\n\n[a](A.md) and `b`', f'One ` alone.\n\n[a]({blob}A.md) and `b`')):
            with self.subTest(text=text): self.assertEqual(release.release_page(text, '1.2.3').partition('\n\n')[2], expected)
        for text in ('[a]: https://example.org/','[a]: #b','[a](<https://example.org/>)','[a](#b)', '[a](mailto:a@example.org)', '[a](https://example.org/)', '[a](/b)', '![a](HTTPS://example.org/a.png)', '<a href="#b">',
                     '<img src="https://example.org/a.png">', '``[a](`b.md)``', 'x\n\n```sh\n[a](b.md) src="c"\n```\n', '```\n```html\n[a](b.md)\n```\n', '- x\n\n  ~~~\n  [a](b.md)\n  ~~~\n'):
            with self.subTest(text=text): self.assertEqual(release.release_page(text, '1.2.3').partition('\n\n')[2], text)


if __name__ == '__main__': unittest.main()
