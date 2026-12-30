"""Report tables: hand-worked dynamic runs, a small static run with known values, and numbers traced to their cells."""
import csv
import io
import json
from pathlib import Path
import re
import tempfile
import unittest

import report_dynamic
import report_html
import report_markdown
import report_static
import report_svg
import report_text
import report_text_dynamic
import report_text_static
import scenario_runner
from report_tables import Column, Table, say
from test_dynamic_model import HandCaseTest, config, trace
from test_dynamic_validator import busy_config, write_run

LATE = ((0, 60000, 4, 10), (20000, 30000, 4, 10), (30000, 60000, 4, 10), (35000, 30000, 4, 10))


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.run_directory = Path(folder.name) / 'run'

    def dynamic(self, document, *rows):
        write_run(self.run_directory, document, trace(*rows) if rows else None)
        return report_dynamic.collect(self.run_directory, None, 'checked')


class DynamicTableTest(Folder):
    def test_waiting_rejected_and_unfinished_vms(self):
        """Section 10 of docs/dynamic-model.md: waits 0, 40 and 60 s; slowdowns 1 and 70/30; two VMs have none."""
        data = self.dynamic(config(horizon_ms=120000), *LATE)
        row = data['tables']['cases'].rows[0]
        expected = {'finished': 2, 'rejected': 1, 'unfinished': 1, 'energy_kj': 24, 'wait_vms': 3, 'wait_missing': 1,
                    'wait_mean_s': 100 / 3, 'wait_p95_s': 58, 'slowdown_vms': 2, 'slowdown_missing': 2, 'slowdown_mean': 5 / 3,
                    'slowdown_p95': 1 + 0.95 * 4 / 3, 'sla_low_percent': 75, 'sla_high_percent': 75, 'work_done_million_mi': 0.48}
        for key, value in expected.items():
            self.assertAlmostEqual(value, row[key], msg=key)
        groups = {key[1]: value['vms'] for key, value in data['tables']['slowdowns'].index.items()}
        self.assertEqual({'exactly 1': 1, 'above 2': 1, 'unfinished': 1, 'rejected': 1}, {key: count for key, count in groups.items() if count})
        self.assertNotIn('comparisons', data['tables'])

    def test_a_move_that_costs_energy_when_every_vm_ends_the_same_way(self):
        data = self.dynamic(config(2, (0, 0), {}, horizon_ms=120000), *HandCaseTest.REJECTED_MOVE)
        pair, = data['tables']['pairs'].rows
        self.assertTrue(pair['same_outcome'])
        self.assertEqual((32.74, 32.5), (pair['energy_kj'], pair['energy_none_kj']))
        self.assertAlmostEqual(100 * 0.24 / 32.5, pair['energy_difference_percent'])
        moves = data['tables']['moves'].index[('Drain',)]
        self.assertEqual((2, 1, 1, 2), tuple(moves[key] for key in ('planned', 'done', 'rejected', 'gib_moved')))
        row = data['tables']['comparisons'].index['energy_kj', 'Drain']
        self.assertEqual(('NO_CLAIM', 'SMALL_SAMPLE'), (row['decision'], row['reason']))

    def test_a_saving_when_every_vm_ends_the_same_way(self):
        data = self.dynamic(config(2, (0, 0), {}, horizon_ms=220000), *HandCaseTest.MOVE_THAT_PAYS)
        self.assertAlmostEqual(-100 * (58 - 45.84) / 58, data['tables']['pairs'].rows[0]['energy_difference_percent'])

    def test_no_saving_when_a_vm_ends_differently(self):
        """The move delays VM 1 past this horizon: less energy, but also less work, so no percent anywhere."""
        data = self.dynamic(config(2, (0, 0), {}, horizon_ms=201000), *HandCaseTest.MOVE_THAT_PAYS)
        pair, = data['tables']['pairs'].rows
        self.assertEqual((False, 2, 3), tuple(pair[key] for key in ('same_outcome', 'finished', 'finished_none')))
        self.assertLess(pair['energy_kj'], pair['energy_none_kj'])
        self.assertLess(pair['work_done_percent'], pair['work_done_none_percent'])
        self.assertIsNone(pair['energy_difference_percent'])
        self.assertIsNone(pair['slowdown_difference_percent'])
        for row in data['tables']['comparisons'].rows:
            self.assertEqual(('UNEQUAL_WORK', None), (row['reason'], row['mean_percent']))
        self.assertIn('UNEQUAL_WORK', report_markdown.markdown(report_text_dynamic.build(data)))

    def test_the_short_answer_names_the_reason_when_there_are_many_comparisons(self):
        data = self.dynamic(config(2, (0, 0), {}, horizon_ms=220000, replanners=['None', 'Drain', 'HO', 'GA'],
                                   optimizer={'population': 2, 'iterations': 1}), *HandCaseTest.MOVE_THAT_PAYS)
        shown = report_markdown.markdown(report_text_dynamic.build(data)).split('## The run')[0]
        self.assertRegex(shown, r'Energy, NO_CLAIM against None: .*Drain.*\. Fewer than 10 independent workloads\.')

    def test_no_energy_claim_if_unfinished_vms_got_less_far(self):
        """Twelve replications in which every VM ends the same way with 9 % less energy, but with 5 % less work."""
        def comparison(work):
            pairs, by_key = [], {}
            for number in range(12):
                energy = 100.0 - 9 + number % 3
                pairs.append({'replication': number, 'replanner': 'Drain', 'same_outcome': True, 'work_difference_percent': work})
                by_key[number, 'Drain'] = {'energy_kj': energy, 'slowdown_mean': 1.2 + number % 3 / 100}
                by_key[number, 'None'] = {'energy_kj': 100.0, 'slowdown_mean': 1.0}
            rows = report_dynamic.comparison_table(['Drain'], pairs, by_key, dict(enumerate(range(12)))).index
            return [rows[measure, 'Drain'] for measure in ('energy_kj', 'slowdown_mean')]
        for work, reason in ((0.0, 'CLAIM_RULES_MET'), (-0.09, 'CLAIM_RULES_MET'), (-5.0, 'UNEQUAL_PROGRESS'), (5.0, 'UNEQUAL_PROGRESS')):
            energy, slowdown = comparison(work)
            self.assertEqual((reason, work), (energy['reason'], round(energy['work_difference_percent'], 9)))
            self.assertEqual(('HIGHER', None), (slowdown['decision'], slowdown['work_difference_percent']))

    def test_a_claim_is_written_as_a_sentence(self):
        """Twelve workloads with 9 % less energy: the only kind of row that is not NO_CLAIM."""
        pairs = [{'replication': number, 'replanner': 'Drain', 'same_outcome': True, 'work_difference_percent': 0.0} for number in range(12)]
        by_key = {(number, name): {'energy_kj': energy + number % 3, 'slowdown_mean': 1.0 + number % 3 / 100 + (name == 'Drain') / 5}
                  for number in range(12) for name, energy in (('Drain', 91.0), ('None', 100.0))}
        table = report_dynamic.comparison_table(['Drain'], pairs, by_key, dict(enumerate(range(12))))
        facts = report_text.decisions({'tables': {'comparisons': table}}, report_text_dynamic.MEASURES).value
        energy, slowdown = (next(fact.text for fact in facts if word in fact.text) for word in ('LOWER', 'HIGHER'))
        self.assertRegex(energy, r'^\*\*Drain against None, energy: LOWER\.\*\* -8\.\d+ % on average, interval .* from 12 workloads\. Mean difference in work done: 0\.00 %\.$')
        self.assertTrue(slowdown.endswith('from 12 workloads.'), slowdown)

    def test_only_none_is_a_baseline(self):
        write_run(self.run_directory, config(), trace((0, 1000, 1, 10)))
        with self.assertRaisesRegex(ValueError, 'always compared with None'):
            report_dynamic.collect(self.run_directory, 'Drain')


