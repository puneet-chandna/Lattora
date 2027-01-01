"""The answer of a run with the VMs of `recorded-cloud`: its numbers by hand and against a second run, and the same words in every place."""
from argparse import Namespace
import contextlib
import csv
import hashlib
import io
import json
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

import dynamic_model as model
import lattora_picture as picture
import lattora_runs as runs
import recorded_cloud
import run_report
import test_dynamic_runner
from lattora_run_page import Run
from lattora_widgets import Lattice
from lattora_workbench import Workbench
from test_apart import setUpModule
from test_dynamic_model import config, trace
from test_dynamic_validator import write_run
from test_lattora_app import words
import test_lattora_shell

HOUR, DAY = 3600000, recorded_cloud.DAY_MS
POWER = {'idle_w': 52, 'max_w': 129}


def few_days(unused_hosts, days=14, count=40, **changes):
    document = config(count, (180000, 129) if unused_hosts == 'off' else None, horizon_ms=days * DAY, unused_hosts=unused_hosts, arrival_rule='BestFit', **changes)
    document['hosts'][0].update(POWER)
    return document


def workload(seed=3, count=70, days=14, longest=5 * DAY, last=DAY):
    """VMs of very different lengths. None ends close to the last moment, unless `last` is 0."""
    draw, found = random.Random(seed), []
    for _ in range(count):
        arrival = draw.randrange((days - 3) * DAY if last else days * DAY)
        found.append((arrival, min(draw.randrange(HOUR // 60, longest), (days * DAY - last if last else 1 << 50) - arrival), draw.randint(1, 4), 1024))
    return sorted(found)


class BothWaysTest(unittest.TestCase):
    """The saving by switching off is calculated from the run with switched off servers. Here that run is also made a second time with all servers on."""
    def made(self, document, rows):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        run = Path(folder.name)/'run'
        write_run(run, document, trace(*rows))
        return run, next(row for row in recorded_cloud.rows(run/'raw/cases.csv') if row['replanner'] == 'None')

    def both(self, rows, boot=180000):
        off, on = few_days('off'), few_days('idle')
        off['hosts'][0]['boot_ms'] = boot
        (run, case), (_, second) = self.made(off, rows), self.made(on, rows)
        return run, model.resolve(off), case, second

    def test_the_calculated_energy_is_the_one_of_a_second_run(self):
        for boot in 180000, 90 * 60000:
            with self.subTest(boot=boot):
                self.compared(*self.both(workload(last=0), boot))

    def compared(self, run, resolved, case, second):
        self.assertEqual([case[name] for name in ('finished', 'rejected', 'unfinished')], [second[name] for name in ('finished', 'rejected', 'unfinished')])
        self.assertGreater(int(case['boots']), 10)
        vms, trace = list(recorded_cloud.rows(run/'raw/vms.csv')), {row['vm_id']: row for row in recorded_cloud.rows(run/'traces/replication-0.csv')}
        self.assertTrue([row for row in vms if row['status'] == 'UNFINISHED' and row['start_ms'] != row['placed_ms']])          # These did less work than in the second run.
        parts, why = recorded_cloud.always_on(resolved, list(recorded_cloud.rows(run/'raw/hosts.csv')), vms, trace)
        self.assertIsNone(why)
        really = int(second['energy_mj'])
        self.assertLess(int(case['energy_mj']), .9 * really)
        for part, name in zip(parts, recorded_cloud.PARTS):
            self.assertAlmostEqual(part, int(second[f'energy_{name}_mj']), delta=40)           # Each of the 40 servers rounds to a whole millijoule.

    def test_no_number_where_only_the_waiting_kept_a_vm_from_its_end(self):
        """A VM that waits for a boot ends later. At the last moment it is not done, and with all servers on it would be."""
        rows = [(0, 2 * DAY, 4, 1024), (13 * DAY, DAY - 60000, 4, 1024)]
        run, resolved, case, second = self.both(rows)
        self.assertEqual((case['finished'], second['finished']), ('1', '2'))
        with patch.object(recorded_cloud, 'TRACE_SHA256', case['trace_sha256']):
            found = recorded_cloud.facts(run, resolved, [], {'None': 1})
        self.assertIsNone(found['switching_off']['saving_percent'])
        self.assertIsNone(found['switching_off']['all_servers_on_kwh'])
        self.assertIn('No number for switching off empty servers: not the same VMs would have finished', '\n'.join(recorded_cloud.answer(found)))
        self.assertNotIn(recorded_cloud.CALCULATED, str(recorded_cloud.blocks(found)))


class NumbersTest(unittest.TestCase):
    def test_by_hand(self):
        stays = [('3', 0, 48 * HOUR, 500), ('3', 24 * HOUR, 36 * HOUR, 250), ('5', 40 * HOUR, 44 * HOUR, 100), ('5', 42 * HOUR, 46 * HOUR, 100), ('5', 47 * HOUR, 48 * HOUR, 300)]
        self.assertEqual(recorded_cloud.in_use(stays), [[(0, 48 * HOUR)], [(40 * HOUR, 46 * HOUR), (47 * HOUR, 48 * HOUR)]])
        self.assertEqual(recorded_cloud.fullness(stays[:2], 48 * HOUR, 1000), [50, 62.5])
        self.assertEqual(recorded_cloud.fullness(stays, 72 * HOUR, 1000), [50, 100 * (24 * 500 + 12 * 250 + 8 * 100 + 300) / (31 * 1000), None])
        self.assertEqual(picture.busy(recorded_cloud.in_use(stays), 48 * HOUR, 4), [1, 1, 1, 1 + 7 / 12])
        resolved = {'unused_hosts': 'off', 'horizon_ms': 48 * HOUR, 'hosts': [{'count': 1, 'idle_w': 52, 'max_w': 129, 'pes': 10, 'mips_per_pe': 100}]}
        # On for 46 of 48 hours, and one hour of boot: with idle power all the time it is 2 hours of 52 W more, and no boot.
        hosts = [{'on_ms': str(46 * HOUR), 'energy_idle_mj': str(45 * 52 * HOUR), 'energy_cpu_mj': '7', 'energy_boot_mj': str(129 * HOUR)}]
        # The first VM still ran at the end. It waited an hour for the boot, so an hour of its work is missing: 5 of 10 cores, half of 129 - 52 W. The second was done.
        vms = [{'vm_id': '0', 'status': 'UNFINISHED', 'placed_ms': str(HOUR), 'start_ms': str(2 * HOUR)}, {'vm_id': '1', 'status': 'FINISHED', 'placed_ms': str(HOUR), 'start_ms': str(2 * HOUR)}]
        trace = {'0': {'arrival_ms': str(HOUR), 'run_ms': str(48 * HOUR), 'pes': '5', 'mips_per_pe': '100'}, '1': {'arrival_ms': str(HOUR), 'run_ms': str(HOUR), 'pes': '5', 'mips_per_pe': '100'}}
        self.assertEqual(recorded_cloud.always_on(resolved, hosts, vms[1:], trace), ((47 * 52 * HOUR, 7, 0), None))
        self.assertEqual(recorded_cloud.always_on(resolved, hosts, vms, trace), ((47 * 52 * HOUR, 7 + 77 * HOUR // 2, 0), None))
        never = [{**vms[0], 'start_ms': ''}]             # It was still waiting at the end.
        self.assertEqual(recorded_cloud.always_on(resolved, hosts, never, trace), ((47 * 52 * HOUR, 7 + 47 * 77 * HOUR // 2, 0), None))
        for changed, rows, ends in (({'unused_hosts': 'idle'}, hosts, vms), ({'hosts': resolved['hosts'] * 2}, hosts, vms), ({}, hosts * 2, vms), ({}, hosts, [{**vms[0], 'placed_ms': ''}]), ({}, hosts, [{**vms[1], 'status': 'UNFINISHED'}]),
                                    ({}, hosts, [{**vms[0], 'status': 'REJECTED', 'placed_ms': '', 'start_ms': ''}])):
            energy, why = recorded_cloud.always_on({**resolved, **changed}, rows, ends, trace)
            self.assertIsNone(energy)
            self.assertTrue(why)

    def test_where_a_vm_was_before_and_after_a_move(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            for name in 'raw', 'traces':
                (run/name).mkdir()
            (run/'traces/replication-0.csv').write_text('vm_id,pes\n0,4\n1,2\n2,1\n')
            (run/'raw/vms.csv').write_text('replanner,vm_id,first_host,placed_ms,end_ms\nNone,0,1,5,\nDrain,0,1,5,90\nDrain,1,,,\nDrain,2,2,7,50\n')
            (run/'raw/moves.csv').write_text('replanner,vm_id,target,start_ms,end_ms,result\nDrain,0,3,20,25,DONE\nDrain,2,3,20,25,ABORTED\nDrain,0,4,60,70,DONE\n')
            self.assertEqual(recorded_cloud.stays(run, 100), {'None': [('1', 5, 100, 4)], 'Drain': [('1', 5, 25, 4), ('3', 20, 70, 4), ('4', 60, 90, 4), ('2', 7, 50, 1)]})

    def test_the_cpu_use_that_a_power_stands_for(self):
        watts = recorded_cloud.measured()['watts_at_load_percent']
        for percent, watt in watts.items():
            self.assertEqual(recorded_cloud.cpu_use({'hosts': [{'idle_w': 52, 'max_w': watt}]}), int(percent))
        self.assertIsNone(recorded_cloud.cpu_use({'hosts': [{'idle_w': 52, 'max_w': 131}]}))
        self.assertIsNone(recorded_cloud.cpu_use({'hosts': [{'idle_w': 60, 'max_w': watts['10']}]}))


def found(**changes):
    """What the preset gave, with other numbers."""
    row = {'algorithm': 'Drain', 'saving_percent': 2.21, 'together_percent': 7.54, 'moves': 1611}
    return {'servers': {'most_in_use': 164, 'given': 180, 'vms_without_a_server': 0, 'fewer_may_be_enough': True}, 'days': 14, 'cpu_use_percent': 10, 'cpu_use_is_assumed': True,
            'energy_kwh': {'None': 6598.2, 'Drain': 6452.1}, 'moving': [row], 'fullness_percent_by_day': [98.2] * 7 + [91.4] * 7,
            'switching_off': {'saving_percent': 5.45, 'all_servers_on_kwh': 6978., 'never_used_servers': 16, 'never_used_servers_percent': 4.006, 'no_number_because': None}, **changes}


class WordsTest(unittest.TestCase):
    def test_every_saving_says_against_what(self):
        self.assertEqual(recorded_cloud.saved(found()), 'Switching off empty servers and moving VMs (Drain, 1,611 moves) used 7.5 % less energy than leaving all 180 servers on (calculated).')
        off, one = 'Switching off empty servers used 5.5 % less energy than leaving all 180 servers on (calculated).', found()['moving'][0]
        nothing = lambda saving: {'switching_off': {'saving_percent': saving, 'all_servers_on_kwh': saving and 1, 'no_number_because': None if saving else 'x'}}
        for changes, expected in (({'moving': [{**one, 'algorithm': 'HO', 'moves': 1, 'saving_percent': 0}]}, f'{off} Moving VMs (HO, 1 move) saved nothing against no moves.'),
                                  ({'moving': [{**one, 'saving_percent': -7, 'together_percent': -1}]}, f'{off} Moving VMs (Drain, 1,611 moves) used 7.0 % more energy than no moves.'),
                                  ({'moving': [{**one, 'saving_percent': None, 'together_percent': None}]}, f'{off} No number for moving VMs (Drain, 1,611 moves): not the same VMs finished.'),
                                  ({'moving': []}, off),
                                  ({'moving': [one, {**one, 'algorithm': 'HO', 'moves': 0, 'saving_percent': .01}]}, f'{off} Moving VMs (Drain, 1,611 moves) used 2.2 % less energy than no moves. Moving VMs (HO, 0 moves) saved nothing against no moves.'),
                                  (nothing(None), 'Moving VMs (Drain, 1,611 moves) used 2.2 % less energy than no moves.'),
                                  (nothing(.01), 'Switching off empty servers saved nothing against leaving all 180 servers on (calculated). Moving VMs (Drain, 1,611 moves) used 2.2 % less energy than no moves.'),
                                  (nothing(-.3), 'Switching off empty servers used 0.3 % more energy than leaving all 180 servers on (calculated). Moving VMs (Drain, 1,611 moves) used 2.2 % less energy than no moves.')):
            with self.subTest(expected=expected):
                self.assertEqual(expected, recorded_cloud.saved(found(**changes)))

    def test_the_steps_stand_in_the_order_in_which_they_change_something(self):
        self.assertEqual([(name, note) for name, _, _, note in recorded_cloud.steps(found())],
                         [('All stay on', 'calculated from this run'), ('Empty ones off', 'against all on'), ('VMs moved (Drain)', 'against no moves')])
        unknown = found(switching_off={'saving_percent': None, 'all_servers_on_kwh': None, 'no_number_because': 'x'})
        self.assertEqual([name for name, *_ in recorded_cloud.steps(unknown)], ['No moves', 'VMs moved (Drain)'])

    def test_how_full_the_servers_were(self):
        self.assertEqual(recorded_cloud.fullness_text(found()), 'The servers in use were 98 % full on day 1 and 91 % in the second week. Microsoft names 85 to 90 % for its own.')
        self.assertIn('were 40 to 90 % full', recorded_cloud.fullness_text(found(fullness_percent_by_day=[90, None, 40])))
        self.assertEqual(recorded_cloud.fullness_text(found(fullness_percent_by_day=None)), '')

    def test_too_few_servers_and_an_unknown_cpu_use(self):
        few = found(servers={'most_in_use': 100, 'given': 100, 'vms_without_a_server': 1200}, cpu_use_percent=None)
        self.assertEqual(recorded_cloud.title(few), '100 servers are not enough: 1,200 VMs found none')
        self.assertIn('The data does not say how much CPU', recorded_cloud.use(few))
        self.assertIn('max_w=129', recorded_cloud.another(found(cpu_use_percent=30))[1])

    def test_the_answer_does_not_promise_anything(self):
        text = ' '.join(line for _, lines in recorded_cloud.blocks(found()) for line in lines)
        for word in 'realistic', 'checked', 'proves', 'will save', 'at least', 'lower limit':
            self.assertNotIn(word, text)
        for part in 'used up to 164 servers at the same time', '180 servers that are all alike', 'expect to need more', 'Assumed:', '10 %', 'one sample', 'CC-BY 4.0', 'Protean', 'SPECpower_ssj®2008', '11,790 overall ssj_ops/watt', 'read 2027-01-01', 'www.spec.org/power_ssj2008/results/', 'Copyright © 2007-2017 Standard Performance', 'by permission of SPEC', 'no SPEC results':
            self.assertIn(part, text)


    def test_how_much_of_the_saving_is_servers_that_nobody_needed(self):
        """16 of 180 servers were never used. With 400 servers the same run would seem to save 40 %."""
        self.assertEqual(recorded_cloud.spare(found()), 'Without moves, 16 of the 180 servers were never used, and that alone makes 4.0 of the 7.5 %.')
        self.assertIn(recorded_cloud.spare(found()), recorded_cloud.answer(found()))
        off = lambda **changes: {'switching_off': {**found()['switching_off'], **changes}}
        self.assertEqual(recorded_cloud.spare(found(moving=[], **off(never_used_servers=1, never_used_servers_percent=.25))), 'Without moves, 1 of the 180 servers was never used, and that alone makes 0.2 of the 5.5 %.')
        self.assertEqual(recorded_cloud.spare(found(moving=[], **off(saving_percent=3.9))), 'Without moves, 16 of the 180 servers were never used, and the saving comes only from that.')
        for changes in {'never_used_servers': 0}, {'saving_percent': None}, {'saving_percent': -.2}:
            self.assertEqual(recorded_cloud.spare(found(**off(**changes))), '')

    def test_the_sentences_alone_say_what_is_calculated(self):
        """An agent may quote only these."""
        text = recorded_cloud.told(found())['text']
        self.assertIn('(calculated)', ' '.join(text['answer']))
        self.assertIn('was not simulated', text['calculated'])
        self.assertEqual(recorded_cloud.told(found(switching_off={**found()['switching_off'], 'saving_percent': None}))['text']['calculated'], 'Every energy is simulated.')

    def test_the_main_number_of_spec_is_in_every_credit(self):
        for text in (recorded_cloud.credit(), *recorded_cloud.captions(), ' '.join(recorded_cloud.sources())):
            self.assertRegex(text, 'SPECpower_ssj®2008.*11,790 overall ssj_ops/watt')
        for part in 'https://www.spec.org/power_ssj2008/results/res2017q3/', 'read 2027-01-01', 'Copyright © 2007-2017', 'permission of SPEC':
            self.assertIn(part, recorded_cloud.credit())


class CurveTest(unittest.TestCase):
    """Two lines over the days, which nobody needs colours for."""
    rows = [[[(0, 14 * DAY)]] * 140 + [[(0, 7 * DAY)]] * 20, [[(0, 14 * DAY)]] * 140 + [[(0, 3 * DAY)]] * 20]

    def drawn(self, width=80, height=14, signs='halves', lines=None, **more):
        rows, first = picture.servers({'signs': signs}, width, height, 14 * DAY, lines or self.rows, **more)
        return [''.join(text for text, _ in row) for row in rows], first, rows

    def test_the_lines_and_the_area_between_them(self):
        text, first, rows = self.drawn(moved=' (Drain)')
        self.assertEqual(first, 140)
        self.assertEqual(text[0], 'Servers in use  ─── without moves   ━━━ with moves (Drain)   ░░░ saved')
        self.assertIn('━', text[-3])            # 140 servers stand on the line of 140.
        self.assertTrue(text[-3].startswith(' 140 ┤'))
        plot = [line[6:] for line in text[1:-2]]
        self.assertLessEqual({line.index('░') - plot[0].index('┓') for line in plot if '░' in line}, {1, 2})
        self.assertEqual({tone for row in rows for _, tone in row}, {'text', 'muted', 'high', 'saving'})
        days = text[-1].split()
        self.assertEqual((days[0], days[-2:]), ('0', ['day', '14']))
        self.assertEqual(len(text[-1]), 80)

    def test_the_numbers_of_the_scale_are_equally_far_apart_in_every_size(self):
        for height in range(6, 50):
            text, _, _ = self.drawn(height=height)
            self.assertLessEqual(len(text), height)
            places = [(y, int(line[:4])) for y, line in enumerate(text[1:-2]) if line[:4].strip()]
            steps = {(below[0] - above[0], above[1] - below[1]) for above, below in zip(places, places[1:])}
            self.assertEqual(len(steps), 1, (height, places))
            self.assertGreaterEqual(len(text), .6 * height, height)

    def test_no_sign_outside_of_ascii_and_every_line_as_wide_as_the_window(self):
        text, _, _ = self.drawn(signs='letters')
        self.assertTrue(all(line.isascii() for line in text))
        self.assertIn('---', text[0])
        self.assertIn('===', text[0])
        for width in 1, 6, 20, 55, 200:
            for height in 1, 3, 9:
                text, _, _ = self.drawn(width, height)
                self.assertEqual({len(line) for line in text[1:-2]}, {max(7, width)})

    def test_one_line_and_servers_that_never_change(self):
        text, first, _ = self.drawn(lines=[[[(0, 14 * DAY)]] * 7])
        self.assertNotIn('with moves', text[0].replace('without', ''))
        self.assertLessEqual(first, 7)
        self.assertNotIn('░', ''.join(text))

    def test_no_saving_is_shown_if_moving_saved_nothing(self):
        for signs in 'halves', 'letters':
            text, _, rows = self.drawn(signs=signs, less=False)
            self.assertIn('with moves', text[0])
            self.assertNotIn('saved', text[0])
            self.assertNotIn('saving', {tone for row in rows for _, tone in row})
        self.assertTrue(recorded_cloud.less(found(), 'Drain'))
        for saving in None, 0, -2:
            self.assertFalse(recorded_cloud.less(found(moving=[{'algorithm': 'Drain', 'saving_percent': saving}]), 'Drain'))

    def test_the_legend_is_whole_in_a_narrow_window(self):
        for width in range(26, 120):
            legend = self.drawn(width, moved=' (Drain)')[0][0]
            self.assertLessEqual(len(legend), width)
            self.assertTrue(legend.endswith('saved'))
        self.assertIn('with moves', self.drawn(34)[0][0])

    def test_a_calm_area_keeps_the_width(self):
        _, _, rows = self.drawn()
        calm = picture.filled(rows, None, '#123456')
        self.assertEqual([sum(len(text) for text, *_ in row) for row in calm], [sum(len(text) for text, _ in row) for row in rows])
        self.assertEqual({text.strip() for row in calm for text, _, ground in row if ground}, {''})


class PlacesTest(unittest.IsolatedAsyncioTestCase):
    """One run of the stand-in engine, seen in the terminal, in the app, in JSON and in the report."""
    def setUp(self):
        fixture = test_dynamic_runner.DynamicRunnerTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        document = few_days('off', replanners=['None', 'Drain'], replan_every_ms=12 * HOUR, max_moves_per_round=1000, move_price_j_per_gib=0, trace={'file': 'traces/vms.csv'})
        path = fixture.write(document, workload())
        ours = patch.object(recorded_cloud, 'TRACE_SHA256', hashlib.sha256((path.parent/'traces/vms.csv').read_bytes()).hexdigest())
        ours.start()
        self.addCleanup(ours.stop)
        code, self.printed, self.folder, _ = fixture.run_with('complete', '--config', str(path))
        self.assertEqual(code, 0)
        self.run_directory, = (path.parent for path in self.folder.rglob('run.json'))

    def test_the_same_words_in_every_place(self):
        facts = self.result()['recorded_cloud']
        answer = [recorded_cloud.title(facts), *recorded_cloud.answer(facts), recorded_cloud.use(facts)]
        self.assertEqual(facts['text']['answer'], recorded_cloud.answer(facts))
        self.assertEqual((facts['switching_off']['calculated_from_this_run'], facts['switching_off']['simulated']), (True, False))
        self.assertGreater(facts['switching_off']['saving_percent'], 10)
        self.assertGreater(facts['moving'][0]['moves'], 0)
        shell = test_lattora_shell.ShellTests()
        shell.folder, shell.options = self.folder, self.options()
        self.addCleanup(shell.doCleanups)
        flat = lambda text: ' '.join(text.split())
        for columns in 61, 81, 121:
            text = test_lattora_shell.COLOUR.sub('', shell.shown(columns, COLUMNS=str(columns))[0].rpartition('\x1b[?25h')[2])
            self.assertLessEqual(max(map(len, text.splitlines())), columns)
            for sentence in answer:
                self.assertIn(flat(sentence), flat(text))
            for part in 'All stay on', recorded_cloud.CALCULATED, 'against all on', 'against no moves', 'VMs moved (Drain)', 'CC-BY 4.0', 'max_w=170', '11,790 overall ssj_ops/watt':
                self.assertIn(part, flat(text))
            command = [line.strip() for line in text.splitlines() if '--profile' in line or '--set' in line]
            self.assertTrue(all(line.endswith(' \\') for line in command[:-1]), command)           # A copy of these lines is one command.
        printed = '\n'.join(recorded_cloud.lines(facts))
        self.assertIn(printed, self.printed)           # With --plain, in a pipe and in a simple terminal.
        self.assertIn(printed, (self.folder/'summary.txt').read_text(encoding='utf-8'))
        report = self.folder.parent/'report'
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run_report.main([str(self.run_directory), '--output', str(report)]), 0)
        text = (report/'report.md').read_text(encoding='utf-8')
        short, rest = text.split('## What saves power')
        for sentence in answer:
            self.assertIn(sentence, short.replace('**', ''))
        self.assertNotIn('NO_CLAIM', short)
        self.assertIn('NO_CLAIM', rest)
        for part in (*recorded_cloud.sources(), '| All stay on |', recorded_cloud.CALCULATED):
            self.assertIn(part, rest)
        drawn = (report/'report.html').read_text(encoding='utf-8')
        self.assertNotIn('your own trace', text)
        self.assertIn('--preset recorded-cloud', rest)
        for title in 'Servers in use over 14 days', 'How full the servers in use were on each day':
            self.assertIn(f'aria-label="{title}"', drawn)
        self.assertEqual(len((report/'tables/servers_in_use.csv').read_text().splitlines()), 1 + 2 * 14 * 24)
        self.assertEqual(len((report/'tables/fullness.csv').read_text().splitlines()), 15)

    def result(self):
        return runs.dynamic_result(runs.read(self.folder), 100)

    def options(self):
        return Namespace(profile='dynamic', preset=None, changes=[], heap_mib=1024, dynamic_options=Namespace(resolved={'name': 'case'}))

    async def test_the_app_says_the_same(self):
        facts = self.result()['recorded_cloud']
        flat = lambda text: ' '.join(text.split())
        for size in (120, 40), (100, 30), (80, 40), (80, 24), (40, 20), (45, 14):
            app = Workbench(self.folder.parent)
            async with app.run_test(size=size) as pilot:
                app.push_screen(Run(runs.read(self.folder)))
                while not (isinstance(app.screen, Run) and app.screen.key):
                    await pilot.pause(.02)
                await pilot.pause(.1)
                page, lattice = app.screen, app.screen.query_one(Lattice)
                self.assertEqual(flat(words(page, '#w-title')), recorded_cloud.title(facts))
                said, side = flat(words(page)), flat(words(page, '#w-side-text'))
                small = {recorded_cloud.fullness_text(facts), recorded_cloud.spare(facts), recorded_cloud.SAMPLE} if size[0] < 60 else ()         # There the energy needs the room.
                for sentence in recorded_cloud.answer(facts):
                    if sentence not in small:
                        self.assertIn(flat(sentence), said)
                self.assertIn('10 %', said)
                self.assertIn('40 servers that are all alike', said)
                if size == (45, 14):            # No room for a single way: then there is no heading without them.
                    self.assertFalse(page.query_one('#w-side').display)
                    continue
                for part in 'Energy in 14 days', 'All stay on', 'VMs moved (Drain)', 'calculated':
                    self.assertIn(part, side)
                self.assertEqual(lattice.display, size[1] >= 30)
                if lattice.display:
                    drawn = [''.join(part[0] for part in row) for row in lattice.paint(lattice.size.width, lattice.size.height)]
                    self.assertIn('without moves', drawn[0])
                    self.assertIn('saved', drawn[0])
                    self.assertIn('11,790 overall ssj_ops/watt', flat(words(page, '#w-caption')))
                    self.assertLessEqual(len(drawn), lattice.size.height)
                    self.assertLessEqual(max(map(len, drawn)), lattice.size.width)
                    await pilot.press('right')              # Without moves there is one line, on the same scale.
                    await pilot.pause(.1)
                    other = [''.join(part[0] for part in row) for row in lattice.paint(lattice.size.width, lattice.size.height)]
                    self.assertNotIn('saved', other[0])
                    self.assertEqual([row[:6] for row in drawn[1:]], [row[:6] for row in other[1:]])
                    busy, page.scene.reach = picture.busy, (140, 160)
                    with patch.object(picture, 'busy', lambda *given: [140 + value for value in busy(*given)]):       # What the scale leaves out is said directly below the days.
                        page.draw()
                        lattice.swept = 0         # It is drawn from left to right.
                        drawn = [''.join(part[0] for part in row) for row in lattice.paint(lattice.size.width, lattice.size.height)]
                    self.assertRegex(drawn[-3], '─{20}$')
                    self.assertEqual('The scale starts at 140 servers, not at 0.', drawn[-1])
                    self.assertLessEqual(len(drawn), lattice.size.height)

    def test_other_vms_have_no_such_answer(self):
        with patch.object(recorded_cloud, 'TRACE_SHA256', '0' * 64):
            self.assertNotIn('recorded_cloud', self.result())


if __name__ == '__main__':
    unittest.main()
