"""Configurations from options: the listed limits are those of the readers, --set changes what it says, and a new file is right or not there."""
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import time
import unittest
from unittest.mock import MagicMock, patch

import cloudsim
import dynamic_model as model
import dynamic_runner as dynamic
import lattora_config as config
import lattora_runs as runs
import scenario_runner as scenario
from test_apart import setUpModule
import test_lattora_json
import test_lattora_runs
import test_scenario_inventory

BIG = scenario.INT_MAX
HOST = {'count': 1, 'pes': 1, 'mips_per_pe': 8, 'ram_mib': 1, 'bw_mbps': 1, 'storage_mib': 1, 'idle_w': 1, 'max_w': 10000}
SIZE = {key: HOST[key] for key in scenario.DEMANDS}
HOST_OPTION = 'count=2,pes=4,mips_per_pe=1000,ram_mib=8192,bw_mbps=1000,storage_mib=10000,idle_w=100,max_w=200'
VM_OPTION = 'pes=1,mips_per_pe=1000,ram_mib=1024,bw_mbps=100,storage_mib=1000,length_seconds=60'
MOVES = ',migration_mib_per_s=128,boot_ms=0,boot_w=0'
TRACE = ','.join(model.TRACE_FIELDS) + '\n0,0,40000,3,1000,1024,100,1000\n1,0,200000,1,1000,2048,100,1000\n2,0,200000,2,1000,4096,100,1000\n'


def accepts(profile, document, all_checks=True):
    try:
        found = scenario.parse_request(config.document_bytes(document))
        if profile == 'scenario':
            scenario.resolve_config(found)
        elif all_checks:
            dynamic.check_traces(model.resolve(found), '.')
        else:
            model.resolve(found)
        return True
    except scenario.ConfigError:
        return False


class SchemaTest(test_lattora_json.Call):
    def document(self, profile, path):
        """A small document in which the key at `path` can take each of its values."""
        if profile == 'dynamic':
            document = {'config_version': 1, 'name': 'a', 'master_seed': 1, 'replications': 1, 'horizon_ms': 1, 'unused_hosts': 'off', 'arrival_rule': 'Greedy',
                        'max_wait_ms': 0, 'replanners': ['None', 'Drain'], 'replan_every_ms': 1000, 'max_moves_per_round': 1, 'move_price_j_per_gib': 0,
                        'hosts': [{**HOST, 'migration_mib_per_s': 1, 'boot_ms': 0, 'boot_w': 0}],
                        'generate': {'vms': 1, 'gap_ms': [0], 'run_ms': [1], **{key: [value] for key, value in SIZE.items()}}}
            if path.startswith('optimizer'):
                document.update(replanners=['None', 'HO'], optimizer={'population': 2, 'iterations': 1})
            if path.startswith('generate'):
                document['hosts'][0].update({key: BIG for key in ('ram_mib', 'bw_mbps', 'storage_mib')})
                document['hosts'][0].update({'pes': 1, 'mips_per_pe': model.MAX_HOST_MIPS} if 'mips' in path else {'pes': model.MAX_HOST_MIPS, 'mips_per_pe': 1})
                document['generate']['mips_per_pe'] = [1]
            return document
        document = {'config_version': 1, 'name': 'a', 'master_seed': 1, 'replications': 1, 'algorithms': ['FirstFit'], 'hosts': [dict(HOST)],
                    'vms': {'count': 1, **{key: [value] for key, value in SIZE.items()}}, 'workload': {'length_seconds': [1], 'utilization': 1.0, 'release_seconds': 0.0}}
        if path.startswith('optimizer'):
            document.update(algorithms=['HO'], optimizer={'population': 2, 'iterations': 1})
        if path.startswith('vms'):
            document['hosts'][0].update({key: BIG for key in SIZE}, pes=scenario.LIMITS['MAX_HOST_PES'])
        if path.startswith('vms[]'):
            document.update(vms=[{**SIZE, 'length_seconds': 1}], workload={'utilization': 1.0, 'release_seconds': 0.0})
        if path == 'placement.cpu_overload':
            document.update(algorithms=['Given'], placement={'file': 'now.csv'})
        if path == 'workload.utilization':      # Every percent of this speed is a multiple of 8.
            document['hosts'][0]['mips_per_pe'], document['vms']['mips_per_pe'] = 800, [800]
        if path.startswith('objective.weights'):
            document['objective'] = {'kind': 'weighted', 'weights': {'power': 0.5, 'utilization': 0.5}}
        return document

    def tried(self, profile, key, value):
        """Does the reader take this value of the key?"""
        document = self.document(profile, key.path)
        if key.path == 'hosts[].mips_per_pe' or (profile, key.path) == ('dynamic', 'hosts[].pes'):      # The VM fits on the other host.
            document['hosts'].insert(0, {**document['hosts'][0], 'mips_per_pe': 1})
        config.put(document, profile, key.path.replace('[]', '.0'), json.dumps([value] if key.type in ('list', config.LISTED, config.DRAWN) and value is not None else value), '--set', set())
        if key.path == 'hosts[].idle_w':
            document['hosts'][0]['max_w'] = max(HOST['max_w'], value or 0) if profile == 'scenario' else HOST['max_w']
        if key.path.startswith('objective.weights') and value is not None:
            document['objective']['weights'].update({name: 1 - value for name in scenario.WEIGHT_KEYS if not key.path.endswith(name)})
        if key.path == 'replanners' and value not in (None, 'None'):
            document['replanners'].append('None')
        for listed, searches in (('algorithms', scenario.SEARCH_ALGORITHMS), ('replanners', model.SEARCHES)):
            if key.path == listed and value in searches:
                document['optimizer'] = {'population': 2, 'iterations': 1}
        if document.get('replanners') == ['None']:
            document = {name: entry for name, entry in document.items() if name not in model.REPLAN_BOUNDS}
        if key.path == 'algorithms' and value == 'Given':
            document['placement'] = {'file': 'now.csv'}
        if key.path == 'algorithms' and value is None:
            document['optimizer'] = {'population': 2, 'iterations': 1}
        if key.path == 'horizon_ms':
            document['replan_every_ms'] = 86400000
        if value == 'idle' and profile == 'dynamic':
            document['hosts'][0] = {name: entry for name, entry in document['hosts'][0].items() if name not in model.BOOT_BOUNDS}
        if value == 'weighted':
            document['objective']['weights'] = {'power': 0.5, 'utilization': 0.5}
        return accepts(profile, document, key.path != 'generate.gap_ms')

    def test_every_key_of_the_readers_is_listed(self):
        for profile, places in (('scenario', {'': scenario.TOP_KEYS, 'placement': ('file', 'cpu_overload'), 'overcommit': ('cpu',), 'hosts[]': (*scenario.HOST_KEYS, 'names'), 'objective': scenario.OBJECTIVE_KEYS, 'objective.weights': scenario.WEIGHT_KEYS,
                                              'optimizer': scenario.OPTIMIZER_KEYS, 'vms': ('count', *scenario.DEMANDS), 'vms[]': scenario.LISTED_KEYS, 'workload': scenario.WORKLOAD_KEYS}),
                                ('dynamic', {'': model.TOP_KEYS, 'hosts[]': (*model.HOST_BOUNDS, *model.BOOT_BOUNDS), 'optimizer': scenario.OPTIMIZER_KEYS, 'trace': ('file',),
                                             'generate': ('vms', *model.DRAWS)})):
            for place, keys in places.items():
                self.assertEqual(tuple(keys), config._below(profile, place), (profile, place))
            self.assertEqual({f'{place}.{key}'.strip('.') for place, keys in places.items() for key in keys}, {key.path for key in config.KEYS[profile]})

    def test_the_readers_accept_the_limits_and_refuse_what_is_beyond(self):
        for profile, keys in config.KEYS.items():
            for key in keys:
                if key.low is None:
                    continue
                step = key.step or (1 if key.type != 'number' else .5)
                for value, good in ((key.low, True), (key.high, True), (key.low - step, False), (key.high + step, False), *([(key.low + 1, False)] if key.step else [])):
                    with self.subTest(profile=profile, key=key.path, value=value):
                        self.assertEqual(good, self.tried(profile, key, value))

    def test_the_words_the_patterns_and_the_needed_keys(self):
        for profile, keys in config.KEYS.items():
            for key in keys:
                with self.subTest(profile=profile, key=key.path):
                    if key.values:
                        words = ('a' * 64, 'b') if isinstance(key.values, str) else key.values
                        self.assertEqual([True] * len(words), [self.tried(profile, key, word) for word in words])
                        self.assertFalse(self.tried(profile, key, 'a' * 65))
                    if key.required in ('yes', 'no'):
                        self.assertEqual(key.required == 'no', self.tried(profile, key, None))
                    if key.default is not None and '[]' not in key.path:
                        found = self.document(profile, key.path)
                        found.update({'algorithms': None, 'optimizer': {'population': 2, 'iterations': 1}} if key.path == 'algorithms' else {})
                        resolved = scenario.resolve_config(found) if profile == 'scenario' else model.resolve(found)
                        default = list(key.default) if isinstance(key.default, tuple) else key.default
                        self.assertEqual(default, {'kind': resolved[key.path]['kind']} if key.path == 'objective' else resolved[key.path])

    def test_what_the_text_says_about_the_two_difficult_keys(self):
        keys = {profile: {key.path: config.sentence(key) for key in rows} for profile, rows in config.KEYS.items()}
        self.assertTrue(keys['scenario']['vms.mips_per_pe'].startswith('list of 8 to '))
        document = self.document('scenario', 'vms.mips_per_pe')
        document['vms']['mips_per_pe'] = {'min': 8, 'max': 16}
        self.assertFalse(accepts('scenario', document), 'most numbers of a range are wrong')
        self.assertIn('only allowed if replanners has more than None', keys['dynamic']['migration_slowdown_percent'])

    def test_the_command_shows_every_key_and_a_valid_example(self):
        for profile in config.CONFIGURED:
            data, text = self.frame('config', 'schema', profile)[1]['data'], self.call('config', 'schema', profile)[1]
            self.assertTrue(accepts(profile, data['example']))
            self.assertEqual([key.path for key in config.KEYS[profile]], [row['path'] for row in data['keys']])
            for row in data['keys']:
                self.assertRegex(text, '(?m)^' + re.escape(row['path']) + ' ')
            self.assertEqual(data['example'], json.loads(text[text.index('\n{'):]))


