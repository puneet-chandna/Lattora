"""The picture of a placement, what a working run has written, and the screens of the workbench."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from textual.widgets import TabbedContent

from cloudsim_tui import CloudSimApp
import lattora_picture as picture
from lattora_follow import Table
from lattora_pages import Home, New, Reading
from lattora_palette import COLOURS, fit
from lattora_run_text import shortage
from lattora_widgets import Lattice
from lattora_workbench import Workbench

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

    def test_a_movement_ends_with_the_same_picture_as_no_movement(self):
        moving, still = picture.Picture(), picture.Picture()
        moving.show(placement([0, 0, 1, 1]), 60, 14, 0)
        moving.show(placement([1, 0, 0, 0]), 60, 14, 5)
        still.show(placement([1, 0, 0, 0]), 60, 14, 5, False)
        self.assertTrue(moving.moving(5.1))
        self.assertFalse(moving.moving(moving.end))
        self.assertNotEqual(*(list(one.draw(C, 5.1).lines()) for one in (moving, still)))
        self.assertEqual(*(list(one.draw(C, 60).lines()) for one in (moving, still)))

    def test_every_row_is_as_wide_as_the_canvas(self):
        drawn = picture.Picture()
        for hosts, size in ((3, (20, 5)), (100, (76, 12)), (4000, (76, 20))):
            drawn.show(picture.Placement([2] * hosts, [1] * hosts, list(range(hosts))), *size, 0, False)
            rows = list(drawn.draw(C, 1).lines())
            self.assertEqual(len(rows), size[1])
            self.assertEqual({sum(len(part[0]) for part in row) for row in rows}, {size[0]})

    def test_an_old_terminal_gets_grey_and_not_red_for_a_dark_brown(self):
        red, green, blue = (int(fit('#2a1f1b')[at:at + 2], 16) for at in (1, 3, 5))
        self.assertTrue(red == green == blue)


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

    def test_the_engine_says_what_is_missing(self):
        kind, need, there = shortage('replication 0 total ram_mib demand 8192 exceeds total host ram_mib capacity 4096')
        self.assertEqual((kind[0], need, there), ('memory', 8192, 4096))
        self.assertIsNone(shortage('Java is missing'))


class ScreenTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        for name in ('check_readiness', 'save_settings'):
            if hasattr(CloudSimApp, name):
                patcher = patch.object(CloudSimApp, name)
                patcher.start()
                self.addCleanup(patcher.stop)

    async def test_home_choice_help_and_back(self):
        app = Workbench(Path(self.folder.name))
        async with app.run_test(size=(120, 34)) as pilot:
            await pilot.pause(.3)
            self.assertIsInstance(app.screen, Home)
            self.assertEqual(len(app.screen.query_one(Lattice).placement.capacity), 18)
            await pilot.press('n')
            self.assertIsInstance(app.screen, New)
            await pilot.press('question_mark')
            self.assertIsInstance(app.screen, Reading)
            await pilot.press('escape', 'escape')
            self.assertIsInstance(app.screen, Home)
            await pilot.press('f5')
            self.assertEqual(app.query_one(TabbedContent).active, 'setup')
            await pilot.press('escape')
            self.assertIsInstance(app.screen, Home)

    async def test_a_preset_starts_the_worker_with_the_arguments_of_the_command_line(self):
        app = Workbench(Path(self.folder.name))
        with patch.object(CloudSimApp, 'begin') as begin:
            async with app.run_test(size=(80, 24)) as pilot:
                await pilot.pause(.2)
                app.checked = app.ready = True
                await pilot.press('enter')
                await pilot.pause()
                arguments = begin.call_args.args[1] if len(begin.call_args.args) > 1 else begin.call_args.args[0]
        self.assertIn('--preset', arguments)
        self.assertEqual(arguments[arguments.index('--preset') + 1], 'heterogeneous-hosts')
        self.assertEqual(app.parsed(arguments).profile, 'scenario')


if __name__ == '__main__':
    unittest.main()
