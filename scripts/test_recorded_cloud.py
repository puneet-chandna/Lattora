"""The preset `recorded-cloud`: its list of VMs, the measured server, and the program that makes the list from the published trace."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import dynamic_model as model
import dynamic_runner as runner
import recorded_cloud_checks as checks
import recorded_cloud_sample as sample

MEASURED = Path(runner.__file__).with_name('measured-server.json')
DAY = sample.DAY_MS


class RecordedCloudTest(unittest.TestCase):
    def database(self, folder, kinds, vms):
        """A tiny trace like the published one, as the download."""
        path, archive = Path(folder)/'small.sqlite', Path(folder)/'small.zip'
        with sqlite3.connect(path) as base:
            base.execute('create table vmType (id, vmTypeId, machineId, core, memory, hdd, ssd, nic)')
            base.execute('create table vm (vmId, tenantId, vmTypeId, priority, starttime, endtime)')
            base.executemany('insert into vmType values (0, ?, ?, ?, ?, null, ?, ?)', kinds)
            base.executemany('insert into vm values (?, 0, ?, 0, ?, ?)', vms)
        base.close()
        with zipfile.ZipFile(archive, 'w') as packed:
            packed.write(path, 'small.sqlite')
        return archive

    def test_what_is_taken_from_the_trace(self):
        kinds = [(1, sample.MACHINE, .025, .5, .25, .1), (2, sample.MACHINE, .0105, 1 / 1024, 1e-9, .0025), (3, sample.MACHINE + 1, .1, .1, .1, .1)]
        vms = [(7, 1, 1.5, 2.5), (1, 1, -3., 2.), (2, 2, -1., None), (3, 3, 1., 2.), (4, 1, 14., 15.), (5, 1, -2., -1.), (6, 1, 3., 14 - 1 / 25), (8, 1, 3., 14 - 1 / 23)]
        with tempfile.TemporaryDirectory() as folder:
            archive = self.database(folder, kinds, vms)
            with self.assertRaisesRegex(ValueError, 'not the file that was used'), sample.opened(archive):
                pass
            with patch.object(sample, 'ORIGINAL', sample.shared.sha256(archive)), sample.opened(archive) as base:
                rows, counts = sample.rows(base, share=1)
                week, _ = sample.rows(base, first_day=1, days=1, share=1)
        large, small = (25, 1, 131072, 4000, 1000000), (11, 1, 256, 100, 1)        # Parts are rounded up.
        self.assertEqual(rows, [(0, 0, 2 * DAY, *large), (1, 0, model.MAX_TIME_MS, *small), (2, DAY * 3 // 2, DAY, *large),
                                (3, 3 * DAY, 12 * DAY, *large),             # Ends 58 minutes before the last moment: runs past it.
                                (4, 3 * DAY, round((14 - 1 / 23) * DAY) - 3 * DAY, *large)])
        self.assertEqual(counts, {'too_large': 1, 'at_the_start': 2, 'end_moved': 1})
        self.assertEqual([row[1:3] for row in week], [(0, 2 * DAY), (0, model.MAX_TIME_MS), (DAY // 2, DAY)])        # The end of the first one is the end of this day.
        resolved = model.resolve(runner.preset_config('recorded-cloud'))
        self.assertEqual(len(model.parse_trace(sample.trace(rows), resolved)), 5)

    def test_samples_share_no_vm_and_together_are_the_trace(self):
        found = [number for vm in range(5000) for number in range(sample.SHARE) if sample.chosen(vm, number)]
        self.assertEqual(len(found), 5000)
        self.assertGreater(len(set(found)), 590)

    def test_the_list_of_the_preset(self):
        config = runner.preset_config('recorded-cloud')
        args = runner.parse_args(['--preset', 'recorded-cloud'])
        self.assertEqual((args.vms, args.trace_sha256), (8853, '88cb2999b6abb096767b0f7724f7afba390789001389c61b707aeac29f348c1f'))
        self.assertEqual({key: config['hosts'][0][key] for key in sample.SERVER}, sample.SERVER)
        self.assertEqual(config['horizon_ms'], sample.DAYS * DAY)
        ends = [row.arrival_ms + row.run_ms for row in model.parse_trace(args.trace, args.resolved)]
        self.assertFalse([end for end in ends if abs(end - config['horizon_ms']) < sample.EDGE_MS])

    def test_the_power_is_the_measured_one(self):
        measured, host = json.loads(MEASURED.read_text(encoding='utf-8')), runner.preset_config('recorded-cloud')['hosts'][0]
        self.assertEqual((host['idle_w'], host['max_w'], host['boot_w']), (round(measured['idle_w']), measured['watts_at_load_percent']['10'], measured['watts_at_load_percent']['10']))
        # The overall value of SPEC is the sum of all work by the sum of all power, so a typing error would show.
        watts, work = measured['watts_at_load_percent'], measured['ssj_ops_at_load_percent']
        self.assertEqual(list(watts), list(work))
        self.assertAlmostEqual(sum(work.values()) / (sum(watts.values()) + measured['idle_w']) / measured['overall_ssj_ops_per_watt'], 1, delta=.001)

    def test_a_list_of_the_user_is_not_the_one_of_the_preset(self):
        config = runner.preset_config('recorded-cloud')
        self.assertEqual(runner.bundled_trace('recorded-cloud', config), runner.RECORDED_PATH.parent)
        self.assertIsNone(runner.bundled_trace('recorded-cloud', {**config, 'trace': {'file': 'mine.csv'}}))
        self.assertIsNone(runner.bundled_trace('day-hosts-off', runner.preset_config('day-hosts-off')))
        self.assertIsNone(runner.bundled_trace(None, config))

    def test_the_numbers_of_the_checks_by_hand(self):
        hour = sample.EDGE_MS
        rows = [(0, 0, 48 * hour, 500, 1, 1, 1, 1), (1, 24 * hour, 12 * hour, 250, 1, 262144, 1, 1)]
        mean, peak = checks.need(rows, days=2)
        self.assertEqual(peak, (262144 + 1) / 262144)           # The memory decides, and one MiB is already taken.
        self.assertAlmostEqual(mean, (36 * .5 + 12 * peak) / 48)
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder)/'raw').mkdir()
            (Path(folder)/'raw/vms.csv').write_text(f'replanner,vm_id,placed_ms,end_ms,first_host\nNone,0,0,,3\nNone,1,{24 * hour},{36 * hour},3\nDrain,1,0,,4\n')
            self.assertEqual(checks.fullness(Path(folder), rows, {'horizon_ms': 48 * hour, 'hosts': [{'pes': 1000}]}), [50, 62.5])
            # On for 46 of 48 hours, and one hour of boot with 129 W: with idle power all the time it is 2 hours of 52 W more, and no boot.
            (Path(folder)/'raw/hosts.csv').write_text(f'replanner,on_ms,energy_boot_mj\nNone,{46 * hour},{129 * hour}\n')
            self.assertEqual(checks.always_on(Path(folder), {'None': {'energy_mj': 1000 * hour}}, {'horizon_ms': 48 * hour, 'hosts': [{'idle_w': 52}]}), (1000 - 129 + 2 * 52) * hour)
        self.assertEqual(checks.order({'None': {'energy_mj': 1000}, 'Drain': {'energy_mj': 980}, 'HO': {'energy_mj': 999}}, 1060), [['Drain'], ['HO', 'None'], ['always on']])


if __name__ == '__main__':
    unittest.main()