class StaticTableTest(Folder):
    SCORES = {'HO': (0.5, 0.6), 'FirstFit': (1.0, 0.8), 'BestFit': (1.0, None)}

    def static(self, workloads=('a', 'b')):
        document = {**scenario_runner.PRESETS['known-answer-tight'], 'replications': 2, 'algorithms': list(self.SCORES)}
        resolved = scenario_runner.resolve_config(scenario_runner.request_json(document))
        budget = scenario_runner.planned_work(resolved)['evaluation_budget']
        for name in ('config', 'raw'):
            (self.run_directory / name).mkdir(parents=True)
        (self.run_directory / 'config/resolved.json').write_text(json.dumps(resolved))
        (self.run_directory / 'run.json').write_text(json.dumps(dict(
            run_id='r', config_name='c', config_sha256='h', source_version='v', artifact_sha256=None, git_revision='g', git_dirty=False,
            expected_cases=6, successful_cases=5, no_placement_cases=1, feasibility=[{'kind': 'UNPROVED'}] * 2)))
        columns = ('replication', 'algorithm', 'scenario_sha256', 'status', 'error_code', 'error_message', 'evaluations',
                   'allocation_wall_ns', *report_static.CASE_VALUES.values())
        cases = [(number, name, workloads[number], 'RUN_OK', '', '', budget, 2000000, value, 10 * value, 1000 * value, value)
                 if value is not None else (number, name, workloads[number], 'NO_PLACEMENT', 'NONE', 'nothing fits', 1, 0, '', '', '', '')
                 for number in range(2) for name, value in ((name, values[number]) for name, values in self.SCORES.items())]
        # Nothing is feasible at first; the final score is found at evaluation 3 in replication 0 and at 5 in replication 1.
        trace_rows = [(number, 'HO', step, '' if step < 2 else self.SCORES['HO'][number] if step >= at else 0.9)
                      for number, at in enumerate((3, 5)) for step in range(1, budget + 1)]
        for file, header, rows in (('cases', columns, cases),
                                   ('evaluations', ('replication', 'algorithm', 'evaluation', 'best_objective_score'), trace_rows)):
            with (self.run_directory / f'raw/{file}.csv').open('w', newline='') as stream:
                csv.writer(stream, lineterminator='\n').writerows([header, *rows])
        return report_static.collect(self.run_directory, None, 'checked')

    def test_pairs_missing_cases_and_ties(self):
        data = self.static()
        tables = data['tables']
        self.assertEqual('FirstFit', data['baseline'])
        self.assertAlmostEqual(-50, tables['pairs'].index[0, 'HO']['objective_percent'])
        self.assertAlmostEqual(-25, tables['pairs'].index[1, 'HO']['objective_percent'])
        self.assertIsNone(tables['pairs'].index[1, 'BestFit']['objective_percent'])
        row = tables['comparisons'].index['objective_score', 'HO']
        self.assertAlmostEqual(-37.5, row['mean_percent'])
        self.assertEqual('SMALL_SAMPLE', row['reason'])
        row = tables['comparisons'].index['objective_score', 'BestFit']
        self.assertEqual((1, 1, 'MISSING_PAIRS'), (row['pairs'], row['ties'], row['reason']))
        self.assertEqual([(1, 'BestFit')], list(tables['failures'].index))
        self.assertEqual((1, 1, 1.0), tuple(tables['algorithms'].index[('BestFit',)][key]
                                            for key in ('placed', 'no_placement', 'objective_score_mean')))

    def test_convergence_and_evaluations_until_best(self):
        tables = self.static()['tables']
        rows = {key[1]: row['mean_best_score'] for key, row in tables['convergence'].index.items()}
        self.assertIsNone(rows[1])
        self.assertAlmostEqual(0.9, rows[2])
        self.assertAlmostEqual((0.5 + 0.9) / 2, rows[3])
        self.assertAlmostEqual(0.55, rows[max(rows)])
        self.assertEqual(4, tables['algorithms'].index[('HO',)]['evaluations_to_best_median'])

    def test_the_same_workload_twice_is_one_workload(self):
        data = self.static(workloads=('a', 'a'))
        self.assertEqual(1, data['workloads'])
        self.assertEqual('SAME_WORKLOAD', data['tables']['comparisons'].index['objective_score', 'HO']['reason'])

    def test_an_unknown_baseline_names_the_choices(self):
        self.static()
        with self.assertRaisesRegex(ValueError, 'HO, FirstFit, BestFit'):
            report_static.collect(self.run_directory, 'Other')

    def test_a_chosen_baseline_is_named_as_chosen(self):
        self.static()
        for baseline, expected in ((None, 'default'), ('FirstFit', 'default'), ('HO', 'chosen')):
            report = report_text_static.build(report_static.collect(self.run_directory, baseline))
            self.assertEqual(expected, report.settings['baseline_source'])
            self.assertEqual(expected == 'chosen', 'replaces the default, FirstFit' in report_markdown.markdown(report))

    def test_the_placement_of_the_user(self):
        def text(baseline=None):
            return report_markdown.markdown(report_text_static.build(report_static.collect(self.run_directory, baseline)))
        self.static()
        self.assertNotIn('Given', text())
        # The same run, but its third algorithm is Given and has a placement in both replications.
        for name in ('config/resolved.json', 'raw/cases.csv'):
            path = self.run_directory/name
            path.write_text(path.read_text().replace('BestFit', 'Given').replace('1,Given,b,NO_PLACEMENT,NONE,nothing fits,1,0,,,,', '1,Given,b,RUN_OK,,,1,2000000,1.0,10.0,1000.0,1.0'))
        resolved = json.loads((self.run_directory/'config/resolved.json').read_text())
        (self.run_directory/'config/resolved.json').write_text(json.dumps({**resolved, 'placement': {'file': 'now.csv'}}))
        (self.run_directory/'raw/placements.csv').write_text('replication,algorithm,vm_id,host_id\n' + ''.join(
            f'{number},{name},{vm},{vm if name == "Given" else 0}\n' for number in (0, 1) for name in self.SCORES if name != 'BestFit' for vm in (0, 1))
            + ''.join(f'{number},Given,{vm},{vm}\n' for number in (0, 1) for vm in (0, 1)))
        shown = text()
        self.assertIn('Your placement (Given) uses 2 hosts and 10.0 W. The best one that was found, by HO, uses 1 host and 5.0 W, which saves 50.0 % of the power.', shown)
        self.assertIn('make this report with `--baseline Given`', shown)
        self.assertIn('/config/requested.json --placement RUN_DIRECTORY/config/placement.csv', shown)
        self.assertNotIn('make this report with', text('Given'))
        times = {key[1]: row['placement_time_ms'] for key, row in report_static.collect(self.run_directory)['tables']['cases'].index.items()}
        self.assertEqual({'HO': 2.0, 'FirstFit': 2.0, 'Given': None}, times)

    def test_checkpoints_keep_both_ends(self):
        for budget in (1, 2, 30, 1230):
            points = report_static.checkpoints(budget)
            self.assertEqual((1, budget), (points[0], points[-1]))
            self.assertEqual(sorted(set(points)), points)

    def test_the_report_of_a_run_with_gaps(self):
        text = report_markdown.markdown(report_text_static.build(self.static()))
        self.assertIn('nothing fits', text)
        self.assertIn('MISSING_PAIRS', text)