class ChangeTest(unittest.TestCase):
    def test_values(self):
        for path, text, value in (('replications', '3', 3), ('name', 'web', 'web'), ('name', '7', '7'), ('name', '"web"', 'web'), ('name', 'null', None), ('hosts.0.count', '8', 8),
                                  ('hosts[0].count', '8', 8), ('algorithms', '["GA", "HO"]', ['GA', 'HO']), ('unused_hosts', 'a=b', 'a=b'), ('objective.kind', 'power', 'power'),
                                  ('objective.weights.power', '0.4', .4), ('vms.pes.1', '2', 2), ('vms.ram_mib', '{"min": 1, "max": 2}', {'min': 1, 'max': 2}),
                                  ('hosts.1', '{"count": 1}', {'count': 1}), ('hosts.1.count', '4', 4), ('name', '', '')):
            with self.subTest(path=path, text=text):
                found = config.change(scenario.preset_config('known-answer-feasible'), 'scenario', [f'{path}={text}'])
                for part in re.sub(r'\[(\d+)\]', r'.\1', path).split('.'):
                    found = found[int(part) if isinstance(found, list) else part]
                self.assertEqual((type(value), value), (type(found), found))
        empty = {'name': 'a'}
        config.change(empty, 'scenario', ['hosts.0.count=1', 'vms.0.pes=1', 'workload.length_seconds.min=5'])
        self.assertEqual({'name': 'a', 'hosts': [{'count': 1}], 'vms': [{'pes': 1}], 'workload': {'length_seconds': {'min': 5}}}, empty)
        self.assertEqual({'name': 'a', 'vms': {'pes': [1]}}, config.change({'name': 'a'}, 'scenario', ['vms.pes.0=1']))

    def test_a_wrong_path_names_the_keys_that_exist_there(self):
        for change, place, allowed in (('host.0.count=1', None, ', '.join(model.TOP_KEYS)), ('hosts.0.cuont=1', 'hosts[0]', ', '.join((*model.HOST_BOUNDS, *model.BOOT_BOUNDS))),
                                       ('hosts.count=1', 'hosts', '0 to 1'), ('hosts.2.count=1', 'hosts', '0 to 1'), ('hosts.-1.count=1', 'hosts', '0 to 1'),
                                       ('hosts.' + '9' * 5000 + '=1', 'hosts', '0 to 1'), ('hosts.0.count.x=1', 'hosts[0].count', None), ('replications.0=1', 'replications', None),
                                       ('optimizer.x=1', 'optimizer', 'population, iterations'), ('generate.gap_ms.mean=1', 'generate.gap_ms', 'min, max'), ('trace.path=a', 'trace', 'file'),
                                       ('hosts..count=1', 'hosts', '0 to 1'), ('.=1', None, ', '.join(model.TOP_KEYS))):
            with self.subTest(change=change[:40]), self.assertRaises(config.WrongKey) as caught:
                config.change(dynamic.preset_config('day-hosts-off'), 'dynamic', [change])
            self.assertEqual((place, allowed), (caught.exception.field, caught.exception.allowed))

    def test_broken_json_and_long_numbers_are_refused(self):
        for text in ('[None, Drain]', '{"min": 1', '[' * 100000, '[1] 2'):
            with self.subTest(text=text[:20]), self.assertRaisesRegex(scenario.ConfigError, '--set replanners: '):
                config.change({}, 'dynamic', ['replanners=' + text])
        found = scenario.parse_request(b'{"master_seed": 0.30000000000000000001}')
        with self.assertRaisesRegex(scenario.ConfigError, 'digits'):
            config.document_bytes(found)

    def test_a_change_that_changes_nothing_keeps_the_hash(self):
        for profile, name in (('scenario', 'known-answer-tight'), ('dynamic', 'day-planners')):
            seed = config.CONFIGURED[profile].preset_config(name)['master_seed']
            one, two = (cloudsim.parse_args(['--profile', profile, '--preset', name, *more]) for more in ([], ['--set', f'master_seed={seed}']))
            self.assertEqual(*(getattr(options, profile + '_options').config_sha256 for options in (one, two)))


