"""A placement of the user that overloads hosts: which ones and by how much is found at a glance, and it never looks as if it had watts."""
from argparse import Namespace
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from textual.widgets import Input

import cloudsim
from lattora_cases import CPU_USE, Scene
from lattora_details import Details
from lattora_follow import Following
from lattora_json import Failure
from lattora_names import both_ends
from lattora_pages import Home, Runs
from lattora_palette import COLOURS
import lattora_picture as picture
from lattora_run_page import Run
import lattora_run_text as words
import lattora_runs as runs
from lattora_settings import Settings
import lattora_shell
from lattora_widgets import Keys
from lattora_workbench import Workbench
import test_lattora_app
from test_lattora_app import words as said
import test_lattora_overcommit
from test_lattora_overcommit import drawn, shared
from test_lattora_placement import config

LARGE = {'pes': 8, 'mips_per_pe': 2000, 'ram_mib': 1024}
NAMES = [f'esx{number:02}' for number in range(1, 13)]
HOST = {'pes': 16, 'mips_per_pe': 2000, 'ram_mib': 65536, 'bw_mbps': 10000, 'storage_mib': 1000000, 'idle_w': 100, 'max_w': 300}
PLAIN = {**COLOURS['cloudsim'], 'signs': 'halves', 'grey': False}


