"""The picture of a placement, what a working run has written, and what the app says about a run."""
from contextlib import redirect_stdout
import io
from itertools import product
import json
from pathlib import Path
import random
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cloudsim
from lattora_cases import last_improvements
import lattora_commands as commands
from lattora_follow import Following, Table
from lattora_json import CODES, Failure
from lattora_names import GROUPS, TITLES, presets_table, results_table, titled
from lattora_palette import COLOURS, DARK, LETTERFORMS, LIGHT, MARK, MARK_ROWS, NAME_ROWS, VMS, mix, number, plain, ramp, theme_for
import lattora_picture as picture
import lattora_scene as scene
from lattora_run_text import bar, elsewhere, lengths, method, shortage, trouble, trouble_text, working
import lattora_runs as runs
import stress_runner as stress

C = {**COLOURS['cloudsim'], 'faint': '#000000'}


def placement(places):
    return picture.Placement([8, 8, 4], [4, 4, 2, 2], places, power=[100, 50, 0], peak=100)


class PictureTests(unittest.TestCase):
    def test_every_block_is_inside_its_host(self):
        drawn = picture.Picture()
        for size in ((40, 8), (76, 20), (160, 40)):
            drawn.show(placement([0, 0, 1, 1]), *size, 0, False)
            for x, y, width, height, _, host in drawn.boxes.values():
                tower = drawn.towers[host]
                self.assertEqual((x, width), (tower.x, tower.width))
                self.assertTrue(tower.foot - tower.height <= y and y + height <= tower.foot and height > 0)

    def test_no_block_is_above_its_host_and_no_host_looks_fuller_than_it_is(self):
        chance = random.Random(3)
        for _ in range(400):
            count, cores = chance.randint(1, 30), chance.choice((4, 40, 80))
            capacity, sizes, places = [chance.choice((cores, 2 * cores)) for _ in range(count)], [], []
            for host in range(count):
                left = capacity[host] if chance.random() < .7 else 0
                while left > 0 and chance.random() < .98:
                    size = min(left, chance.choice((0, 1, 1, 1, 2, 16)))
                    sizes, places, left = [*sizes, size], [*places, host], left - size
            drawn, window = picture.Picture(), (chance.randint(8, 150), chance.randint(3, 40))
            drawn.show(picture.Placement(capacity, sizes, places, chance.choice(([], [vm % 5 / 4 for vm in range(len(sizes))]))), *window, 0, False)
            for host, tower in enumerate(drawn.towers or ()):
                boxes = [drawn.boxes[vm] for vm, there in enumerate(places) if there == host]
                with self.subTest(window=window, tower=tower, blocks=len(boxes)):
                    for x, y, width, height, *_ in boxes:
                        self.assertTrue(height > 0 and tower.foot - tower.height <= y and y + height <= tower.foot and (x, width) == (tower.x, tower.width))
                    if boxes:
                        full = sum(size for size, there in zip(sizes, places) if there == host) / capacity[host]
                        self.assertLessEqual(abs(tower.foot - min(y for _, y, *_ in boxes) - full * tower.height), 2 if drawn.tiled else 1)
                        own = {y for _, y, *_ in boxes}
                        self.assertTrue(len(own) == len(boxes) or len(boxes) > full * tower.height - 1, 'blocks share a line although there is room')

    def test_64_small_vms_stand_inside_a_host_that_promises_80_cores(self):
        for window in ((56, 7), (56, 12), (76, 7), (120, 30)):
            drawn = picture.Picture()
            drawn.show(picture.Placement([80, 80, 80], [1] * 64, [0] * 64, real=[.5] * 3), *window, 0, False)
            tower = drawn.towers[0]
            self.assertAlmostEqual((tower.foot - min(y for _, y, *_ in drawn.boxes.values())) / tower.height, .8, delta=1 / tower.height)

    def test_a_host_with_a_vm_has_a_colour_in_every_size_of_the_window(self):
        """A day in lines and hosts in tiles, with any number of hosts, in every kind of terminal: nothing that was used looks unused, and nothing unused looks used."""
        chance = random.Random(4)
        for theme, signs, count in product(COLOURS, ('halves', 'colours', 'shades', 'letters'), (1, 2, 5, 12, 24, 25, 60, 300, 1000, 5000, None)):
            c, columns, rows = {**COLOURS[theme], 'signs': signs}, chance.randint(8, 100), chance.randint(2, 40)
            count = count or 3 * columns * rows         # So many that a tile could only be a quarter of a character.
            used = {host: chance.choice((0, 37.3, 99.99, 100)) for host in (chance.randrange(count) for _ in range(chance.randint(1, 4)))}
            canvas = lambda: picture.Canvas(columns, rows, c)
            with self.subTest(theme=theme, signs=signs, hosts=count, columns=columns, rows=rows, used=used):
                for gap in (None, 4):
                    dark, lit = canvas(), canvas()
                    picture.day(dark, c, [[]] * count, 100, gap)
                    picture.day(lit, c, [[(used[host], used[host] + .001, .001)] if host in used else [] for host in range(count)], 100, gap)
                    pitch, shared = picture.day_lines(count, lit.height, signs)
                    self.assertLessEqual(-(-count // shared) * pitch, lit.height, 'a host is below the picture')
                    there = {(row, min(columns - 1, round(start / 100 * columns))) for host, start in used.items()
                             for line in [host // shared] for row in range(line * pitch // 8, -(-(line + 1) * pitch // 8))}
                    self.assertTrue(all(found <= there and len({row * 8 // pitch for row, _ in found}) == len({row * 8 // pitch for row, _ in there}) for found in self.changed(dark, lit, theme, signs)))
                dark, lit, drawn = canvas(), canvas(), picture.Picture()
                full = {**dict.fromkeys(used, 0), **{host: chance.randint(0, 8) for host in range(count) if chance.random() < .5 and signs in ('halves', 'colours') and theme == 'cloudsim'}}
                for one, places in ((dark, {}), (lit, full)):
                    drawn.now = picture.Placement([8] * count, [*places.values()], [*places])
                    drawn.tiles(one, c)
                wide, high, shared = picture.tile_size(count, lit.width, lit.height, signs)
                each = lit.width // wide
                self.assertTrue(wide >= 2 and high >= (4 if signs == 'halves' else 8), 'a character has only two colours')
                self.assertLessEqual(-(-(-(-count // shared)) // each) * high, lit.height, 'a host is below the picture')
                there = {(tile // each * high // 8, tile % each * wide // 2) for tile in {host // shared for host in full}}
                for found in self.changed(dark, lit, theme, signs):
                    self.assertEqual({(row, 2 * column // wide * wide // 2) for row, column in found}, there)

    @staticmethod
    def changed(before, after, theme, signs):
        """The (row, column) of every character that looks different, for each number of colours."""
        cells = [[[(character, *part[1:3]) for part in line for character in part[0]] for line in canvas.lines()] for canvas in (before, after)]
        other = [(row, column, old, new) for row, lines in enumerate(zip(*cells)) for column, (old, new) in enumerate(zip(*lines)) if old != new]
        for depth in (24, 8, 4) if signs in ('halves', 'colours') else (0,):
            seen = lambda cell: cell[0] if not depth else (cell[0], *(colour if depth == 24 else number(colour, depth, theme) for colour in (cell[1:] if cell[0].strip() else cell[2:])))
            yield {(row, column) for row, column, old, new in other if seen(old) != seen(new)}

    def test_a_movement_ends_with_the_same_picture_as_no_movement(self):
        moving, still = picture.Picture(), picture.Picture()
        moving.show(placement([0, 0, 1, 1]), 60, 14, 0)
        moving.show(placement([1, 0, 0, 0]), 60, 14, 5)
        still.show(placement([1, 0, 0, 0]), 60, 14, 5, False)
        self.assertTrue(moving.moving(5.1))
        self.assertFalse(moving.moving(moving.end))
        self.assertNotEqual(*(list(one.draw(C, 5.1).lines()) for one in (moving, still)))
        self.assertEqual(*(list(one.draw(C, 60).lines()) for one in (moving, still)))

    def test_a_host_that_switches_off_is_never_drawn_in_the_colour_of_an_error(self):
        drawn = picture.Picture()
        drawn.show(placement([0, 0, 1, 1]), 60, 14, 0)
        drawn.show(placement([0, 0, 0, 0]), 60, 14, 5)
        self.assertIn(1, drawn.switches)
        red = lambda colour: int(colour[1:3], 16) > 200 and int(colour[3:5], 16) < 160
        for step in range(40):
            for row in drawn.draw(C, 5 + step * (drawn.end - 5) / 40).lines():
                self.assertFalse([part for part in row if red(part[1]) or red(part[2])])

    def test_another_size_of_the_window_replays_nothing(self):
        drawn, one = picture.Picture(), placement([0, 0, 1, 1])
        drawn.show(one, 60, 14, 0)
        for size in ((3, 1), (120, 30)):        # Too small for hosts in between, so no block was visible.
            drawn.show(one, *size, 10)
            self.assertFalse(drawn.moving(10))

    def test_every_row_is_as_wide_as_the_canvas(self):
        drawn = picture.Picture()
        for hosts, size in ((3, (20, 5)), (100, (76, 12)), (4000, (76, 20))):
            drawn.show(picture.Placement([2] * hosts, [1] * hosts, list(range(hosts))), *size, 0, False)
            rows = list(drawn.draw(C, 1).lines())
            self.assertEqual(len(rows), size[1])
            self.assertEqual({sum(len(part[0]) for part in row) for row in rows}, {size[0]})


class PipeTests(unittest.TestCase):
    """Programs read these lines, so a pipe gets what version 2.9.0 wrote, to the byte."""
    def said(self, name, arguments, terminal=False):
        out = io.StringIO()
        out.isatty = lambda: terminal
        with redirect_stdout(out):
            self.assertEqual(commands.main(name, arguments, False), 0)
        return out.getvalue()

    def test_presets(self):
        self.assertEqual(self.said('presets', ['--profile', 'dynamic']),
                         'PRESET          PROFILE  VMS   HOSTS  CASES  WHAT IT IS\n'
                         'day-hosts-off   dynamic  160   12     6      One day, 12 hosts, empty hosts switch off: does moving VMs save energy?\n'
                         'day-planners    dynamic  160   12     18     The same day with every planner\n'
                         'day-hosts-idle  dynamic  160   12     6      The same day, but empty hosts stay on\n'
                         'slow-moves      dynamic  180   12     6      Short VMs with much memory and a slow network for moves\n'
                         'recorded-cloud  dynamic  8853  180    2      Two weeks with real VMs from a cloud: how many servers do they need, and what saves power?\n')
        self.assertIn('A day with every planner', self.said('presets', [], True))

    def test_results(self):
        with TemporaryDirectory() as folder:
            parent = Path(folder).resolve()
            for number, (name, status) in enumerate((('order-sensitive', 'complete'), ('mine', 'failed'))):
                run = parent/f'scenario-2026123{number}T100000Z-abcdefg{number}'
                run.mkdir()
                (run/'runner.json').write_text(json.dumps({'profile': 'scenario', 'status': status, 'exit_code': number, 'validation': 'NOT_RUN' if number else 'PASS',
                                                           'started_at': f'2026-12-3{number}T10:00:00+00:00', 'resolved_config': {'name': name}}))
            self.assertEqual(self.said('results', ['--output-dir', folder]),
                             'RUN                                 NAME             STATE     CHECK\n'
                             'scenario-20261231T100000Z-abcdefg1  mine             failed    NOT_RUN\n'
                             'scenario-20261230T100000Z-abcdefg0  order-sensitive  complete  PASS\n'
                             f'2 of 2 runs in {parent}\n')
            self.assertIn('WHEN', self.said('results', ['--output-dir', folder], True))


class TerminalTests(unittest.TestCase):
    def test_every_tone_keeps_its_meaning_with_few_colours(self):
        for theme, c in COLOURS.items():
            faint = mix(c['ground'], c['warm'], .45)
            for depth in (4, 8):
                seen = {name: number(c[name], depth, theme) for name in ('ground', 'text', 'muted', 'low', 'high', 'warm', 'error')} | {'faint': number(faint, depth, theme)}
                self.assertEqual(len(set(seen.values())), len(seen), (theme, depth, seen))
                self.assertTrue(all(0 <= found < (16 if depth == 4 else 256) for found in seen.values()))
                blends = {number(mix(c['low'], c['high'], step / 16), depth, theme) for step in range(17)}
                self.assertEqual(blends, set(VMS[depth, 'light' if theme.endswith('paper') else 'dark']))

    def test_power_is_never_red_with_few_colours(self):
        levels = (0, 95, 135, 175, 215, 255)

        def red(code):
            if code < 16 or code > 231:
                return code in (1, 9)
            r, g, b = (levels[(code - 16) // part % 6] for part in (36, 6, 1))
            return r - g > 2 * max(0, g - b)
        for theme, c in COLOURS.items():
            for depth in (4, 8):
                for start in ('off', 'ground', 'panel'):
                    mixed = [number(mix(c[start], c['warm'], step / 16), depth, theme) for step in range(17)]
                    self.assertFalse([code for code in mixed if red(code)], (theme, depth, start, mixed))
                self.assertTrue(red(number(c['error'], depth, theme)) or number(c['error'], depth, theme) == 210)
        for theme, ramps in (('dark', DARK), ('light', LIGHT)):       # The installation, the update and `lattora run`.
            for depth in (4, 8):
                tones = scene.Palette(depth, theme)

                def code(colour):
                    found = int(tones.code(colour).split(';')[-1])
                    return found if depth == 8 else found - 30 if found < 38 else found - 82
                for name, place, other, share in product(('floor', 'block', 'warm'), range(20), range(20), range(4)):
                    one, two = ramp(ramps['warm'], place / 19), ramp(ramps[name], other / 19)
                    self.assertFalse(red(code(tuple(round((x * share + y * (4 - share)) / 4) for x, y in zip(one, two)))), (theme, depth, name, place, other, share))
                self.assertTrue(red(code(ramps['red'][-1][1])))

    def test_a_picture_without_half_cells_has_whole_ones_or_only_its_light(self):
        for signs, wanted in (('colours', ' '), ('shades', ' ░▒▓█'), ('letters', ' .:-=+*#@')):
            drawn = picture.Picture()
            drawn.show(placement([0, 0, 1, 1]), 60, 14, 0, False)
            rows = list(drawn.draw({**C, 'signs': signs}, 1).lines())
            self.assertEqual({sum(len(part[0]) for part in row) for row in rows}, {60})
            texts = set(''.join(part[0] for row in rows for part in row)) - set('0123456789 Woff')
            self.assertLessEqual(texts, set(wanted))
            if signs != 'colours':
                self.assertGreaterEqual(len(texts), 2)

    def test_a_light_terminal_gets_the_light_theme_unless_somebody_has_chosen(self):
        light, dark = {'COLORFGBG': '0;15'}, {'COLORFGBG': '15;0'}
        self.assertEqual([theme_for(*given) for given in ((None, light), (None, dark), ('', {}), ('cloudsim-ember', light), ([], light))], ['cloudsim-paper', 'cloudsim', 'cloudsim', 'cloudsim-ember', 'cloudsim-paper'])

    def test_the_name_and_the_mark_come_from_the_letters_of_the_installation(self):
        for forms, rows in (([MARK], MARK_ROWS), ([LETTERFORMS[letter] for letter in ('L', 'a', 'tt', 'o', 'r', 'a')], NAME_ROWS)):
            points = sum(row.count('X') for form in forms for row in form)
            self.assertEqual(points, sum({'█': 2, '▀': 1, '▄': 1}.get(sign, 0) for row in rows for sign in row))
            self.assertEqual(len(rows), 4)

    def test_without_utf_8_every_sign_has_one_as_wide(self):
        text = ''.join(sign for name in ('picture', 'widgets', 'palette', 'page', 'pages', 'run_page', 'run_text', 'settings', 'computer', 'details', 'workbench', 'names')
                       for sign in (Path(__file__).with_name(f'lattora_{name}.py')).read_text(encoding='utf-8') if not sign.isascii())
        self.assertEqual({sign for sign in set(text) if plain(sign) == '?'}, set())
        self.assertEqual(plain('█▌ 日本 café'), '#| ?? caf?')


class FollowingTests(unittest.TestCase):
    def test_a_line_that_is_being_written_is_read_once_and_only_when_it_is_complete(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'rows.csv'
            table = Table(path)
            self.assertEqual(list(table.rows()), [])
            path.write_text('a,b\n1,2\n3,')
            self.assertEqual(list(table.rows()), [{'a': '1', 'b': '2'}])
            with path.open('a') as file:
                file.write('4\n')
            self.assertEqual(list(table.rows()), [{'a': '3', 'b': '4'}])
            self.assertEqual(list(table.rows()), [])

    def test_the_tries_are_counted_before_the_engine_writes_their_rows(self):
        with TemporaryDirectory() as folder:
            part = Path(folder)/'production/artifacts/stress-1'
            (part/'raw').mkdir(parents=True)
            (Path(folder)/'runner.json').write_text('{"status": "production"}')
            (part/'progress.json').write_text(json.dumps({'expected_evaluations': 100, 'completed_evaluations': 42, 'expected_cases': 4}))
            now = Following(folder, 'stress')
            now.look()
            self.assertEqual((now.evaluations, now.expected), (42, 100))
            (part/'progress.json').write_text(json.dumps({'expected_evaluations': 100, 'completed_evaluations': 0, 'current_case': {'algorithm': 'HO', 'evaluation': 0, 'computing_evaluation': 45}}))
            now.look()
            self.assertEqual((now.evaluations, now.tried), (45, 45))
            rows = ''.join(f's,0,HO,{number},5.0\n' for number in range(1, 51))
            (part/'raw/evaluations.csv').write_text('scenario,replication,algorithm,evaluation,best_power_w\n' + rows)
            now.look()
            now.look()
            self.assertEqual(now.evaluations, 50)

    def test_a_replay_is_not_counted_twice(self):
        with TemporaryDirectory() as folder:
            part = Path(folder)/'production/artifacts/stress-1'
            part.mkdir(parents=True)
            (Path(folder)/'runner.json').write_text('{"status": "production"}')
            now = Following(folder, 'stress')
            # The engine has computed 500 tries and now publishes them, one after the other.
            for published in (0, 90, 499, 500):
                (part/'progress.json').write_text(json.dumps({'expected_evaluations': 1000, 'completed_evaluations': 500 + published, 'current_case': {'algorithm': 'GA', 'evaluation': published, 'computing_evaluation': 500}}))
                now.look()
                self.assertEqual((now.evaluations, now.tried), (1000, 500), 'the count of a search goes backward')
            for active, tried in (({'algorithm': 'GA', 'evaluation': 480}, 500), ({'algorithm': 'GA', 'replication': 1, 'computing_evaluation': 3}, 3), ({'algorithm': 'HO', 'replication': 1}, 0), ({}, 0)):
                (part/'progress.json').write_text(json.dumps({'current_case': active}))
                now.look()
                self.assertEqual(now.tried, tried)

    def test_a_damaged_record_of_a_working_run_changes_nothing(self):
        with TemporaryDirectory() as folder:
            part = Path(folder)/'production/artifacts/stress-1'
            part.mkdir(parents=True)
            (Path(folder)/'runner.json').write_text('{"status": "production"}')
            now = Following(folder, 'stress')
            for text in ('[]', '7', 'null', '{"current_case": []}', '{"current_case": {"algorithm": 5, "horizon_ms": "x", "evaluation": [1]}}', '{"successful_cases": "x", "expected_cases": {}, "completed_evaluations": null}', '\x00', ''):
                (part/'progress.json').write_text(text)
                now.look()
                self.assertTrue(working(now, 1)[0], text)
            for text in ('[]', '7', '"x"', ''):
                (Path(folder)/'runner.json').write_text(text)
                now.look()

    def test_the_engine_says_what_is_missing(self):
        kind, need, there, _ = shortage('replication 0 total ram_mib demand 8192 exceeds total host ram_mib capacity 4096')
        self.assertEqual((kind[0], need, there), ('memory', 8192, 4096))
        self.assertIsNone(shortage('Java is missing'))


class TextTests(unittest.TestCase):
    def test_a_search_that_still_improved_at_its_end_is_called_too_short(self):
        def scene(last, gain=0): return SimpleNamespace(day=None, improved={('s', 0, 'GA'): (last, gain)} if last else {}, tries_of=lambda key: 1 if key[2] == 'FirstFit' else 130, lost_to=lambda key: None)
        self.assertIn('130 tries. The second half still saved 5.0 %: too short to show what GA can do.', method(scene(123, .05), ('s', 0, 'GA')))
        self.assertTrue(method(scene(77), ('s', 0, 'GA')).endswith('Nothing better after try 77.'))
        self.assertTrue(method(scene(123, .0001), ('s', 0, 'GA')).endswith('The second half saved less than 0.1 %.'))
        self.assertEqual(method(scene(None), ('s', 0, 'GA')), 'GA: a search, 130 tries.')
        self.assertEqual(method(scene(None), ('s', 0, 'FirstFit')), 'FirstFit: a rule, takes the first host with room.')
        self.assertEqual(method(scene(None), ('s', 0, 'Mine')), 'Mine: an algorithm, 130 tries.')

    def test_bars_show_every_difference_that_counts(self):
        for width in (8, 20, 35, 100):
            for parts in (2, 8):
                near = lengths([95.2, 100.2, 142.6, 259.7], width, parts)
                self.assertEqual(sorted(set(near)), near)
                self.assertEqual(near[-1], width * parts)
                self.assertLessEqual(max(abs(length - amount / 259.7 * width * parts) for length, amount in zip(near, (95.2, 100.2, 142.6, 259.7))), 2)
                self.assertEqual(*lengths([100, 100.0001], width, parts))
                self.assertEqual(lengths([], width, parts), [])
        for length in range(1, 80):
            self.assertEqual(bar(length, 10, C, True).cell_len, 10)
            self.assertEqual(bar(min(length, 20), 10, C, True, thin=True).cell_len, 10)

    def test_a_late_step_that_saves_almost_nothing_does_not_make_a_search_too_short(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'evaluations.csv'
            path.write_text('scenario,replication,algorithm,evaluation,best_fitness_w\n' + ''.join(
                f's,0,{name},{number},{value}\n' for name, last in (('HO', 99.9), ('GA', 80)) for number, value in ((1, 200), (50, 100), (95, last), (100, last))))
            found = last_improvements(path)
        self.assertEqual([found['s', 0, name][0] for name in ('HO', 'GA')], [95, 95])
        self.assertAlmostEqual(found['s', 0, 'HO'][1], .001)
        self.assertAlmostEqual(found['s', 0, 'GA'][1], .2)

    def test_every_error_has_a_title_and_something_that_helps(self):
        for code in CODES:
            found = trouble(Failure(code, 'the reason', value=100, allowed='2000 MiB or more'))
            self.assertTrue(found.title and found.said and found.help, code)
            self.assertEqual(found.calm, code == 'CANCELLED')
            for width in (30, 90):
                self.assertTrue(trouble_text(found, C, width).plain.startswith(found.said))

    def test_the_help_names_only_what_works_where_it_is_read(self):
        data = {'profile': 'scenario', 'status': 'production', 'state': 'lost', 'output_directory': '/', 'child_pid': None}
        lost = runs.problem(data)
        with patch('shutil.disk_usage', return_value=SimpleNamespace(free=0)):
            full = runs.problem(data)
        died = runs.problem({**data, 'abandoned': True})
        for problem, part in ((lost, 'Press a'), (full, 'Free some space, then press a'), (died, 'Wait until that process has ended. Press a')):
            helps = trouble(problem, data).help
            self.assertIn(part, helps)
            self.assertNotIn('lattora explain', helps)
            self.assertNotIn('sandbox', helps)
        for problem in (lost, full, died, *(Failure(code, 'the reason', value=100, allowed='4000 MiB or more') for code in CODES)):
            helps = elsewhere(trouble(problem).help)         # A message on a page that is not the one of the run.
            self.assertNotRegex(helps, r'(?<!pen the run and )[Pp]ress [al]\b')
        self.assertEqual(elsewhere('Close other programs, then press a to try again.'), 'Close other programs, then start it again.')

    def test_a_shortage_is_a_bar_whose_missing_part_is_red(self):
        found = trouble(Failure('INFEASIBLE', 'total ram_mib demand 8192 exceeds total host ram_mib capacity 4096'))
        text = trouble_text(found, C, 72)
        red = sum(span.end - span.start for span in text.spans if span.style == C['error'])
        self.assertEqual(red, 20)
        self.assertIn('8.0 GiB', text.plain)

    def test_files_are_called_kept_only_if_there_are_some(self):
        self.assertIn('No case was finished', trouble(Failure('RUN_LOST', 'x'), None, (0, 20)).said)
        self.assertIn('are kept, but they are no result', trouble(Failure('RUN_LOST', 'x'), None, (4, 20)).said)


class NameTests(unittest.TestCase):
    def data(self, **more):
        return {'profile': 'scenario', 'state': 'complete', 'validation': 'PASS', 'arguments': [], 'resolved_config': {'name': 'small'}, 'output_directory': '/r/scenario-1-abcd1234', **more}

    def test_every_preset_is_in_the_app_with_a_plain_name(self):
        known = {(profile, name) for profile, module in (('stress', stress), *cloudsim.CONFIGURED.items()) for name in module.PRESETS}
        self.assertEqual({(profile, name) for _, profile, names in GROUPS if profile for name in names}, known)
        self.assertTrue(all(TITLES[name] for _, name in known))

    def test_a_file_of_the_user_keeps_its_own_name(self):
        self.assertEqual(titled(self.data()), 'small')
        ready = self.data(arguments=['--preset', 'order-sensitive'], resolved_config={'name': 'order-sensitive'})
        self.assertEqual(titled(ready), TITLES['order-sensitive'])
        self.assertEqual(titled({**ready, 'changes': ['replications=2']}), 'order-sensitive')

    def test_a_stress_run_of_another_size_says_its_size(self):
        self.assertEqual(titled(self.data(profile='stress', arguments=['--preset', 'small'], effective_config={'vms': 10000, 'hosts': 2000})), '10,000 VMs on 2,000 hosts')

    def test_the_lists_fit_the_terminal_and_show_the_real_names(self):
        rows = [self.data(resolved_config={'name': 'x' * 300}), self.data(arguments=['--preset', 'heterogeneous-hosts'], resolved_config={'name': 'heterogeneous-hosts'}, validation='FAIL')]
        for width in (80, 120):
            lines = results_table(rows, width)
            self.assertLessEqual(max(map(len, lines)), width)
            self.assertTrue(all(line.endswith('abcd1234') for line in lines[1:]))
            self.assertIn('complete, check FAIL', lines[2])
        self.assertIn('heterogeneous-hosts', lines[2])
        lines = presets_table([{'name': name, 'cases': 4} for _, profile, names in GROUPS if profile for name in names])
        self.assertLessEqual(max(map(len, lines)), 80)


if __name__ == '__main__':
    unittest.main()