class InputTest(test_lattora_json.Call):
    """--set and --config - of `run`, up to its plan."""
    def setUp(self):
        self.folder = self.folder_for_files()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.folder)

    def stdin(self, data, terminal=False):
        stream = io.TextIOWrapper(io.BytesIO(data))
        stream.isatty = lambda: terminal
        return patch('sys.stdin', stream)

    def plan(self, *arguments):
        return self.frame('run', *arguments, '--dry-run')[1]

    def test_changes_of_a_preset_and_a_file(self):
        found = self.plan('--profile', 'dynamic', '--preset', 'day-planners', '--set', 'hosts.0.count=8', '--set', 'replications=2', '--set', 'name=eight')
        self.assertEqual((8, 12, 'eight'), (found['data']['work']['hosts'], found['data']['work']['cases'], found['data']['name']))
        self.assertEqual(('preset:day-planners (changed)', ['hosts.0.count=8', 'replications=2', 'name=eight']), (found['data']['source'], found['data']['changes']))
        self.assertIn('--set hosts.0.count=8 --set replications=2', found['next'][0])
        (self.folder/'data').mkdir()
        (self.folder/'data/a.json').write_text(json.dumps(scenario.preset_config('known-answer-tight')))
        before = (self.folder/'data/a.json').read_bytes()
        found = self.plan('--profile', 'scenario', '--config', 'data/a.json', '--set=hosts.0.count=3')['data']
        self.assertEqual((3, 'data/a.json (changed)', 'known-answer-tight'), (found['work']['hosts'], found['source'], found['name']))
        self.assertEqual(before, (self.folder/'data/a.json').read_bytes())

    def test_the_reader_checks_the_changed_document(self):
        example = ['--profile', 'scenario', '--preset', 'known-answer-tight', '--set']
        found = self.refused('CONFIG_INVALID', 'run', *example, 'hosts.0.count=0')
        self.assertEqual('hosts[0].count', found['error']['field'])
        found = self.refused('CONFIG_INVALID', 'run', *example, 'hosts.0.cuont=1')
        self.assertEqual(('hosts[0]', ', '.join((*scenario.HOST_KEYS, 'names'))), (found['error']['field'], found['error']['allowed']))
        self.refused('INFEASIBLE', 'run', *example, 'hosts.0.count=1')
        code, output, errors = self.call('run', *example, 'hosts.0.cuont=1')
        self.assertEqual((2, ''), (code, output))
        self.assertIn('Keys there: count, pes', errors)

    def test_other_profiles_and_wrong_options(self):
        for arguments in (['--profile', 'stress', '--set', 'vms=3'], ['--profile', 'smoke', '--set', 'vms=3'], ['--profile', 'research', '--config', '-'],
                          ['--profile', 'stress', '--config', '-'], ['--profile', 'scenario', '--set', 'a=1'], ['--check', '--set', 'a=1'],
                          ['--profile', 'scenario', '--preset', 'known-answer-tight', '--set', 'name'], ['--profile', 'scenario', '--preset', 'known-answer-tight', '--set', '=1'],
                          ['--profile', 'scenario', '--preset', 'known-answer-tight', '--config', '-'], ['--profile', 'scenario', '--config', '-', '--config', '-']):
            with self.subTest(arguments=arguments), self.stdin(b'never read') as stream:
                self.refused('USAGE', 'run', *arguments)
                self.assertEqual(b'never read', stream.buffer.read())

    def test_a_configuration_from_stdin(self):
        data = scenario.request_bytes(scenario.preset_config('known-answer-tight'))
        with self.stdin(data):
            found = self.plan('--profile', 'scenario', '--config', '-')
        self.assertEqual(('stdin', 'known-answer-tight', []), (found['data']['source'], found['data']['name'], found['next']))
        with self.stdin(data):
            self.assertEqual(3, self.plan('--profile', 'scenario', '--config=-', '--set', 'hosts.0.count=3')['data']['work']['hosts'])
        for bad in (b'', b'\n', b'{"name": 1}', b'\xff', b'[' * 100000):
            for more in ([], ['--set', 'name=a']):
                with self.subTest(bad=bad[:9], more=more), self.stdin(bad):
                    self.refused('CONFIG_INVALID', 'run', '--profile', 'dynamic', '--config', '-', *more)
        big = scenario.request_bytes({**scenario.preset_config('known-answer-feasible'), 'algorithms': ['FirstFit'], 'optimizer': None, 'vms.count': 1})
        with self.stdin(big):
            self.refused('CONFIG_INVALID', 'run', '--profile', 'scenario', '--config', '-')

    def test_only_one_dash_is_stdin_and_a_dry_start_does_not_read_it(self):
        (self.folder/'-').write_text(json.dumps(scenario.preset_config('known-answer-tight')))
        with self.stdin(b'never read') as stream:
            self.assertEqual('known-answer-tight', self.plan('--profile', 'scenario', '--config', './-')['data']['name'])
            self.assertIn('--dry-run', self.refused('USAGE', 'start', '--profile', 'scenario', '--config', '-', '--dry-run')['error']['message'])
            self.assertEqual(b'never read', stream.buffer.read())
        self.assertEqual(str(self.folder/'-'), self.frame('config', 'new', 'scenario', '--preset', 'known-answer-tight', '--output', './-', '--replace')[1]['data']['file'])

    def test_a_number_with_very_many_digits(self):
        example = ['run', '--profile', 'scenario', '--preset', 'known-answer-tight', '--set']
        for key in ('utilization', 'release_seconds'):
            self.assertEqual('workload.' + key, self.refused('CONFIG_INVALID', *example, f'workload.{key}=' + '9' * 400)['error']['field'])

    def test_the_fix_says_how_to_remove_a_key(self):
        example = ['--profile', 'dynamic', '--preset', 'day-hosts-off', '--set', 'unused_hosts=idle']
        self.assertIn('--set KEY=null', self.refused('CONFIG_INVALID', 'run', *example)['error']['fix'])
        self.assertTrue(self.plan(*example, '--set', 'hosts.0.boot_ms=null', '--set', 'hosts.0.boot_w=null')['ok'])

    def test_a_terminal_and_a_closed_stdin_do_not_hang(self):
        for change in (self.stdin(b'x', terminal=True), patch('sys.stdin', None)):
            for command in ('run', 'start'):
                with change:
                    self.assertIn('pipe', self.refused('USAGE', command, '--profile', 'scenario', '--config', '-')['error']['message'])

    def test_a_command_that_needs_stdin_says_so(self):
        big = scenario.preset_config('known-answer-feasible')
        big['vms']['count'], big['hosts'][0]['count'] = 10000, 10000
        with self.stdin(scenario.request_bytes(big)), patch.object(cloudsim, 'execute', side_effect=AssertionError('started')):
            self.assertTrue(self.refused('CONFIRMATION_NEEDED', 'run', '--profile', 'scenario', '--config', '-')['error']['fix'].endswith('--yes with the same configuration on stdin'))

    def test_a_relative_trace(self):
        (self.folder/'data').mkdir()
        (self.folder/'data/vms.csv').write_text(TRACE)
        (self.folder/'vms.csv').write_text(TRACE.rsplit('\n', 2)[0] + '\n')
        document = {**dynamic.preset_config('day-hosts-off'), 'replications': 1, 'trace': {'file': 'vms.csv'}, 'generate': None}
        (self.folder/'data/a.json').write_text(json.dumps(document))
        self.assertEqual(3, self.plan('--profile', 'dynamic', '--config', 'data/a.json', '--set', 'horizon_ms=300000')['data']['work']['vms'], 'relative to the file')
        with self.stdin(json.dumps(document).encode()):
            self.assertEqual(2, self.plan('--profile', 'dynamic', '--config', '-')['data']['work']['vms'], 'relative to this folder')
        self.assertEqual(3, self.plan('--profile', 'dynamic', '--preset', 'day-hosts-off', '--set', 'generate=null', '--set', 'replications=1', '--set', 'trace.file=data/vms.csv')['data']['work']['vms'])
        self.refused('CONFIG_UNREADABLE', 'run', '--profile', 'dynamic', '--config', 'data/a.json', '--set', 'trace.file=none.csv')