class Base(test_lattora_overcommit.Base):
    def crowded(self, given, others=('FirstFit',), use=.8, vms=None, hosts=NAMES, good=None, **more):
        """The folder of a run in which the placement of the user puts the VMs on these hosts. Every VM needs half of the cores of a host, and 40 % of its CPU at `use` .8."""
        vms = vms or [{**LARGE, 'label': f'vm{number}'} for number in range(len(given))]
        kinds = [{**HOST, 'count': len(hosts), 'names': list(hosts)}] if hosts else [{**HOST, 'count': 12}]
        places = {**{(0, name): good or [number // 2 for number in range(len(given))] for name in others}, (0, 'Given'): given}
        if others == ('None found',):
            others, places = ('FirstFit',), {(0, 'FirstFit'): None, (0, 'Given'): given}
        return test_lattora_app.ScreenTests.scenario_run(self, places, vms, algorithms=[*others, 'Given'], hosts=kinds, placement={'file': 'now.csv', 'cpu_overload': 4}, **{**shared(4, use), **more})

    def seen(self, folder):
        scene = Scene(runs.read(folder))
        self.assertIsNone(scene.problem and scene.problem.message)
        return scene, scene.cases[scene.best()]


# The needs are 160 %, 120 % and 80 % on esx02, esx05 and esx01; 120 % on esx07 too.
CROWDED = [1, 1, 1, 1, 4, 4, 4, 0, 0, 6, 6, 6]


class PictureTests(Base):
    def test_no_watts_and_the_worst_first(self):
        scene, case = self.seen(self.crowded(CROWDED))
        self.assertEqual((case.algorithm, case.watts(), scene.power_of(scene.best()), scene.energy_of(scene.best())), ('Given', [], None, None))
        self.assertEqual([(case.called(host), *case.load[host]) for host in case.worst], [('esx02', 160, 62), ('esx05', 120, 83), ('esx07', 120, 83)])
        self.assertEqual(case.load[0], (80, 100))
        self.assertEqual(case.host(1), 'esx02   CPU 160 %, the VMs get 62 % of that   32 cores promised, 16 real   memory 4 of 64 GiB')
        self.assertNotIn(' W', case.host(0))
        self.assertEqual({key[2]: other.resources()[0] for key, other in scene.cases.items()}, {'FirstFit': CPU_USE, 'Given': CPU_USE}, 'the same picture for all of them')
        self.assertEqual([case.placement(name).crowded for name in case.resources()[:2]], [True, False])

    def test_a_host_never_grows_and_what_it_does_not_have_is_seen_with_every_kind_of_signs(self):
        placement = self.seen(self.crowded(CROWDED))[1].placement(CPU_USE)
        for signs, sign in (('halves', '▒'), ('colours', '▒'), ('shades', '!'), ('letters', '!')):
            for columns, rows in ((110, 20), (60, 12), (30, 8), (14, 3)):
                with self.subTest(signs=signs, columns=columns):
                    now = picture.Picture()
                    now.show(placement, columns, rows, 0, False)
                    canvas = now.draw({**PLAIN, 'signs': signs}, 60)
                    list(canvas.lines())
                    marked = {(row, column) for (row, column), (character, *_) in canvas.words.items() if character == sign}
                    for host, tower in enumerate(now.towers):
                        inside = {row for row, column in marked if tower.x // 2 <= column < tower.x // 2 + max(1, tower.width // 2) and 8 * row + 8 > tower.foot - tower.height and 8 * row < tower.foot}
                        whole = -(-tower.height // 8)
                        self.assertEqual(bool(inside), placement.load[host] > 100)
                        if whole > 1 and inside:
                            self.assertLess(len(inside), whole, 'the VMs are seen too')
                            self.assertAlmostEqual(len(inside) / whole, 1 - 100 / placement.load[host], delta=1.01 / whole)
                    self.assertTrue(all(any(8 * row + 8 > tower.foot - tower.height and 8 * row < tower.foot for tower in now.towers) for row, _ in marked), 'nothing is above a host')
        self.assertEqual(picture.missing_sign({**PLAIN, 'grey': True}), '!')

    def test_the_exact_percent_stands_below_every_overloaded_host_that_has_room(self):
        placement = self.seen(self.crowded(CROWDED))[1].placement(CPU_USE)
        for columns, form in ((160, '160 %'), (72, '160%')):
            now = picture.Picture()
            now.show(placement, columns, 9, 0, False)
            rows = {}
            for (row, column), (character, colour, _) in now.draw(PLAIN, 60).words.items():
                rows.setdefault(row, {})[column] = character, colour
            tower = now.towers[1]
            text = ''.join(rows[tower.label].get(column, ' ')[0] for column in range(tower.x // 2, (tower.x + tower.width) // 2))
            self.assertIn(form, text)
            self.assertEqual({rows[tower.label][tower.x // 2 + text.index('160')][1]}, {PLAIN['error']})

    def test_too_many_hosts_for_towers(self):
        """The tile of an overloaded host has another colour and a sign, and one for several hosts says it if one of them is overloaded."""
        placement = picture.Placement([10] * 300, [9, 15], [0, 7], load=[90, *[0] * 6, 150, *[0] * 292], crowded=True)
        for columns, rows, tile in ((40, 9, 7), (30, 4, None)):
            now = picture.Picture()
            now.show(placement, columns, rows, 0, False)
            self.assertIsNone(now.towers)
            canvas = now.draw(PLAIN, 60)
            self.assertTrue(any(PLAIN['error'] in line for line in canvas.points))
        now.show(placement, 90, 11, 0, False)
        if now.towers is None:
            self.assertEqual({'!'}, {character for character, *_ in now.draw(PLAIN, 60).words.values()})

    def test_the_sign_waits_until_the_vms_have_landed(self):
        now, placement = picture.Picture(), self.seen(self.crowded(CROWDED))[1].placement(CPU_USE)
        now.show(placement, 110, 20, 0)
        self.assertNotIn('▒', str(now.draw(PLAIN, .2).words))
        self.assertTrue(now.moving(now.landed - .01))
        self.assertIn('▒', str(now.draw(PLAIN, now.landed).words))


class TextTests(Base):
    def test_the_answer_for_every_kind_of_overload(self):
        rounding = [{'pes': 1, 'mips_per_pe': 1008, 'ram_mib': 16} for _ in range(32)]         # 604.8 MIPS are 608 after the rounding: 32 of them need 19,354 of 19,360, and 19,456 after it.
        rounded = {'hosts': [{**HOST, 'count': 2, 'mips_per_pe': 1210}]}
        for folder, title, facts in (
                (self.crowded([1, 1, 1, 0]), 'Your placement overloads 1 of 12 hosts',
                 'The VMs on esx02 need 120 % of its CPU and get 83 % of that. Your placement has no watts and no energy, because an overloaded host looks cheaper than it is. '
                 'FirstFit found the best placement without overload: 2 hosts, 520 W.'),
                (self.crowded(CROWDED), 'Your placement overloads 3 of 12 hosts', 'The worst is esx02: its VMs need 160 % of its CPU and get 62 % of that. '),
                (self.crowded([1, 1, 1, 0], ()), 'Your placement overloads 1 of 12 hosts', ' Add another algorithm, such as FirstFit, to see what a placement without overload needs.'),
                (self.crowded([1, 1, 1, 0], ('None found',)), 'Your placement overloads 1 of 12 hosts', ' No algorithm found a placement without overload, but that is no proof that none exists.'),
                (self.crowded([1, 1, 1, 0], hosts=None), 'Your placement overloads 1 of 12 hosts', 'The VMs on Host 2 (id 1) need 120 % '),
                (test_lattora_app.ScreenTests.scenario_run(self, {(0, 'FirstFit'): [vm // 16 for vm in range(32)], (0, 'Given'): [0] * 32}, rounding, algorithms=['FirstFit', 'Given'], **rounded,
                                                           placement={'file': 'now.csv', 'cpu_overload': 2}, **shared(2, .6)),
                 'Your placement has 1 of 2 hosts at its limit, only through the rounding',
                 'No host is overloaded: the VMs on Host 1 (id 0) really need 99.97 % of its CPU. But Lattora rounds what each core needs up to a multiple of 8 MIPS, so it cannot simulate your placement')):
            with self.subTest(title=title, facts=facts):
                scene, case = self.seen(folder)
                for short in (False, True):
                    found = words.headline(scene, None, short)
                    self.assertEqual(found[0], title)
                    if not short:
                        self.assertIn(facts, found[1])
                    self.assertIn('o watts', found[1])
                    self.assertNotIn('Given', ' '.join(found))
                heading, rows, lost, _ = words.comparison(scene, scene.best())
                self.assertNotIn('Given', [row[0] for row in rows])
                self.assertEqual(lost[0][0], 'Given')
                self.assertIn('so it has no energy', lost[0][1])
                self.assertEqual(words.checked(scene, scene.best())[2], 'Your placement is not simulated.')
        self.assertEqual((case.worst, case.full, case.load[0]), ([], [0], (100, 100)))

    def test_only_a_run_with_a_search_says_that_it_was_repeated(self):
        for algorithm, said, more in (('BestFit', 'Every placement was checked again.', {}), ('HO', 'Every search was repeated.', {'optimizer': {'population': 4, 'iterations': 2}})):
            with self.subTest(algorithm=algorithm):
                scene, _ = self.seen(test_lattora_app.ScreenTests.scenario_run(self, {(0, 'FirstFit'): [0, 0], (0, algorithm): [0, 0]}, algorithms=['FirstFit', algorithm], **more))
                scene.result['claims']['replay'] = 'full'
                self.assertEqual(words.checked(scene)[1], said)

    def test_bars_show_the_same_part_that_every_host_has(self):
        for worst in (101, 160, 400):
            for percent in (100, 101, 140, worst):
                for width in (4, 10, 37):
                    bar = words.load_bar(min(percent, worst), worst, width, PLAIN)
                    self.assertEqual(bar.cell_len, width)
                    has, more = (sum(len(bar.plain[part.start:part.end]) for part in bar.spans if part.style == colour) for colour in (PLAIN['low'], PLAIN['error']))
                    self.assertAlmostEqual(has, width * 100 / worst, delta=1)
                    self.assertEqual(more > 0, percent > 100)
        self.assertIn('!', words.load_bar(150, 160, 20, {**PLAIN, 'grey': True}).plain)

    def test_every_algorithm_is_compared_as_if_the_placement_was_not_there(self):
        """Also with several sets: the overloaded one has no energy in any of them, so it takes none of them away."""
        vms, places = [{**LARGE} for _ in range(4)], {}
        for number in range(3):
            places |= {(number, 'FirstFit'): [0, 0, 1, 1], (number, 'BestFit'): [0, 1, 2, 3], (number, 'Given'): [0, 0, 0, 1]}
        folder = test_lattora_app.ScreenTests.scenario_run(self, places, vms, algorithms=['FirstFit', 'BestFit', 'Given'], replications=3, hosts=[{**HOST, 'count': 4}],
                                                           placement={'file': 'now.csv', 'cpu_overload': 2}, **shared(2, .8))
        scene = self.seen(folder)[0]
        fair = scene.fair('own')
        self.assertEqual((fair.of, fair.sets, [name for name, *_ in fair.rows]), (3, [0, 1, 2], ['FirstFit', 'BestFit']))
        self.assertEqual(words.comparison(scene, scene.best())[0], 'Energy, mean of 3 workloads')

    def test_a_record_that_does_not_agree_is_no_result(self):
        folder = self.crowded([1, 1, 1, 0])
        with patch('lattora_cases.overloads', return_value={}):
            problem = Scene(runs.read(folder)).problem
        self.assertEqual(problem.code, 'VALIDATION_FAILED')

    def test_hosts_that_are_too_small_together_are_named_with_the_reason(self):
        problem = Failure('INFEASIBLE', 'replication 0 total mips demand 200 exceeds total host mips capacity 100', fix='Use more hosts. Your placement (Given) overloads 1 of 2 hosts: the VMs on esx1 need 200 % of its CPU.')
        self.assertIn('Your placement overloads 1 of 2 hosts: the VMs on esx1 need 200 % of its CPU.', words.trouble(problem).said)
        self.assertNotIn('Your placement', words.trouble(Failure('INFEASIBLE', problem.message, fix='Use more hosts.')).said)
        # If only the rounding is too much, nobody reads that the hosts are too small.
        problem = Failure('INFEASIBLE', 'The VMs really need 2 % of the CPU of all hosts together, but after the rounding to 8 MIPS for each core it is too much, so Lattora finds no placement: '
                          'replication 0 total mips demand 16 exceeds total host mips capacity 8 at utilization 0.01', fix='Use more hosts. Your placement (Given) overloads no host, but 1 of 1 hosts is at its '
                          'limit only through the rounding: Lattora rounds.', more={'overloaded_hosts': [], 'hosts_at_limit': [{'id': 0, 'cpu_percent': 2, 'vms_get_percent': 100}]})
        found = words.trouble(problem)
        self.assertEqual('Only the rounding is too much for these hosts', found.title)
        self.assertEqual('The VMs really need 2 % of the CPU of all hosts together, but after the rounding to 8 MIPS for each core it is too much, so Lattora finds no placement. '
                         'Your placement overloads no host, but 1 of 1 hosts is at its limit only through the rounding.', found.said)
        self.assertEqual('After rounding', found.bars[0][0])
        self.assertRegex(words.hosts_text(found, PLAIN, 60).plain, r'^Host 1 \(id 0\) .+ 2 %  at its limit$')


class PageTests(Base):
    async def test_every_window_names_the_worst_hosts_with_their_percent(self):
        folder = self.crowded([host for host in range(12) for _ in range(2 + (host % 3 > 0) + (host in (4, 7)))], hosts=[f'esx{number:02}' for number in range(1, 25)])
        for size in ((120, 34), (80, 24), (60, 18)):
            with self.subTest(size=size):
                self.app = Workbench(folder.parent)
                async with self.app.run_test(size=size) as pilot:
                    await self.until_page_of(self.app, pilot, Home)
                    self.app.open_run(folder)
                    page = await self.until_page_of(self.app, pilot, Run)
                    await self.until(pilot, lambda: page.scene and 'Checked by' in drawn(self.app))
                    text = drawn(self.app)
                    self.assertIn('Your placement overloads 8 of 24 hosts', text)
                    self.assertIn('Overloaded hosts, the worst first', text)
                    side = said(page, '#w-side-text')
                    self.assertLess(side.index('esx05'), side.index('esx08'))
                    self.assertLess(side.index('esx08'), side.index('esx02'))
                    self.assertRegex(side, r'esx05 .* 160 %\n')
                    self.assertTrue('4 more: see the details' in side if size[0] < 100 else 'more' not in side, side)
                    self.assertNotRegex(side, r'\d W|kJ|least|no placement')
                    await pilot.press('right')
                    await self.until(pilot, lambda: 'FirstFit uses 17 of' in drawn(self.app))
                    await self.until(pilot, lambda: 'Checked by' in drawn(self.app))
                    self.assertIn('Your placement: overloads 8 hosts, so it has no energy', drawn(self.app))
                    await pilot.press('e')
                    page = await self.until_page_of(self.app, pilot, Details)
                    await self.until(pilot, lambda: page.found)
                    text = said(page, '#w-words')
                    self.assertRegex(text, r'Your placement +0 +overloaded')
                    self.assertRegex(text, r'esx05 +160 % +62 %\n')

    async def test_a_placement_that_cannot_run_shows_every_overloaded_host(self):
        """No folder has them, so the page has all of them, the worst first."""
        size = {'ram_mib': 1024, 'bw_mbps': 10, 'storage_mib': 100}
        kind = {'pes': 8, 'mips_per_pe': 2400, 'ram_mib': 262144, 'bw_mbps': 100000, 'storage_mib': 9000000, 'idle_w': 150, 'max_w': 350}
        names = [f'esx{number:02}' for number in range(40)]
        place = [host for host in range(40) for _ in range(5 + (host == 33) + (host == 7) * 2)]
        config = {'config_version': 1, 'name': 'full', 'master_seed': 1, 'replications': 1, 'algorithms': ['FirstFit', 'Given'], 'hosts': [{**kind, 'count': 40, 'names': names}],
                  'vms': [{'count': len(place), 'pes': 2, 'mips_per_pe': 2400, 'length_seconds': 60, **size}], **shared(4, .9), 'placement': {'file': 'now.csv', 'cpu_overload': 4}}
        (self.root/'now.csv').write_text('vm_id,host\n' + ''.join(f'{vm},{names[host]}\n' for vm, host in enumerate(place)))
        (self.root/'full.json').write_text(json.dumps(config))
        for columns, lines in ((120, 60), (80, 24), (60, 16)):
            self.app = Workbench(self.root/'results')
            with self.subTest(columns=columns, lines=lines), patch('lattora_workbench.launch') as launch:
                async with self.app.run_test(size=(columns, lines)) as pilot:
                    await self.until_page_of(self.app, pilot, Home)
                    self.app.start_arguments(['--profile', 'scenario', '--config', str(self.root/'full.json'), '--output-dir', str(self.root/'results')], 'full')
                    page = await self.until_page_of(self.app, pilot, Run)
                    await self.until(pilot, lambda: page.problem and said(page, '#w-over-text'))
                    launch.assert_not_called()
                    text, over = said(page, '#w-over-text'), page.query_one('#w-over')
                    self.assertEqual(['esx07', 'esx33', *(name for name in names if name not in ('esx07', 'esx33'))], [line.split()[0] for line in text.splitlines()])
                    self.assertRegex(text.splitlines()[0], r'^esx07 .+ 158 %  get  63 %$')
                    self.assertIn('Your placement overloads 40 of 40 hosts.', said(page, '#w-text'))
                    self.assertNotIn('more', said(page, '#w-text').partition('What helps')[0])
                    await self.until(pilot, lambda: over.size.height)
                    self.assertGreaterEqual(over.size.height, 40 if lines == 60 else 3)
                    if lines < 60:
                        await self.until(pilot, lambda: ('↑↓', 'all hosts', 'workload(1)') in page.query_one(Keys).keys)
                        for key, at in (('down', 1), ('up', 0), ('pagedown', over.size.height - 1), ('home', 0), ('end', 40 - over.size.height)):
                            await pilot.press(key)
                            await self.until(pilot, lambda: over.scroll_offset.y == at)
                    else:
                        self.assertNotIn('all hosts', [label for _, label, _ in page.query_one(Keys).keys])

    def test_hosts_with_long_names_can_be_told_apart(self):
        names = [f'datacenter-east-production-{number:02}' for number in (1, 2)]
        for width, wanted in ((92, names), (74, names), (48, [both_ends(name, 21) for name in names])):
            lines = words.hosts_text(Namespace(hosts=[(name, 150, 67) for name in names]), PLAIN, width).plain.splitlines()
            self.assertEqual([line.split()[0] for line in lines], wanted)
            self.assertLessEqual(max(map(len, lines)), width)
        self.assertEqual([both_ends(name, 16) for name in names], ['datac…duction-01', 'datac…duction-02'])

    async def test_no_floor_is_warm_without_watts(self):
        """Neither the picture nor the words below it promise power, with every measure."""
        folder = self.crowded([1, 1, 1, 0])
        self.app = Workbench(folder.parent)
        async with self.app.run_test(size=(120, 34)) as pilot:
            await self.until_page_of(self.app, pilot, Home)
            self.app.open_run(folder)
            page = await self.until_page_of(self.app, pilot, Run)
            await self.until(pilot, lambda: 'is CPU that a host does not have' in said(page, '#w-caption'))
            for _ in page.scene.cases[page.key].resources()[1:]:
                await pilot.press('m')
                await pilot.pause()
                self.assertIn('Dark is off.', said(page, '#w-caption'))
                self.assertNotIn('Warm', said(page, '#w-caption'))
            await pilot.press('right')
            await self.until(pilot, lambda: 'Warm is power' in said(page, '#w-caption'))

    async def test_the_start_and_the_list_say_it_too(self):
        folder = self.crowded(CROWDED)
        self.app = Workbench(folder.parent)
        self.app.motion = False
        async with self.app.run_test(size=(110, 32)) as pilot:
            home = await self.until_page_of(self.app, pilot, Home)
            await self.until(pilot, lambda: home.scene)
            await pilot.pause()
            self.assertIn('hosts   3 overloaded', said(home, '#w-caption'))
            await pilot.press('r')
            page = await self.until_page_of(self.app, pilot, Runs)
            await self.until(pilot, lambda: 'overloads 3 of 12' in said(page, '#w-title'))
            self.assertIn('no watts', said(page))

    async def test_a_run_of_nothing_but_the_placement_simulates_nothing(self):
        folder = self.crowded([1, 1, 1, 0], ())
        self.app = Workbench(folder.parent)
        async with self.app.run_test(size=(100, 60)) as pilot:
            await self.until_page_of(self.app, pilot, Home)
            self.app.push_screen(Details(runs.read(folder)))
            page = await self.until_page_of(self.app, pilot, Details)
            await self.until(pilot, lambda: page.found)
            self.assertNotIn('finished its work', said(page, '#w-words'))

    async def test_the_settings_of_a_file_have_the_field_only_with_a_placement(self):
        folder = Path(tempfile.mkdtemp(dir=self.root))
        vms = [{**LARGE, 'label': f'vm{number}'} for number in range(4)]
        (folder/'now.csv').write_text('vm,host_id\nvm0,0\nvm1,0\nvm2,0\nvm3,1\n')
        for name, more in (('own', {'algorithms': ['FirstFit', 'Given'], 'placement': {'file': 'now.csv'}}), ('none', {'algorithms': ['FirstFit']})):
            (folder/f'{name}.json').write_text(json.dumps({**config(vms, hosts=[{**HOST, 'count': 2}], **shared(2, .8)), **more}))
        self.app = app = Workbench(folder/'results')
        async with app.run_test(size=(110, 34)) as pilot:
            await self.until_page_of(app, pilot, Home)
            app.adjust_file(folder/'none.json')
            page = await self.until_page_of(app, pilot, Settings)
            self.assertEqual((page.names()[:3], page.query_one('#field-overcommit', Input).value), (('overcommit', 'use', 'limit'), '2'))
            app.pop_screen()
            page = Run(None, 'own')
            page.arguments = [*app.preset_arguments('scenario', ''), '--config', str(folder/'own.json')]
            page.fail(Failure('CONFIG_INVALID', 'placement does not fit: ..., set placement.cpu_overload to at least 1.2'))
            app.open_page(page)
            await self.until_page_of(app, pilot, Run)
            self.assertIn('press e to set it', said(page))
            await pilot.press('e')
            page = await self.until_page_of(app, pilot, Settings)
            await self.until(pilot, lambda: page.problem)
            self.assertIn('set CPU overload to at least 1.2', said(page))
            self.assertEqual(page.wrong(), 'overload')
            field = page.query_one('#field-overload', Input)
            field.focus()
            field.value = '1.5'
            await self.until(pilot, lambda: page.plan and not page.problem)
            await pilot.pause()
            self.assertIn('Your placement overloads 1 of 2 hosts: host 0 with 120 %.', said(page))
            self.assertIn('1 to 4. An overloaded host is only calculated, never simulated.', said(page, '#w-caption'))
            arguments = page.arguments()
            self.assertEqual([value for value in arguments if '=' in value], ['placement.cpu_overload=1.5'], 'only what is not in the file')
            self.assertEqual(cloudsim.parse_args(arguments).scenario_options.resolved['placement']['cpu_overload'], 1.5)
            await pilot.resize_terminal(60, 18)
            await self.until(pilot, lambda: 'overloads 1 of 2 hosts' in said(page, '#w-caption'))
            field.value = '5'
            await self.until(pilot, lambda: page.problem)

    async def test_a_file_without_settings(self):
        folder = Path(tempfile.mkdtemp(dir=self.root))
        self.app = app = Workbench(folder/'results')
        async with app.run_test(size=(100, 30)) as pilot:
            await self.until_page_of(app, pilot, Home)
            for text in ('', '[]', '{', '7', '{"replanners": []}', '[' * 100_000):
                (folder/'x.json').write_text(text)
                self.assertFalse(app.adjust_file(folder/'x.json'))
            self.assertFalse(app.adjust_file(folder/'gone.json'))
            (folder/'x.json').write_text('{"placement": 7, "overcommit": {"cpu": [1]}, "workload": []}')
            app.adjust_file(folder/'x.json')
            page = await self.until_page_of(app, pilot, Settings)
            await self.until(pilot, lambda: page.problem)
            self.assertIn('overload', page.names())


class LiveTests(Base):
    def test_a_working_run_counts_and_shows_the_placement_without_watts(self):
        folder = self.crowded([1, 1, 1, 0])
        run = next(path.parent for path in folder.rglob('run.json'))
        (run/'progress.json').write_text(json.dumps({'expected_cases': 3, 'successful_cases': 1, 'no_placement_cases': 0, 'overloaded_cases': 1, 'expected_evaluations': 9, 'completed_evaluations': 2, 'current_case': None}))
        now = Following(folder, 'scenario')
        now.look()
        self.assertEqual((now.done, now.total), (2, 3))
        key = next(key for key in now.power if key[2] == 'Given')
        self.assertIsNone(now.power[key])
        self.assertEqual(now.case(key).load[1], (120, 83))
        (run/'progress.json').write_text(json.dumps({'expected_cases': 3, 'successful_cases': 2, 'overloaded_cases': 2}))
        now.look()
        self.assertEqual(now.done, 2, 'more than all is no progress')

    async def test_the_page_draws_it(self):
        folder = self.crowded([1, 1, 1, 0])
        run = next(path.parent for path in folder.rglob('run.json'))
        rows = (run/'raw/cases.csv').read_text().splitlines()
        (run/'raw/cases.csv').write_text('\n'.join(row for row in rows if 'RUN_OK' not in row) + '\n')
        (run/'progress.json').write_text(json.dumps({'expected_cases': 2, 'successful_cases': 0, 'overloaded_cases': 1, 'expected_evaluations': 9, 'completed_evaluations': 1, 'current_case': None}))
        name = rows[1].split(',')[rows[0].split(',').index('scenario')]
        (run/'raw/evaluations.csv').write_text(f'scenario,replication,algorithm,evaluation,best_power_w\n{name},0,HO,1,900\n{name},0,HO,2,800\n')
        (folder/'runner.json').write_text(json.dumps({**json.loads((folder/'runner.json').read_text()), 'status': 'production', 'exit_code': None}))
        record = runs.read(folder)
        self.app = Workbench(self.root/'results')
        async with self.app.run_test(size=(100, 30)) as pilot:
            await self.until_page_of(self.app, pilot, Home)
            with patch('lattora_run_page.runs.works', return_value=True):
                page = Run(record)
                self.app.open_page(page)
                await self.until_page_of(self.app, pilot, Run)
                await self.until(pilot, lambda: 'Your placement uses 2 of 12 hosts   1 host overloaded' in said(page, '#w-caption'))
                self.assertRegex(said(page, '#w-side-text'), 'Your placement +no watts')


class ShellTests(Base):
    def test_the_picture_that_a_run_prints(self):
        folder = self.crowded(CROWDED)
        for env, sign in (({'COLORTERM': 'truecolor'}, '▒'), ({'NO_COLOR': '1'}, '!'), ({'LANG': 'C'}, ':'), ({'LANG': 'C', 'NO_COLOR': '1'}, '!')):
            with self.subTest(env=env), patch.dict(os.environ, {'TERM': 'xterm-256color', 'LANG': 'C.UTF-8', 'COLUMNS': '100', **env}, clear=True):
                out = test_lattora_app.Terminal()
                shell = lattora_shell.Shell(Namespace(profile='scenario', heap_mib=512, plain=False), out)
                shell.result(runs.read(folder))
                text = re.sub(r'\x1b\[[\d;]*m', '', out.getvalue())
                self.assertIn('Your placement overloads 3 of 12 hosts', text)
                self.assertIn(f'{sign} is CPU that a host does not have.', text)
                self.assertLess(text.index('esx02'), text.index('esx05'))
                self.assertIn('160 %', text)
                self.assertRegex(text, 'Your placement +overloads 3 hosts, so it has no energy')
                self.assertNotIn('0 W', text.replace('520 W', '').replace('560 W', ''))
