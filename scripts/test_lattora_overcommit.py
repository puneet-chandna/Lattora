"""CPU overcommit on the screen: the picture has the real limits, and no window hides what the numbers assume."""
from argparse import Namespace
import os
import re
import textwrap
import unittest
from unittest.mock import patch

from textual.widgets import Input

import cloudsim
import cpu_sharing
from lattora_cases import CPU_USE, Scene
from lattora_details import Details
from lattora_json import Failure
from lattora_pages import Home, Runs
from lattora_palette import COLOURS
import lattora_picture as picture
from lattora_run_page import Run
import lattora_run_text as words
import lattora_runs as runs
from lattora_settings import Settings
import lattora_shell
from lattora_widgets import Lattice
from lattora_workbench import Workbench
import test_lattora_app
from test_lattora_app import words as said

VM = {'pes': 6, 'mips_per_pe': 2000}
SIZES = (120, 34), (100, 28), (80, 24), (60, 18)


def shared(ratio, use):
    return {'overcommit': {'cpu': ratio}, 'workload': {'utilization': use, 'release_seconds': 0.0}}


def drawn(app):
    """What stands in the window, as one line of words."""
    return ' '.join(' '.join(''.join(part.text for part in line) for line in app.screen._compositor.render_strips()).split())


class Base(unittest.IsolatedAsyncioTestCase):
    asyncSetUp, until = test_lattora_app.ScreenTests.asyncSetUp, test_lattora_app.ScreenTests.until
    until_page_of = test_lattora_app.ScreenTests.until_page_of

    def made(self, places, **more):
        """The folder of a finished run of two VMs with 6 cores each. The first two hosts have 8 cores, the others 16."""
        names = list(dict.fromkeys(name for _, name in places))
        given = {'placement': {'file': 'now.csv'}} if 'Given' in names else {}
        return test_lattora_app.ScreenTests.scenario_run(self, places, [{**VM, 'label': 'db'}, {**VM, 'label': 'web'}], algorithms=names, **given, **more)

    def scene(self, *given, **more):
        scene = Scene(runs.read(self.made(*given, **more)))
        self.assertIsNone(scene.problem and scene.problem.message)
        return scene


class PictureTests(Base):
    def test_no_block_is_outside_its_host_and_the_line_begins_at_the_last_real_core(self):
        scene = self.scene({(0, 'FirstFit'): [0, 0]}, **shared(1.5, .4))
        case = scene.cases[scene.best()]
        self.assertEqual(case.resources()[0], 'cores')
        placement = case.placement('cores')
        self.assertEqual((placement.capacity, placement.sizes), ([12, 12, 24, 24], [6, 6]))
        for columns, rows in ((70, 20), (52, 6), (30, 8)):
            now = picture.Picture()
            now.show(placement, columns, rows, 0, False)
            self.assertTrue(now.beside())
            for x, y, width, height, _, host in now.boxes.values():
                tower = now.towers[host]
                self.assertGreaterEqual(y, tower.foot - tower.height)
                self.assertLessEqual(y + height, tower.foot)
            canvas = now.draw({**COLOURS['cloudsim'], 'signs': 'halves'}, 60)
            tower = now.towers[0]
            beside = [y for y in range(tower.foot - tower.height, tower.foot) if canvas.points[y][tower.x + tower.width] != canvas.ground]
            self.assertTrue(beside)
            self.assertEqual(beside[0], tower.foot - tower.height)
            self.assertAlmostEqual(len(beside) / tower.height, 1 / 3, delta=2.1 / tower.height, msg='four of the twelve cores are not real')

    def test_the_watts_below_the_hosts_are_those_of_the_headline(self):
        for more in (shared(1.5, .4), shared(3, .16), shared(1, .4), {}):
            scene = self.scene({(0, 'FirstFit'): [0, 1], (0, 'BestFit'): [2, 2]}, **more)
            for key, case in scene.cases.items():
                self.assertAlmostEqual(sum(case.watts()), scene.power_of(key), 6)

    def test_the_scarcest_is_the_one_that_ends_first(self):
        names = lambda **more: next(iter(self.scene({(0, 'FirstFit'): [0, 1]}, **more).cases.values())).resources()
        self.assertEqual(names(**shared(1.5, .4))[0], 'cores')
        self.assertEqual(names(**shared(1.5, 1))[0], CPU_USE)
        self.assertEqual(set(names()), {'memory', 'cores', 'network', 'disk'}, 'nothing new without the keys')

    def test_one_host_in_words(self):
        case = next(iter(self.scene({(0, 'FirstFit'): [0, 0]}, **shared(1.5, .4)).cases.values()))
        self.assertEqual(case.host(0), 'Host 1   160 W   CPU 60 %   12 cores promised, 8 real   memory 4 of 16 GiB')
        case = next(iter(self.scene({(0, 'FirstFit'): [0, 1]}, **shared(1, .4)).cases.values()))
        self.assertEqual(case.host(0), 'Host 1   130 W   CPU 30 %   cores 6 of 8   memory 2 of 16 GiB')
        case = next(iter(self.scene({(0, 'FirstFit'): [0, 1]}).cases.values()))
        self.assertEqual(case.host(0), 'Host 1   175 W   memory 2 of 16 GiB   cores 6 of 8   network 0.1 of 1 Gbit/s')
        self.assertEqual(case.placement('cores').real, [])

    def test_a_low_picture_loses_its_names_before_its_hosts(self):
        found = picture.towers([4] * 4, 60, 3)
        self.assertEqual((len(found), {tower.label for tower in found}), (4, {None}))
        self.assertIsNotNone(picture.towers([4] * 4, 60, 5)[0].label)