class NewTest(test_lattora_json.Call):
    setUp = InputTest.setUp
    stdin = InputTest.stdin
    plan = InputTest.plan

    def new(self, *arguments):
        return self.frame('config', 'new', *arguments, '--output', 'a.json')[1]['data']

    def test_a_scenario_of_own_hosts_and_vms(self):
        made = self.new('scenario', '--name', 'web', '--host', HOST_OPTION, '--host', 'pes=8,' + HOST_OPTION.partition(',')[2].partition(',')[2], '--vm', 'count=5,label=42,' + VM_OPTION,
                        '--vm', VM_OPTION, '--set', 'replications=2')
        self.assertEqual((str(self.folder/'a.json'), 'scenario', 'web', 6, 3, 'yes'), tuple(made[key] for key in ('file', 'profile', 'name', 'vms', 'hosts', 'feasible')))
        self.assertEqual({'master_seed', 'algorithms', 'optimizer', 'unused_hosts', 'objective', 'hosts[1].count', 'vms[1].count'}, made['not_given'].keys())
        document = json.loads((self.folder/'a.json').read_text())
        self.assertEqual((42, 1, 2), (int(document['vms'][0]['label']), document['hosts'][1]['count'], document['replications']))
        planned = self.plan('--profile', 'scenario', '--config', 'a.json')['data']
        self.assertEqual((6, 3), (planned['work']['vms'], planned['work']['hosts']))
        self.assertEqual(made['config_sha256'], cloudsim.parse_args(['--profile', 'scenario', '--config', 'a.json']).scenario_options.config_sha256)

    def test_a_preset_with_other_hosts_or_vms(self):
        made = self.new('scenario', '--preset', 'resource-pressure', '--vm', VM_OPTION)
        self.assertEqual((1, 10, 'resource-pressure', {'vms[0].count': 1, 'objective': {'kind': 'power'}, 'unused_hosts': 'off'}), (made['vms'], made['hosts'], made['name'], made['not_given']))
        self.assertEqual((160, 2), tuple(self.new('dynamic', '--preset', 'day-hosts-off', '--replace', '--host', HOST_OPTION.replace('pes=4', 'pes=64').replace('mips_per_pe=1000', 'mips_per_pe=2500')
                                                  .replace('8192', '262144').replace('storage_mib=10000', 'storage_mib=8000000') + MOVES)[key] for key in ('vms', 'hosts')))

    def test_a_preset_with_a_list_of_vms_brings_the_list(self):
        (self.folder/'mine').mkdir()
        made = self.frame('config', 'new', 'dynamic', '--preset', 'recorded-cloud', '--output', 'mine/cloud.json', '--set', 'hosts.0.max_w=170')[1]['data']
        copy = self.folder/'mine'/dynamic.RECORDED_PATH.name
        self.assertEqual((8853, 180), (made['vms'], made['hosts']))
        self.assertEqual(dynamic.RECORDED_PATH.read_bytes(), copy.read_bytes())
        self.assertEqual(8853, self.plan('--profile', 'dynamic', '--config', 'mine/cloud.json')['data']['work']['vms'])
        self.refused('FILE_EXISTS', 'config', 'new', 'dynamic', '--preset', 'recorded-cloud', '--output', 'mine/cloud.json')
        self.assertTrue(copy.exists(), 'the first configuration needs it')
        copy.write_text(TRACE)
        self.refused('USAGE', 'config', 'new', 'dynamic', '--preset', 'recorded-cloud', '--output', 'mine/other.json')
        self.assertEqual(TRACE, copy.read_text(), 'a file of somebody else')
        self.refused('CONFIG_INVALID', 'config', 'new', 'dynamic', '--preset', 'recorded-cloud', '--output', 'bad.json', '--set', 'horizon_ms=1')
        self.assertFalse((self.folder/copy.name).exists(), 'no configuration, no list')

        for folder in ('data', 'out', 'elsewhere/deep'):
            (self.folder/folder).mkdir(parents=True)
        (self.folder/'link').symlink_to('elsewhere/deep')
        (self.folder/'data/vms.csv').write_text(TRACE)
        example = ['config', 'new', 'dynamic', '--host', HOST_OPTION + MOVES, '--trace', 'data/vms.csv', '--set', 'horizon_ms=220000', '--set', 'replan_every_ms=60000', '--output']
        for output, path in (('out/a.json', '../data/vms.csv'), ('a.json', 'data/vms.csv'), ('link/a.json', '../../data/vms.csv'), ('data/a.json', 'vms.csv')):
            made = self.frame(*example, output)[1]['data']
            self.assertEqual((3, 2, 'off', 'not_checked'), (made['vms'], made['hosts'], made['not_given']['unused_hosts'], made['feasible']))
            self.assertNotIn('horizon_ms', made['not_given'])
            self.assertEqual(path, json.loads((self.folder/output).read_text())['trace']['file'])
            self.assertEqual(3, self.plan('--profile', 'dynamic', '--config', output)['data']['work']['vms'])
        text = self.call(*example, '-')[1]
        with self.stdin(text.encode()):
            self.assertEqual(3, self.plan('--profile', 'dynamic', '--config', '-')['data']['work']['vms'])
        self.refused('CONFIG_INVALID', *example, 'b.json', '--set', 'horizon_ms=1', '--set', 'hosts.0.pes=2')
        self.refused('USAGE', *example, 'data/vms.csv', '--replace')
        self.assertEqual(TRACE, (self.folder/'data/vms.csv').read_text())
        self.assertFalse((self.folder/'b.json').exists())

    def test_a_placement(self):
        for folder in ('data', 'out'):
            (self.folder/folder).mkdir()
        now = self.folder/'data/now.csv'
        now.write_text('vm_id,host_id\n0,0\n1,1\n')
        example = ['config', 'new', 'scenario', '--host', HOST_OPTION, '--vm', 'count=2,' + VM_OPTION, '--output', 'out/a.json']
        made = self.frame(*example, '--placement', 'data/now.csv')[1]['data']
        document = json.loads((self.folder/'out/a.json').read_text())
        self.assertEqual({'file': '../data/now.csv'}, document['placement'])
        self.assertEqual([*scenario.DEFAULT_ALGORITHMS, 'Given'], document['algorithms'])
        self.assertNotIn('placement', made['not_given'])
        read = lambda *options: cloudsim.parse_args(['--profile', 'scenario', *options]).scenario_options.placement_sha256
        self.assertEqual(hashlib.sha256(now.read_bytes()).hexdigest(), read('--config', 'out/a.json'))
        self.assertIsNone(read('--preset', 'known-answer-tight'))
        for names in ('["BestFit"]', '["Given", "BestFit"]'):
            self.assertTrue(self.frame(*example, '--replace', '--placement', str(now), '--set', 'optimizer=null', '--set', 'algorithms=' + names)[1]['ok'])
            document = json.loads((self.folder/'out/a.json').read_text())
            self.assertEqual((['BestFit', 'Given'], str(now)), (sorted(document['algorithms']), document['placement']['file']))
        for more, output in ((['--placement', 'data/now.csv'], 'data/now.csv'), (['--set', 'optimizer=null', '--set', 'algorithms=["Given"]', '--set', 'placement.file=now.csv'], 'data/now.csv')):
            self.assertIn('input', self.refused('USAGE', *example[:-1], output, *more, '--replace')['error']['message'])
        self.assertEqual('vm_id,host_id\n0,0\n1,1\n', now.read_text())
        text = self.call(*example[:-1], '-', '--placement', 'data/now.csv')[1]
        with self.stdin(text.encode()):
            self.assertEqual(5, self.plan('--profile', 'scenario', '--config', '-')['data']['work']['cases'])
        # What is wrong writes nothing.
        now.write_text('vm_id,host_id\n0,0\n1,7\n')
        for code, arguments in (('CONFIG_INVALID', [*example, '--placement', 'data/now.csv']), ('CONFIG_UNREADABLE', [*example, '--placement', 'none.csv']),
                                ('CONFIG_INVALID', [*example, '--set', 'optimizer=null', '--set', 'algorithms=["Given"]']),
                                ('USAGE', ['config', 'new', 'dynamic', '--preset', 'day-hosts-off', '--placement', 'data/now.csv', '--output', 'a.json'])):
            with self.subTest(arguments=arguments):
                (self.folder/'out/a.json').unlink(missing_ok=True)
                self.refused(code, *arguments)
                self.assertEqual([], [*(self.folder/'out').iterdir(), *self.folder.glob('a.json')])
        self.assertIn('placement row 3', self.call(*example, '--placement', 'data/now.csv')[2])

    def test_the_placement_of_a_run_can_come_from_another_file(self):
        now, other = self.folder/'now.csv', self.folder/'other.csv'
        now.write_text('vm_id,host_id\n0,0\n1,1\n')
        self.frame('config', 'new', 'scenario', '--host', HOST_OPTION, '--vm', 'count=2,' + VM_OPTION, '--output', 'a.json', '--placement', 'now.csv')
        other.write_text('vm_id,host_id\n0,1\n1,0\n')
        now.unlink()
        with patch('sys.stderr', io.StringIO()) as errors:
            read = lambda *options: cloudsim.parse_args(['--profile', 'scenario', *options]).scenario_options
            self.assertEqual(other.read_bytes(), read('--config', 'a.json', '--placement', 'other.csv').placement)
            # The options that the runner gets and that the run records.
            options = cloudsim.parse_args(['--profile', 'scenario', '--config', 'a.json', '--placement', 'other.csv'])
            self.assertIn(f'--placement {other.resolve()}', ' '.join(cloudsim.runner_args(options)))
            (self.folder/'--replacement.csv').write_bytes(other.read_bytes())
            self.assertEqual(other.read_bytes(), read('--config', 'a.json', '--placement=--replacement.csv').placement)
            for arguments, code, message in ((['--config', 'a.json'], 1, 'placement.file is missing or unreadable: now.csv'), (['--config', 'a.json', '--placement', 'no.csv'], 1, '/no.csv'),
                                             (['--preset', 'known-answer-tight', '--placement', 'other.csv'], 2, '--placement is unused: algorithms has no Given')):
                with self.subTest(arguments), self.assertRaises(SystemExit) as stop:
                    read(*arguments)
                self.assertEqual(code, stop.exception.code)
                self.assertIn(message, errors.getvalue())
            for arguments in (['--profile', 'stress', '--preset', 'tiny'], ['--profile', 'smoke'], ['--profile', 'dynamic', '--preset', 'day-hosts-off'], ['--check']):
                with self.subTest(arguments), self.assertRaises(SystemExit) as stop:
                    cloudsim.parse_args([*arguments, '--placement', 'other.csv'])
                self.assertEqual(2, stop.exception.code)

    def test_the_list_of_vms_is_never_replaced(self):
        (self.folder/'out').mkdir()
        example = ['config', 'new', 'dynamic', '--preset', 'day-hosts-off', '--replace', '--output', 'out/vms.csv', '--set', 'horizon_ms=300000']
        for given in (['--set', 'generate=null', '--set', 'replications=1', '--set', 'trace.file=vms.csv'], ['--trace', 'out/vms.csv'],
                      ['--set', 'generate=null', '--set', 'replications=1', '--set', f'trace.file={self.folder}/out/link.csv']):
            (self.folder/'out/vms.csv').write_text(TRACE)
            (self.folder/'out/link.csv').unlink(missing_ok=True)
            (self.folder/'out/link.csv').symlink_to('vms.csv')
            with self.subTest(given=given):
                self.assertIn('input', self.refused('USAGE', *example, *given)['error']['message'])
                self.assertEqual(TRACE, (self.folder/'out/vms.csv').read_text())

    def test_overcommit_says_what_it_assumes(self):
        own = ['config', 'new', 'scenario', '--host', HOST_OPTION, '--vm', VM_OPTION, '--replace', '--output']
        sentence = 'CPU overcommit 2:1, so a host may give its VMs up to 2 times as many cores as it has.'
        for changes, warned, not_given in ((('overcommit.cpu=2',), ['workload.utilization is 1, so every VM uses all of its CPU.'], True),
                                           (('overcommit.cpu=2', 'workload.utilization=0.37'), [], False),
                                           (('overcommit.cpu=5', 'workload.utilization=0.4'), ['overcommit.cpu is 5. Above 4'], False),
                                           (('overcommit.cpu=1', 'workload.utilization=1'), [], False), ((), [], False)):
            with self.subTest(changes):
                found = self.frame(*own, 'a.json', *(word for change in changes for word in ('--set', change)))[1]
                self.assertEqual(len(warned), len(found['warnings']))
                self.assertTrue(all(text.startswith(start) for text, start in zip(found['warnings'], warned)))
                self.assertEqual(not_given, 'workload' in found['data']['not_given'])
                self.assertEqual('overcommit.cpu=1' not in changes and bool(changes), 'overcommit_cpu' in found['data'])
        self.assertIn(sentence, self.call(*own, 'a.json', '--set', 'overcommit.cpu=2')[1])
        self.assertIn('Warning: workload.utilization is 1', self.call(*own[:-2], '--output', '-', '--set', 'overcommit.cpu=2')[2])
        self.assertIn('overcommit is only possible in a scenario', self.refused('CONFIG_INVALID', 'config', 'new', 'dynamic', '--preset', 'day-hosts-off', '--set', 'overcommit.cpu=2', '--output', 'b.json')['error']['message'])

    def test_the_ratio_is_named_only_if_it_solves_the_problem(self):
        own = ['config', 'new', 'scenario', '--output', 'a.json', '--host', HOST_OPTION]        # Two hosts with 4 cores and 8 GiB.
        usual = 'Use more or larger hosts, or fewer or smaller VMs.'
        few = ' only the CPU cores are too few.'
        for vm, changes, advice in (('count=9', (), ' Or, if the VMs use at most 0.8 of their CPU, set overcommit.cpu to 1.25 or more and workload.utilization to the part that they use:' + few),
                                    ('count=9', ('workload.utilization=0.4',), ' Or set overcommit.cpu to 1.25 or more:' + few),
                                    ('count=9', ('overcommit.cpu=1.1', 'workload.utilization=0.8'), ' Or set overcommit.cpu to 1.25 or more:' + few),
                                    ('count=10', ('workload.utilization=0.96',), ''), ('count=17', ('workload.utilization=0.4',), ''), ('count=9', ('vms.0.ram_mib=2048',), ''),
                                    ('count=3', ('vms.0.pes=3', 'vms.0.ram_mib=4097', 'workload.utilization=0.4'), '')):
            with self.subTest(vm=vm, changes=changes):
                error = self.refused('INFEASIBLE', *own, '--vm', f'{vm},{VM_OPTION}', *(word for change in changes for word in ('--set', change)))['error']
                self.assertEqual(usual + advice, error['fix'])
                self.assertNotIn('Or', error['message'])
                if advice:
                    self.assertEqual('yes', self.frame(*own, '--replace', '--vm', f'{vm},{VM_OPTION}', *(word for change in (*changes, 'workload.utilization=0.4', 'overcommit.cpu=1.25') for word in ('--set', change)))[1]['data']['feasible'])

    def test_an_overload_is_named_before_any_run(self):
        host = 'count=2,pes=4,mips_per_pe=1000,ram_mib=8192,bw_mbps=1000,storage_mib=10000,idle_w=100,max_w=200'
        (self.folder/'now.csv').write_text('vm_id,host_id\n0,1\n1,1\n')
        own = ['config', 'new', 'scenario', '--host', host, '--vm', 'count=2,pes=3,mips_per_pe=1000,ram_mib=1024,bw_mbps=100,storage_mib=1000,length_seconds=60', '--placement', 'now.csv', '--replace', '--output', 'a.json']
        text = ('Your placement (Given) overloads 1 of 2 hosts: the VMs on host 1 need 150 % of its CPU. They get 66 % of what they need, and work that runs all the time takes up to 1.5 times as long, '
                'if all of them slow down equally.')
        refused = self.refused('CONFIG_INVALID', *own)['error']['message']
        self.assertIn('set overcommit.cpu to at least 1.5 and placement.cpu_overload to at least 1.5', refused)
        allowed = [*own, '--set', 'overcommit.cpu=1.5', '--set', 'placement.cpu_overload=1.5']
        self.assertIn(text, self.frame(*allowed)[1]['warnings'])
        self.assertIn('Warning: ' + text, self.call(*allowed)[1])
        self.assertEqual({'file': 'now.csv', 'cpu_overload': 1.5}, json.loads((self.folder/'a.json').read_text())['placement'])
        self.assertIn(text, self.plan('--profile', 'scenario', '--config', 'a.json')['warnings'])
        planned = self.plan('--profile', 'scenario', '--config', 'a.json')['data']
        self.assertEqual((1, 150), (planned['overloaded_hosts_total'], planned['overloaded_hosts'][0]['cpu_percent']))
        self.assertIn(text, scenario.preview(scenario.parse_args(['--config', 'a.json', '--dry-run']))['warnings'])
        # All hosts together have too little CPU, so no algorithm could do better, but the user still learns how bad it is.
        (self.folder/'now.csv').write_text('vm_id,host_id\n0,0\n1,0\n2,1\n')
        crowded = [word.replace('count=2,pes=3', 'count=3,pes=4') for word in allowed]
        crowded[-1] = 'placement.cpu_overload=2'
        crowded[-3] = 'overcommit.cpu=2'
        error = self.refused('INFEASIBLE', *crowded)['error']
        self.assertIn('total mips demand 12000 exceeds total host mips capacity 8000', error['message'])
        self.assertTrue(error['message'].startswith('No placement without overload can exist: replication 0 total mips'))
        self.assertIn('Use more or larger hosts, or fewer or smaller VMs. Your placement (Given) overloads 1 of 2 hosts: the VMs on host 0 need 200 % of its CPU.', error['fix'])
        self.assertEqual((1, [(0, 200, 50)]), (error['overloaded_hosts_total'], [(host['id'], host['cpu_percent'], host['vms_get_percent']) for host in error['overloaded_hosts']]))
        # The refusal without the key says it before, and the file that the text command writes comes with the truth instead of a next step.
        self.assertIn('All hosts together have too little CPU, so no placement without overload can exist: Lattora will then only name the overloaded hosts, and run nothing',
                      self.refused('CONFIG_INVALID', *crowded[:-2])['error']['message'])
        (self.folder/'hosts.csv').write_text('pes,mips_per_pe,ram_mib,bw_mbps,storage_mib,idle_w,max_w\n' + '4,1000,8192,1000,10000,100,200\n' * 25)
        (self.folder/'vms.csv').write_text('pes,mips_per_pe,ram_mib,bw_mbps,storage_mib,length_seconds\n' + '4,1000,64,1,1,60\n' * 50)
        (self.folder/'now.csv').write_text('vm_id,host_id\n' + ''.join(f'{vm},{vm % 25}\n' for vm in range(50)))
        both = ['--set', 'overcommit.cpu=2', '--set', 'placement.cpu_overload=2', '--replace']
        code, text, _ = self.call('inventory', '--vms', 'vms.csv', '--hosts', 'hosts.csv', '--placement', 'now.csv', *both, '--output', 'full.json')
        self.assertEqual((0, 20), (code, text.count(': 200 %, 50 %\n')))
        self.assertIn('  and 5 more: add --json to see all\n', text)
        self.assertIn('no placement without overload can exist. "lattora run" will not start. Use more or larger hosts', text)
        self.assertNotIn('Next: ', text)
        code, _, errors = self.call('config', 'new', 'scenario', '--host', host.replace('count=2', 'count=25'), '--vm', 'count=50,pes=4,mips_per_pe=1000,ram_mib=64,bw_mbps=1,storage_mib=1,length_seconds=60',
                                    '--placement', 'now.csv', *both, '--output', 'other.json')
        self.assertEqual((1, 20, 1), (code, errors.count(': 200 %, 50 %\n'), errors.count('  and 5 more: add --json to see all\n')))
        for command in (['run', '--profile', 'scenario', '--config', 'full.json'], ['run', '--profile', 'scenario', '--config', 'full.json', '--dry-run'],
                        ['run', '--profile', 'scenario', '--config', 'full.json', '--set', 'algorithms=["Given"]', '--set', 'optimizer=null']):
            error = self.refused('INFEASIBLE', *command)['error']
            self.assertEqual((25, 25), (len(error['overloaded_hosts']), error['overloaded_hosts_total']))

    def test_a_dynamic_experiment_has_no_overload(self):
        error = self.refused('CONFIG_INVALID', 'config', 'new', 'dynamic', '--preset', 'day-hosts-off', '--set', 'placement.cpu_overload=2', '--output', 'b.json')['error']
        self.assertIn('placement.cpu_overload is only possible in a scenario: in a dynamic experiment Lattora chooses every host', error['message'])

    def test_a_ratio_that_nobody_tried_is_no_solution(self):
        """Memory allows one VM for each host, but the sum of it would do."""
        few = 'count=200,pes=1,mips_per_pe=1000,ram_mib=100,bw_mbps=1000,storage_mib=10000,idle_w=100,max_w=200'
        vm = 'pes=1,mips_per_pe=1000,ram_mib=60,bw_mbps=1,storage_mib=1,length_seconds=60'
        known = ' overcommit.cpu of at least 2 is needed, but it is not known if that is enough.'
        for hosts, count, use, advice in ((200, 251, 0.5, ' More CPU overcommit may help:' + known), (200, 251, 1, ' If the VMs do not use all of their CPU, more CPU overcommit may help:' + known), (20, 25, 0.5, '')):
            error = self.refused('INFEASIBLE', 'config', 'new', 'scenario', '--output', 'a.json', '--host', few.replace('200', str(hosts), 1), '--vm', f'count={count},{vm}', '--set', f'workload.utilization={use}')['error']
            self.assertEqual('Use more or larger hosts, or fewer or smaller VMs.' + advice, error['fix'])

    def test_every_value_that_nobody_chose_is_named(self):
        own = ['scenario', '--name', 'a', '--host', HOST_OPTION, '--vm', VM_OPTION, '--vm', VM_OPTION, '--vm', 'count=1,' + VM_OPTION, '--vm', VM_OPTION, '--replace']
        base = {'master_seed': 123456, 'replications': 1, 'algorithms': ['HO', 'GA', 'FirstFit', 'BestFit'], 'optimizer': {'population': 10, 'iterations': 4},
                'unused_hosts': 'off', 'objective': {'kind': 'power'}, 'vms[0-1,3].count': 1}
        without = lambda *keys, **more: {**{key: value for key, value in base.items() if key not in keys}, **more}
        for changes, expected in (([], base), (['optimizer.population=20'], without('optimizer', **{'optimizer.iterations': 4})),
                                  (['optimizer={"population": 20, "iterations": 4}', 'master_seed=123456'], without('optimizer', 'master_seed')),
                                  (['algorithms.0=RandomSearch'], without(algorithms=['GA', 'FirstFit', 'BestFit', 'RandomSearch'])),
                                  (['algorithms=["GA"]', 'unused_hosts=idle', 'objective.kind=power'], without('algorithms', 'unused_hosts', 'objective')),
                                  (['unused_hosts=null', 'algorithms=null'], base), (['unused_hosts=idle', 'unused_hosts=null'], base),
                                  (['vms.0.count=1', 'vms.3.count=2'], without('vms[0-1,3].count', **{'vms[1].count': 1})),
                                  (['vms.4={' + ', '.join(f'"{key}": {value}' for key, _, value in (part.partition('=') for part in VM_OPTION.split(','))) + '}'],
                                   without('vms[0-1,3].count', **{'vms[0-1,3-4].count': 1}))):
            with self.subTest(changes=changes):
                self.assertEqual(expected, self.new(*own, *(part for change in changes for part in ('--set', change)))['not_given'])
        preset = ['dynamic', '--preset', 'day-hosts-off', '--replace']
        self.assertNotIn('migration_slowdown_percent', dynamic.preset_config('day-hosts-off'))
        self.assertEqual({'migration_slowdown_percent': 10}, self.new(*preset)['not_given'])
        self.assertEqual({}, self.new(*preset, '--set', 'migration_slowdown_percent=10')['not_given'])
        text = self.call('config', 'new', *preset, '--output', '-')
        self.assertEqual(2, text[0], '--replace')
        self.assertIn('migration_slowdown_percent=10', self.call('config', 'new', *preset[:-1], '--output', '-')[2])

    def test_all_missing_keys_are_named_at_once(self):
        found = self.refused('CONFIG_INVALID', 'config', 'new', 'scenario', '--host', 'pes=4,mips_per_pe=1000', '--host', 'pes=4', '--vm', 'pes=1,mips_per_pe=1000,ram_mib=5,length_seconds=9',
                             '--vm', 'pes=1', '--output', 'a.json')['error']
        self.assertEqual('This is missing: hosts[1].mips_per_pe, hosts[0-1].ram_mib, hosts[0-1].bw_mbps, hosts[0-1].storage_mib, hosts[0-1].idle_w, hosts[0-1].max_w, vms[1].mips_per_pe, '
                         'vms[1].ram_mib, vms[0-1].bw_mbps, vms[0-1].storage_mib, vms[1].length_seconds', found['message'])
        self.assertEqual('hosts[1].mips_per_pe', found['field'])
        (self.folder/'vms.csv').write_text(TRACE)
        example = ['config', 'new', 'dynamic', '--host', HOST_OPTION, '--trace', 'vms.csv', '--set', 'horizon_ms=300000', '--output', 'a.json']
        self.assertEqual('This is missing: hosts[0].migration_mib_per_s, hosts[0].boot_ms, hosts[0].boot_w', self.refused('CONFIG_INVALID', *example)['error']['message'])
        self.assertIn('hosts[0].pes, hosts[0].mips_per_pe', self.refused('CONFIG_INVALID', *example[:3], *example[5:], '--set', 'hosts.0.count=2')['error']['message'], 'no host of a preset')
        self.assertEqual('This is missing: hosts[0].migration_mib_per_s', self.refused('CONFIG_INVALID', *example, '--set', 'unused_hosts=idle')['error']['message'])
        cut = lambda profile, preset, *paths: self.refused('CONFIG_INVALID', 'config', 'new', profile, '--preset', preset, *(part for path in paths for part in ('--set', path)),
                                                           '--output', 'a.json')['error']['message']
        moves = [key for key in model.REPLAN_BOUNDS if key != 'migration_slowdown_percent']
        self.assertEqual('This is missing: ' + ', '.join(moves), cut('dynamic', 'day-planners', *(key + '=null' for key in moves)))
        self.assertEqual('This is missing: optimizer', cut('dynamic', 'day-planners', 'optimizer=null'))
        self.assertEqual('This is missing: optimizer.population, optimizer.iterations', cut('scenario', 'known-answer-inventory', 'algorithms=["GA"]', 'optimizer={}'))
        self.assertEqual('This is missing: objective.weights.power, objective.weights.utilization',
                         cut('scenario', 'known-answer-inventory', 'objective={"kind": "weighted", "weights": {}}'))
        self.assertEqual('This is missing: objective.kind', cut('scenario', 'known-answer-inventory', 'objective={}'))

    def test_the_nearest_speeds(self):
        for value, right in ((2500, 'Use 2496 or 2504'), (3, 'Use 8'), (scenario.INT_MAX, f'Use {scenario.INT_MAX - 7}')):
            found = self.refused('CONFIG_INVALID', 'config', 'new', 'scenario', '--host', HOST_OPTION.replace('=1000,ram', f'={scenario.INT_MAX},ram'), '--vm',
                                 VM_OPTION.replace('=1000,ram', f'={value},ram'), '--output', 'a.json')['error']
            self.assertEqual((right, 'vms[0].mips_per_pe'), (found['message'].rpartition('. ')[2], found['field']))
        for speed, right in ((1000, 'Use 1000'), (4, 'must stay exact')):
            found = self.refused('CONFIG_INVALID', 'config', 'new', 'scenario', '--host', HOST_OPTION.replace('=1000,ram', f'={speed},ram'), '--vm',
                                 VM_OPTION.replace('=1000,ram', '=1001,ram'), '--output', 'a.json')['error']['message']
            self.assertTrue(found.endswith(right), found)

    def test_drawn_vms_from_options(self):
        example = ['config', 'new', 'scenario', '--host', HOST_OPTION, '--set', 'vms.count=5', '--output', 'a.json']
        self.assertEqual('This is missing: vms.pes, vms.mips_per_pe, vms.ram_mib, vms.bw_mbps, vms.storage_mib, workload.length_seconds',
                         self.refused('CONFIG_INVALID', *example)['error']['message'])
        made = self.frame(*example, *(part for text in ('vms.pes=[1, 2]', 'vms.mips_per_pe=[1000]', 'vms.ram_mib={"min": 5, "max": 9}', 'vms.bw_mbps=[1]', 'vms.storage_mib=[1]',
                                                       'workload.length_seconds=[60]') for part in ('--set', text)))[1]['data']
        self.assertEqual((5, 'yes'), (made['vms'], made['feasible']))
        self.assertFalse([key for key in made['not_given'] if key.startswith(('vms', 'workload'))])
        self.assertIn('is a list with 1 entries', self.refused('CONFIG_INVALID', *example[:-2], '--vm', VM_OPTION, '--output', 'b.json')['error']['message'])

    def test_half_a_file_does_not_stay(self):
        full = ['config', 'new', 'scenario', '--host', HOST_OPTION, '--vm', VM_OPTION, '--output', 'a.json']
        real = Path.open

        def opened(path, mode='r', *more, **named):
            file = real(path, mode, *more, **named)
            if mode != 'xb':
                return file
            os.write(file.fileno(), b'{"half')
            broken = MagicMock(wraps=file)
            broken.write.side_effect = OSError(28, 'full')
            broken.__exit__.side_effect = lambda *_: file.close()
            return broken
        with patch.object(Path, 'open', autospec=True, side_effect=opened):
            self.refused('DISK_LOW', *full)
        self.assertEqual([], os.listdir())

        def replaced(path, mode='r', *more, **named):
            broken = opened(path, mode, *more, **named)
            if mode == 'xb':
                (self.folder/'other').write_text('mine')
                os.replace(self.folder/'other', path)
            return broken
        with patch.object(Path, 'open', autospec=True, side_effect=replaced):
            self.refused('DISK_LOW', *full)
        self.assertEqual('mine', (self.folder/'a.json').read_text(), 'another command put it there')
        self.refused('FILE_EXISTS', *full)
        self.assertEqual('mine', (self.folder/'a.json').read_text())

    def test_a_pipe_that_nobody_reads(self):
        program = [sys.executable, '-B', str(Path(config.__file__).with_name('lattora.py')), 'config', 'new', 'dynamic', '--preset', 'day-hosts-off', '--output', '-']
        reading, writing = os.pipe()
        os.close(reading)
        with open(writing, 'wb') as pipe:
            ended = subprocess.run(program, stdout=pipe, stderr=subprocess.PIPE)
        self.assertEqual((128 + signal.SIGPIPE, b''), (ended.returncode, ended.stderr))

    def test_what_is_wrong_writes_nothing(self):
        scenario_, dynamic_ = ['config', 'new', 'scenario'], ['config', 'new', 'dynamic']
        full = [*scenario_, '--host', HOST_OPTION, '--vm', VM_OPTION]
        for code, arguments in (('USAGE', scenario_), ('USAGE', [*scenario_, '--host', HOST_OPTION]), ('USAGE', [*dynamic_, '--vm', VM_OPTION, '--preset', 'day-hosts-off']),
                                ('USAGE', [*full, '--trace', 'a.csv']), ('USAGE', [*dynamic_, '--host', HOST_OPTION]), ('USAGE', [*scenario_, '--preset', 'day-hosts-off']),
                                ('PRESET_UNKNOWN', [*scenario_, '--preset', 'none']), ('USAGE', [*full, '--vm', 'pes']), ('USAGE', [*full, '--vm', 'pes=1,pes=2']), ('USAGE', [*full, '--vm', '']),
                                ('CONFIG_INVALID', [*full, '--vm', 'cores=1']), ('CONFIG_INVALID', [*full, '--vm', 'pes=1']), ('CONFIG_INVALID', [*full, '--set', 'vms.0.mips_per_pe=1001']),
                                ('CONFIG_INVALID', [*full, '--name', 'Not Good']), ('INFEASIBLE', [*full, '--set', 'vms.0.count=50']),
                                ('CONFIG_UNREADABLE', [*dynamic_, '--host', HOST_OPTION + MOVES, '--trace', 'none.csv'])):
            with self.subTest(arguments=arguments):
                self.refused(code, *arguments, '--output', 'a.json')
                self.assertEqual([], os.listdir())
        self.refused('FAILED', *full, '--output', 'none/a.json')
        self.refused('USAGE', *full, '--output', '-')
        self.assertEqual(2, self.call(*full, '--vm', 'cores=1', '--output', 'a.json')[0], 'the exit code is the same as text')

    def test_replace(self):
        full = ['config', 'new', 'scenario', '--host', HOST_OPTION, '--vm', VM_OPTION, '--output']
        path = self.folder/'a.json'
        path.write_text('mine')
        path.chmod(0o640)
        (self.folder/'link').symlink_to('a.json')
        self.refused('FILE_EXISTS', *full, 'a.json')
        with patch.object(config.os, 'replace', side_effect=OSError(28, 'full')):
            self.refused('DISK_LOW', *full, 'a.json', '--replace')
        self.assertEqual(('mine', ['a.json', 'link']), (path.read_text(), sorted(os.listdir())))
        self.assertTrue(self.frame(*full, 'link', '--replace')[1]['ok'])
        self.assertEqual((0o640, True), (path.stat().st_mode & 0o777, (self.folder/'link').is_symlink()))
        self.assertEqual('my-experiment', json.loads(path.read_text())['name'])
        self.refused('FILE_EXISTS', *full, '/dev/null', '--replace')

    def test_a_pipe(self):
        code, output, errors = self.call('config', 'new', 'scenario', '--host', HOST_OPTION, '--vm', VM_OPTION, '--output', '-')
        self.assertEqual(0, code)
        self.assertIn('unused_hosts="off"', errors)
        with self.stdin(output.encode()):
            self.assertEqual(1, self.plan('--profile', 'scenario', '--config', '-')['data']['work']['vms'])
        self.assertEqual([], os.listdir())
        self.assertIn('a.json', shlex.split(self.call('config', 'new', 'scenario', '--preset', 'known-answer-tight', '--output', 'a.json')[1].partition('Next: ')[2]))


