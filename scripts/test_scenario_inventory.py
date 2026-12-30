import contextlib
import io
import json
from pathlib import Path
import shlex
import tempfile
import unittest

import lattora
import scenario_inventory as inventory
import scenario_runner as runner

VMS = '''label,count,pes,mips_per_pe,ram_mib,bw_mbps,storage_mib,length_seconds
db,,2,3000,8192,1000,100000,120
web,2,1,2000,4096,500,20000,60
'''
HOSTS = '''pes,mips_per_pe,ram_mib,bw_mbps,storage_mib,idle_w,max_w
4,2000,16384,10000,1000000,100,200
2,3000,8192,10000,1000000,50,110
'''


class InventoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def files(self, vms=VMS, hosts=HOSTS):
        for name, text in (('vms.csv', vms), ('hosts.csv', hosts)):
            (self.root/name).write_bytes(text if isinstance(text, bytes) else text.encode())
        return self.root/'vms.csv', self.root/'hosts.csv'

    def test_csv_files_become_the_documented_preset(self):
        vms, hosts = self.files()
        output, printed = self.root/'my scenario.json', io.StringIO()
        arguments = ['inventory', '--vms', str(vms), '--hosts', str(hosts), '--output', str(output),
                     '--name', 'known-answer-inventory']
        with contextlib.redirect_stdout(printed):
            self.assertEqual(lattora.main(arguments), 0)
        self.assertIn('3 VMs, 2 hosts', printed.getvalue())
        self.assertIn(str(output), shlex.split(printed.getvalue().partition('Next: ')[2]), 'the command can be copied')
        self.assertEqual(runner.resolve_config(runner.load_config(output)),
                         runner.resolve_config(runner.PRESETS['known-answer-inventory']))
        before = output.read_bytes()
        with contextlib.redirect_stderr(io.StringIO()) as error:
            self.assertEqual(lattora.main(arguments), 1)
        self.assertIn('File exists', error.getvalue())
        self.assertEqual(output.read_bytes(), before)

    def test_spreadsheet_exports_are_accepted(self):
        # A byte order mark, Windows line ends, quotes, padding, another column order and a blank last line.
        vms = '\ufeff' + '"length_seconds", pes,mips_per_pe,ram_mib,bw_mbps,storage_mib\r\n60," 1 ",1000,1024,100,1000\r\n\r\n'
        config, _ = inventory.build(*self.files(vms))
        self.assertEqual(config['vms'], [{'pes': 1, 'mips_per_pe': 1000, 'ram_mib': 1024, 'bw_mbps': 100,
                                          'storage_mib': 1000, 'length_seconds': 60}])

    def test_equal_neighbouring_hosts_share_a_class_and_keep_their_order(self):
        a, b = '4,2000,16384,10000,1000000,100,200\n', '2,3000,8192,10000,1000000,50,110\n'
        header = HOSTS.splitlines()[0]+'\n'
        config, resolved = inventory.build(*self.files(hosts=header+a+a+b+a))
        self.assertEqual([(entry['count'], entry['pes']) for entry in config['hosts']], [(2, 4), (1, 2), (1, 4)])
        self.assertEqual([entry['pes'] for entry in runner.generated_spec(resolved, 0)['inputs']['hosts']], [4, 4, 2, 4])
        with self.assertRaisesRegex(ValueError, '17 groups of equal hosts, but at most 16 .* consecutive rows'):
            inventory.build(*self.files(hosts=header+(a+b)*8+a))

    def test_bad_rows_are_rejected_by_row_and_column_before_anything_is_written(self):
        line = 'db,,2,3000,8192,1000,100000,120'
        for old, new, message in [
            (line, 'db,,2,3000,8192.5,1000,100000,120', r"vms\.csv row 2, ram_mib: must be a whole number, not '8192\.5'"),
            (line, 'db,,2,3000,"8,192",1000,100000,120', r"vms\.csv row 2, ram_mib: must be a whole number, not '8,192'"),
            (line, 'db,,2,3000,-1,1000,100000,120', r"vms\.csv row 2, ram_mib: must be a whole number, not '-1'"),
            (line, 'db,,2,3000,,1000,100000,120', r'vms\.csv row 2, ram_mib: the value is missing'),
            (line, 'db,,2,3000,8192,1000,100000', r'vms\.csv row 2: 7 cells, but the header has 8'),
            (line, 'db,,2,3001,8192,1000,100000,120', r'vms\.csv row 2, mips_per_pe: value 3001 must be a multiple of 8'),
            (line, 'db,,2,3000,32768,1000,100000,120',
             r'vms\.csv row 2, ram_mib: value 32768 exceeds every host class ram_mib \(16384\)'),
            ('web,2,', 'web,0,', r'vms\.csv row 3, count: must be an integer from 1 to 100000'),
            ('20000,60', '20000,1441', r'vms\.csv row 3, length_seconds: must be an integer from 1 to 1440'),
            ('web', 'w\tb', r'vms\.csv row 3, label: must be a string matching'),
            ('ram_mib', 'ram_gb', r'vms\.csv row 1: unknown column: ram_gb\. Columns are count, label, pes'),
            ('count', 'pes', r'vms\.csv row 1: duplicate column: pes'),
            (',length_seconds', '', r'vms\.csv row 1: missing column: length_seconds'),
            (line, '"db,,2,3000,8192,1000,100000,120', r'vms\.csv row 3: unexpected end of data'),
            (VMS, VMS.splitlines()[0], r'vms\.csv has no rows below the header'),
            (VMS, '', r'vms\.csv row 1: missing column'),
        ]:
            with self.subTest(message=message):
                self.assertIn(old, VMS)
                vms, hosts = self.files(VMS.replace(old, new, 1))
                with contextlib.redirect_stderr(io.StringIO()) as error:
                    self.assertEqual(lattora.main(['inventory', '--vms', str(vms), '--hosts', str(hosts),
                                                   '--output', str(self.root/'scenario.json')]), 1)
                self.assertRegex(error.getvalue(), message)
                self.assertFalse((self.root/'scenario.json').exists())
        with self.assertRaisesRegex(ValueError, r'hosts\.csv row 3, max_w: must be an integer from 50 to'):
            inventory.build(*self.files(hosts=HOSTS.replace('50,110', '50,49')))
        # Merging equal hosts must not hide a zero count.
        with self.assertRaisesRegex(ValueError, r'hosts\.csv row 3, count: must be an integer from 1 to 100000'):
            inventory.build(*self.files(hosts='count,'+HOSTS.splitlines()[0]+'\n1,4,3000,8192,1000,100000,1,2\n0,4,3000,8192,1000,100000,1,2\n'))
        with self.assertRaisesRegex(ValueError, r'vms\.csv must be UTF-8 text'):
            inventory.build(*self.files(VMS.replace('web', 'wéb').encode('latin-1')))


if __name__ == '__main__':
    unittest.main()