class PageTests(Base):
    async def opened(self, folder, size):
        self.app = Workbench(folder.parent)
        return self.app.run_test(size=size)

    async def test_every_window_shows_what_the_numbers_assume_and_every_warning(self):
        given = {(0, 'FirstFit'): [0, 1], (0, 'BestFit'): [2, 2], (0, 'Given'): [0, 0]}
        for ratio, use, places in ((1.5, .4, given), (4.5, 1, {(0, name): [0, 1] for name in ('FirstFit', 'BestFit', 'Given')}), (1, .4, {(0, 'FirstFit'): [0, 1], (0, 'BestFit'): [2, 2]})):
            folder = self.made(places, **shared(ratio, use))
            cpu = Scene(runs.read(folder)).cpu
            for size in (*SIZES, (150, 50)):
                with self.subTest(ratio=ratio, size=size):
                    async with await self.opened(folder, size) as pilot:
                        await self.until_page_of(self.app, pilot, Home)
                        self.app.open_run(folder)
                        page = await self.until_page_of(self.app, pilot, Run)
                        await self.until(pilot, lambda: page.scene and 'Checked by' in drawn(self.app))
                        for _ in places:
                            await pilot.press('right')
                            await self.until(pilot, lambda: 'Checked by' in drawn(self.app))
                            seen = drawn(self.app)
                            short, whole = (all(text in seen for text, _ in words.assumed(cpu, form)) for form in (True, False))
                            self.assertTrue(whole if size == (150, 50) and ratio != 4.5 else short if size[0] < 100 or ratio == 4.5 else short or whole, seen)
                            self.assertNotIn('more: see the details', seen)

    async def test_words_that_lose_their_room_are_written_again(self):
        folder = self.made({(0, 'FirstFit'): [0, 1], (0, 'BestFit'): [0, 1]}, **shared(4.5, 1))
        async with await self.opened(folder, (100, 28)) as pilot:
            await self.until_page_of(self.app, pilot, Home)
            self.app.open_run(folder)
            page = await self.until_page_of(self.app, pilot, Run)
            await self.until(pilot, lambda: page.scene and 'Checked by' in drawn(self.app))
            await pilot.pause()
            text = page.query_one('#w-text')
            text.update(text.content + '\nmore' * 3)          # At any later time, as on a computer that is slow to lay the page out.
            await self.until(pilot, lambda: 'more more more' in drawn(self.app) and 'Checked by' in drawn(self.app))

    async def test_the_caption_tells_what_the_line_is_only_where_there_is_one(self):
        for more, there in ((shared(1.5, .4), True), ({}, False)):
            folder = self.made({(0, 'FirstFit'): [0, 1]}, **more)
            for size in SIZES[:3]:
                async with await self.opened(folder, size) as pilot:
                    await self.until_page_of(self.app, pilot, Home)
                    self.app.open_run(folder)
                    page = await self.until_page_of(self.app, pilot, Run)
                    await self.until(pilot, lambda: page.scene and 'Blocks are VMs' in drawn(self.app))
                    self.assertEqual('The line beside a host: what is above its real cores.' in drawn(self.app), there)
                    await pilot.press('m')
                    await self.until(pilot, lambda: ('as tall as their CPU use' if there else 'as tall as their') in drawn(self.app))
                    self.assertNotIn('The line beside', drawn(self.app))

    async def test_the_list_the_start_and_the_details_say_it_too(self):
        folder = self.made({(0, 'FirstFit'): [0, 1], (0, 'Given'): [0, 1]}, **shared(4.5, 1))
        for size in SIZES:
            async with await self.opened(folder, size) as pilot:
                home = await self.until_page_of(self.app, pilot, Home)
                await self.until(pilot, lambda: home.scene)
                await pilot.pause()
                self.assertEqual(home.max_scroll_y, 0)
                for turn in range(2):
                    caption = str(home.query_one('#w-caption').content)
                    self.assertIn(caption.split()[0], ('FirstFit', 'Your'))
                    self.assertLessEqual(len(caption), size[0] - 4)
                    self.assertTrue('overcommit 4.5:1' in caption if size[0] >= 80 else ' W' not in caption or 'overcommit' in caption, caption)
                    if size[0] >= 100:
                        self.assertIn('100 % CPU, overcommit 4.5:1', caption)
                    home.next_case()
                await pilot.press('r')
                await self.until_page_of(self.app, pilot, Runs)
                await self.until(pilot, lambda: 'vercommit 4.5:1' in drawn(self.app))
                self.app.details(runs.read(folder))
                page = await self.until_page_of(self.app, pilot, Details)
                await self.until(pilot, lambda: page.found)
                text = ' '.join(said(page, '#w-words').split())
                for part in (cpu_sharing.sentence(self.cpu(folder)), *cpu_sharing.warnings(self.cpu(folder))):
                    self.assertIn(' '.join(part.split()), text)

    @staticmethod
    def cpu(folder):
        return Scene(runs.read(folder)).cpu

    def visible(self, page):
        """The words of the settings that stand in the window as a whole."""
        found = []
        for name, frame in (('#w-text', '#w-form'), ('#w-caption', None)):
            part = page.query_one(name)
            if part.region.height and part.region.bottom <= (page.query_one(frame).region.bottom if frame else page.size.height):
                text = said(page, name, part.size.width)
                found += text.split() if len(text.rstrip().splitlines()) <= part.size.height else ['(cut off)']
        return ' '.join(found)

    async def test_a_page_that_was_too_high_for_a_moment_has_all_its_room_again(self):
        async with self.app.run_test(size=(80, 24)) as pilot:
            await self.until_page_of(self.app, pilot, Home)
            await pilot.press('n', 'e')
            page = await self.until_page_of(self.app, pilot, Settings)
            await self.until(pilot, lambda: page.plan)
            page.query_one('#field-overcommit', Input).value = '4.5'
            await self.until(pilot, lambda: page.plan['data'].get('overcommit_cpu') == 4.5)
            caption = page.query_one('#w-caption')
            caption.styles.height = 20
            await pilot.pause()
            caption.styles.height = None
            await self.until(pilot, lambda: 'overcommit helps only slower VM cores.' in self.visible(page))

    async def test_a_computer_with_little_memory_or_disk_says_so_in_every_window(self):
        preview = cloudsim.preview
        with patch('cloudsim.preview', lambda options: {**preview(options), 'memory_evidence': {'usable_memory_bytes': 2761 << 20}}), patch('lattora_commands.shutil.disk_usage', return_value=Namespace(free=5 << 20)):
            for size in SIZES:
                for value in ('1', '4.5'):
                    self.app = Workbench(self.root/'results')
                    async with self.app.run_test(size=size) as pilot:
                        await self.until_page_of(self.app, pilot, Home)
                        await pilot.press('n', 'e')
                        page = await self.until_page_of(self.app, pilot, Settings)
                        page.query_one('#field-overcommit', Input).value = value
                        with self.subTest(size=size, overcommit=value):
                            await self.until(pilot, lambda: page.plan and page.plan['data'].get('overcommit_cpu', 1) == float(value) and all(re.search(part, self.visible(page)) for part in ('Too little memory: 2,761 of 3,072 MiB|Only 2761 MiB of memory is free', 'Too little disk: 5 of 10 MiB|Only 5 MiB of disk is free')))
                            if value != '1':
                                await self.until(pilot, lambda: 'At 100 % load, overcommit helps only slower VM cores.' in self.visible(page))
                            self.assertIn('esc back', drawn(self.app))

    async def test_the_settings_of_a_scenario_can_be_changed(self):
        with patch('lattora_workbench.prepare', return_value=(None, [])), patch('lattora_workbench.launch', side_effect=Failure('DISK_LOW', 'full')) as launch:
            for size in SIZES:
                self.app = Workbench(self.root/'results')
                async with self.app.run_test(size=size) as pilot:
                    await self.until_page_of(self.app, pilot, Home)
                    await pilot.press('n', 'e')
                    page = await self.until_page_of(self.app, pilot, Settings)
                    await self.until(pilot, lambda: page.plan)
                    self.assertNotIn('--set', page.arguments())
                    self.assertNotIn('vercommit 1', drawn(self.app).replace('CPU overcommit 1', ''))
                    page.query_one('#field-overcommit', Input).value = '4.5'
                    await self.until(pilot, lambda: 'At 100 % load, overcommit helps only slower VM cores.' in self.visible(page))
                    self.assertIn(cpu_sharing.brief(page.cpu()), self.visible(page))
                    self.assertIn('Above 4:1, real VMs often wait for a core.', self.visible(page))
                    page.query_one('#field-use', Input).value = '0.333'
                    await self.until(pilot, lambda: page.problem)
                    self.assertEqual(page.wrong(), 'use')
                    await self.until(pilot, lambda: 'CPU use of a VM must be a number from 0.01 to 1' in self.visible(page))
                    page.query_one('#field-overcommit', Input).value = '17'
                    await self.until(pilot, lambda: page.problem and page.wrong() == 'overcommit' and 'CPU overcommit must be a number from 1 to 16' in self.visible(page))
                    page.query_one('#field-overcommit', Input).value = '1.5'
                    page.query_one('#field-use', Input).value = '0.4'
                    await self.until(pilot, lambda: page.plan and not page.problem and 'vercommit 1.5:1' in self.visible(page))
                    await pilot.press('enter')
                    page = await self.until_page_of(self.app, pilot, Run)
                    self.assertIn('  40 % CPU, overcommit 1.5:1.', page.plan)
                options = cloudsim.parse_args(launch.call_args.args[1])
                self.assertEqual(options.changes, ['overcommit.cpu=1.5', 'workload.utilization=0.4'])
                self.assertEqual(options.preset, 'heterogeneous-hosts')