class InventoryTest(NewTest):
    def setUp(self):
        super().setUp()
        for name, text in (('vms.csv', test_scenario_inventory.VMS), ('hosts.csv', test_scenario_inventory.HOSTS)):
            (self.folder/name).write_text(text)
        self.lists = ['inventory', '--vms', 'vms.csv', '--hosts', 'hosts.csv', '--output']

    # Only the tests of this class.
    test_a_scenario_of_own_hosts_and_vms = test_a_preset_with_other_hosts_or_vms = test_a_dynamic_experiment_and_the_path_of_its_trace = None
    test_what_is_wrong_writes_nothing = test_replace = test_a_pipe = test_the_list_of_vms_is_never_replaced = test_every_value_that_nobody_chose_is_named = None
    test_a_placement = test_all_missing_keys_are_named_at_once = test_the_nearest_speeds = test_drawn_vms_from_options = test_half_a_file_does_not_stay = test_a_pipe_that_nobody_reads = None

    def test_the_answer_is_that_of_config_new(self):
        made = self.frame(*self.lists, 'a.json', '--set', 'unused_hosts=idle')[1]
        self.assertEqual(('config', 3, 2, 'yes'), (made['kind'], *(made['data'][key] for key in ('vms', 'hosts', 'feasible'))))
        self.assertEqual({'name', 'master_seed', 'replications', 'algorithms', 'optimizer', 'objective'}, made['data']['not_given'].keys())
        self.assertEqual('idle', json.loads((self.folder/'a.json').read_text())['unused_hosts'])
        self.refused('FILE_EXISTS', *self.lists, 'a.json')
        self.assertTrue(self.frame(*self.lists, 'a.json', '--replace')[1]['ok'])
        self.refused('USAGE', *self.lists, 'vms.csv', '--replace')
        code, output, errors = self.call(*self.lists, '-')
        self.assertIn('algorithms=["HO", "GA", "FirstFit", "BestFit"], optimizer={"population": 10, "iterations": 4}, objective={"kind": "power"}, unused_hosts="off"', errors)
        self.assertNotIn('count', errors, 'a row is one VM')
        self.assertEqual((0, 3), (code, sum(entry.get('count', 1) for entry in json.loads(output)['vms'])))

    def test_the_placement_of_the_names_in_the_list(self):
        (self.folder/'now.csv').write_text('vm,host_id\nweb-1,0\nweb-2,0\ndb,1\n')
        made = self.frame(*self.lists, 'a.json', '--placement', 'now.csv')[1]['data']
        document = json.loads((self.folder/'a.json').read_text())
        self.assertEqual(({'file': 'now.csv'}, 'Given', 3), (document['placement'], document['algorithms'][-1], made['vms']))
        self.refused('USAGE', *self.lists, 'now.csv', '--replace', '--placement', 'now.csv')
        (self.folder/'now.csv').write_text('vm_id,host_id\n0,0\n')
        self.assertIn('placement has no host for 2 VMs', self.refused('CONFIG_INVALID', *self.lists, 'a.json', '--replace', '--placement', 'now.csv')['error']['message'])

    def test_the_placement_with_names_of_hosts(self):
        lines = test_scenario_inventory.HOSTS.splitlines()
        (self.folder/'hosts.csv').write_text('\n'.join(name + ',' + line for name, line in zip(('name', 'big', 'small'), lines)))
        (self.folder/'now.csv').write_text('vm,host\nweb-1,big\nweb-2,big\ndb,small\n')
        self.assertTrue(self.frame(*self.lists, 'a.json', '--placement', 'now.csv')[1]['ok'])
        self.assertEqual([['big'], ['small']], [kind['names'] for kind in json.loads((self.folder/'a.json').read_text())['hosts']])
        (self.folder/'now.csv').write_text('vm,host\nweb-1,Big\n')
        self.assertIn('host Big is not in the list of hosts, but big is. Upper and lower case must be the same',
                      self.refused('CONFIG_INVALID', *self.lists, 'a.json', '--replace', '--placement', 'now.csv')['error']['message'])
        (self.folder/'hosts.csv').write_text('\n'.join(lines))
        self.assertIn('Add the column name to hosts.csv or names to hosts in the configuration, or use host_id', self.refused('CONFIG_INVALID', *self.lists, 'a.json', '--replace', '--placement', 'now.csv')['error']['message'])

    def test_grouping_never_moves_a_vm_to_another_host(self):
        header, *sizes = test_scenario_inventory.HOSTS.splitlines()
        # a and c are equal, so the configuration has a, c, b: number 1 is b in the file, but c in the configuration.
        (self.folder/'hosts.csv').write_text('\n'.join(name + ',' + line for name, line in (('name', header), ('a', sizes[0]), ('b', sizes[1]), ('c', sizes[0]))))
        rows = [('web-1', 0), ('web-2', 0), ('db', 1)]
        (self.folder/'now.csv').write_text('vm,host_id\n' + ''.join(f'{vm},{host}\n' for vm, host in rows))
        refused = lambda: self.refused('CONFIG_INVALID', *self.lists, 'a.json', '--placement', 'now.csv')['error']['message']
        self.assertEqual('placement row 1: host is needed, because the hosts have names', refused())
        (self.folder/'now.csv').write_text('vm,host_id,host\n' + ''.join(f'{vm},{host},{"abc"[host]}\n' for vm, host in rows))
        self.assertIn('host_id is 1, but host b has 2. The numbers follow the order of the configuration, not of hosts.csv', refused())
        (self.folder/'now.csv').write_text('vm,host\n' + ''.join(f'{vm},{"abc"[host]}\n' for vm, host in rows))
        self.assertTrue(self.frame(*self.lists, 'a.json', '--placement', 'now.csv')[1]['ok'])

    def test_a_wrong_cell_names_its_place(self):
        (self.folder/'vms.csv').write_text(test_scenario_inventory.VMS.replace(',3000,', ',2500,'))
        found = self.refused('CONFIG_INVALID', *self.lists, 'a.json')['error']
        self.assertEqual(('vms.csv row 2, mips_per_pe', 'a multiple of 8'), (found['field'], found['allowed'].partition(':')[0]))
        code, _, errors = self.call(*self.lists, 'a.json')
        self.assertEqual((1, True), (code, errors.endswith('must stay exact. Use 2496 or 2504\n')))
        found = self.refused('CONFIG_INVALID', *self.lists, 'a.json', '--set', 'vms.0.mips_per_pe=2501')['error']
        self.assertEqual('vms[0].mips_per_pe', found['field'], 'the file does not have this value')
        self.assertIn('Use 2496 or 2504', found['message'])
        self.assertTrue(self.frame(*self.lists, 'a.json', '--set', 'vms.0.mips_per_pe=2504')[1]['ok'])
        (self.folder/'vms.csv').unlink()
        self.refused('CONFIG_UNREADABLE', *self.lists, 'a.json', '--replace')

    def test_vms_that_cannot_fit(self):
        (self.folder/'vms.csv').write_text(test_scenario_inventory.VMS.replace('web,2', 'web,99'))
        self.refused('INFEASIBLE', *self.lists, 'a.json')
        self.assertEqual(0, self.call(*self.lists, 'a.json')[0], 'as before')
        self.assertIn('multiple of 8', self.call('inventory', '--help')[1])