class TraceabilityTest(Folder):
    def test_every_fact_can_be_read_back_from_the_csv_files(self):
        data = self.dynamic(busy_config())
        report = report_text_dynamic.build(data)
        evidence = report_markdown.evidence(report, 1)
        tables = {table.file: list(csv.DictReader(io.StringIO(table.csv()))) for table in report.tables.values()}
        checked = 0
        for fact in evidence['facts']:
            for number in fact['cells']:
                matches = [row for row in tables[number['file']] if all(row[key] == str(value) for key, value in number['row'].items())]
                self.assertEqual(1, len(matches), number)
                self.assertEqual('' if number['value'] is None else str(number['value']), matches[0][number['column']])
                checked += 1
        self.assertGreaterEqual(checked, 10)
        self.assertLessEqual(len(evidence['facts']), report_markdown.MAX_FACTS)

    def test_a_statement_needs_an_existing_cell(self):
        table = Table('t', 'T', ('a',), [Column('a', 'A'), Column('b', 'B', 1)], [{'a': 'x', 'b': 1.26}])
        self.assertIn('1.3', say('b is {b}', b=table.at('x', 'b')).text)
        with self.assertRaises(KeyError):
            table.at('y', 'b')

    def test_the_page_is_self_contained(self):
        page = report_html.page(report_text_dynamic.build(self.dynamic(busy_config())))
        self.assertIsNone(re.search(r'<script|<link|@import|url\(|\bsrc=|href="(?!#|tables/|report|evidence|manifest)', page))
        self.assertIn('<svg', page)
        self.assertIn('prefers-color-scheme:dark', page)

    def test_the_box_of_many_values_has_the_quartiles_of_the_tables(self):
        drawing = report_svg.strips('T', 'axis', [{'name': 'a', 'values': [(float(value), 'tip') for value in range(1, 101)]}])
        self.assertIn('middle half 25.75 to 75.25', drawing)

    def test_axis_ticks_cover_the_values_and_one_value_is_central(self):
        for low, high in ((0, 1), (-12.4, 0), (17000, 27500), (24, 24), (0, 0), (-3, -3)):
            values, _ = report_svg.ticks(low, high)
            self.assertTrue(values[0] <= low and high <= values[-1], (low, high, values))
            if low == high:
                self.assertAlmostEqual(0.5, (low - values[0]) / (values[-1] - values[0]), delta=0.2)

    def test_a_name_from_the_run_cannot_add_markup(self):
        data = self.dynamic(config(), (0, 1000, 1, 10))
        data['resolved']['name'] = '<img src=x>'
        self.assertNotIn('<img', report_html.page(report_text_dynamic.build(data)))


if __name__ == '__main__':
    unittest.main()