class TextTests(Base):
    def test_the_short_words_say_the_same_and_fit_in_the_smallest_window(self):
        for ratio, use in ((100, 40), (101, 100), (150, 40), (1600, 100), (437, 7)):
            cpu = cpu_sharing.of(ratio, use)
            short, long = cpu_sharing.brief(cpu), cpu_sharing.sentence(cpu)
            self.assertLessEqual(len(textwrap.wrap(short, 56)), 2)
            for part in (f'{use} %', 'eaks', 'not simulated', *((f'{cpu_sharing.ratio(cpu)}:1', 'eal VMs may be slower', 'switching') if ratio > 100 else ())):
                self.assertIn(part, short)
                self.assertIn(part, long)
            found = cpu_sharing.brief_warnings(cpu)
            self.assertEqual(len(found), len(cpu_sharing.warnings(cpu)))
            self.assertTrue(all(len(text) <= 56 for text in found))
            self.assertLessEqual(len(cpu_sharing.label(cpu)), 33, 'the plan has 36 columns')
        self.assertEqual((words.assumed(None), cpu_sharing.brief_warnings(None)), ([], []))

    def test_what_is_missing_is_what_was_counted(self):
        says = lambda message: words.trouble(runs.Failure('INFEASIBLE', message))
        found = says('replication 0 total pes demand 606 exceeds total host pes capacity 456 at overcommit.cpu 1.5')
        self.assertEqual((found.said, found.bars), ('All hosts together have too few cores, also with overcommit 1.5:1.', [('The VMs need', 606, '606 cores'), ('May be promised', 456, '456 cores')]))
        found = says('replication 0 total mips demand 192000 exceeds total host mips capacity 153600 at utilization 0.4')
        self.assertEqual((found.said, found.bars), ('All hosts together have too little computing power for VMs at 40 % CPU load.', [('The VMs use', 192000, '192,000 MIPS'), ('The hosts have', 153600, '153,600 MIPS')]))
        found = says('replication 0 total ram_mib demand 4096 exceeds total host ram_mib capacity 2048')
        self.assertEqual((found.said, found.bars), ('All hosts together have too little memory.', [('The VMs need', 4096, '4.0 GiB'), ('The hosts have', 2048, '2.0 GiB')]))

    def test_a_key_keeps_its_name(self):
        self.assertEqual(words.sentence('overcommit.cpu must be a number'), 'overcommit.cpu must be a number.')
        self.assertEqual(words.sentence('the file is empty.'), 'The file is empty.')

    def test_lattora_run_says_all_of_it_below_its_picture(self):
        folder = self.made({(0, 'FirstFit'): [0, 1], (0, 'Given'): [0, 1]}, **shared(4.5, 1))
        plain = self.made({(0, 'FirstFit'): [0, 1], (0, 'Given'): [0, 1]})
        for made, there in ((folder, True), (plain, False)):
            out = test_lattora_app.Terminal()
            with patch.dict('os.environ', {'TERM': 'xterm-256color', 'COLORTERM': 'truecolor', 'LANG': 'C.UTF-8', 'LC_ALL': ''}), patch('shutil.get_terminal_size', return_value=os.terminal_size((80, 30))):
                shell = lattora_shell.Shell(Namespace(profile='scenario', preset=None, changes=[], heap_mib=1024, scenario_options=Namespace(resolved={'name': 'own'})), out)
                shell.result(runs.read(made))
            text = ' '.join(re.sub(r'\x1b\[[0-9;?]*[a-zA-Z]', '', out.getvalue()).split())
            cpu = cpu_sharing.of(450, 100)
            for part in (cpu_sharing.sentence(cpu), *cpu_sharing.warnings(cpu)):
                self.assertEqual(part in text, there, part)


if __name__ == '__main__':
    unittest.main()