class EstimateTest(test_lattora_json.Call, test_lattora_runs.RunFolder):
    def estimate(self, *arguments):
        with patch.object(runs, 'folders', side_effect=lambda place=None: [self.output]):
            return self.frame('run', *arguments, '--output-dir', self.output, '--dry-run')[1]['data']['estimate']

    def test_only_finished_runs_of_the_same_experiment_count(self):
        data = json.loads((self.folder/'runner.json').read_text())
        same = ['--profile', 'dynamic', '--config', data['request_file']]
        times = {'started_at': '2026-01-01T00:00:00+00:00', 'finished_at': '2026-01-01T00:00:35+00:00', 'host': None}
        del times['host']
        self.save(**times)
        self.assertEqual(35, self.estimate(*same)['seconds'])
        self.assertIsNone(self.estimate(*same, '--heap-mib', '2048')['seconds'], 'another memory size')
        self.assertIsNone(self.estimate(*same, '--set', 'max_wait_ms=1')['seconds'])
        for change in ({'host': 'another-computer'}, {'status': 'failed', 'exit_code': 1}, {'build': 'VERIFIED'}, {'trace_sha256': 'x'}, {'exit_code': None, 'status': 'production'}):
            with self.subTest(change=change):
                self.save({**data, **times, **change})
                found = self.estimate(*same)
                self.assertIsNone(found['seconds'])
                self.assertIn('no finished run', found['basis'])

    def test_frozen_and_stress_runs(self):
        times = {'started_at': '2026-01-01T00:00:00+00:00', 'finished_at': '2026-01-01T00:00:05+00:00', 'status': 'complete', 'exit_code': 0}
        size = {'vms': 100, 'hosts': 20, 'population': 30, 'iterations': 40, 'replications': 5}
        for name, more in (('smoke', {'invocation': {'effective_config': {'master.seed': '123456', 'log.level': 'INFO'}}}), ('stress', {'effective_config': {**size, 'seed': 123456}})):
            folder = self.output/f'{name}-20260101T000000Z-aaaaaaaa'
            folder.mkdir()
            (folder/'runner.json').write_text(json.dumps({**times, 'profile': name, 'execution': {'workers': 1, 'shared_heap_mib': 1024}, **more}))
        self.assertEqual({'seconds': 5.0, 'basis': '1 finished run of the same experiment on this computer'}, self.estimate('--profile', 'smoke', '--workers', '1'))
        self.assertIsNone(self.estimate('--profile', 'explore', '--workers', '1')['seconds'])
        self.assertEqual(5, self.estimate('--profile', 'stress', '--preset', 'tiny', '--workers', '1')['seconds'])
        self.assertIsNone(self.estimate('--profile', 'stress', '--preset', 'tiny', '--vms', '99', '--workers', '1')['seconds'])
        self.assertIsNone(self.estimate('--profile', 'stress', '--preset', 'tiny', '--seed', '9', '--workers', '1')['seconds'], 'other VMs')
        for text in ('master.seed=7', 'log.level=DEBUG'):
            (self.output/'my.properties').write_text(text)
            self.assertIsNone(self.estimate('--profile', 'smoke', '--config', self.output/'my.properties', '--workers', '1')['seconds'], text)
        with patch.object(cloudsim.shared, 'available_cpus', return_value=8):
            self.assertIsNone(self.estimate('--profile', 'smoke', '--workers', '2')['seconds'], 'another number of workers')

    def test_a_large_library_is_not_read_to_its_end(self):
        for number in range(30):
            (self.output/f'smoke-20260101T0000{number:02}Z-aaaaaaaa').mkdir()
        opened, real = [], Path.open
        with patch.object(runs, 'LOOK_RUNS', 10), patch.object(Path, 'open', autospec=True, side_effect=lambda path, *mode, **more: opened.append(path.name) or real(path, *mode, **more)):
            self.assertIsNone(self.estimate('--profile', 'smoke')['seconds'])
        self.assertEqual(10, opened.count('runner.json'))

    def test_a_folder_that_cannot_be_listed_does_not_stop_the_plan(self):
        with patch.object(os, 'scandir', side_effect=PermissionError(13, 'Permission denied')):
            self.assertEqual([], runs.earlier({'profile': 'smoke', 'config_sha256': None}, self.output))

    def test_the_time_limit_covers_a_slow_listing(self):
        listed, real = [], os.scandir

        @contextmanager
        def slow(path):
            with real(path) as entries:
                yield (time.sleep(.01) or listed.append(entry.name) or entry for entry in entries)
        for number in range(200):
            (self.output/f'smoke-{number}').mkdir()
        with patch.object(runs, 'LOOK_SECONDS', .1), patch.object(os, 'scandir', slow):
            self.assertEqual([], runs.earlier({'profile': 'smoke', 'config_sha256': None}, self.output))
        self.assertLess(len(listed), 100)


if __name__ == '__main__':
    unittest.main()
