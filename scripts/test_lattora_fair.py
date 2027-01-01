"""A screen never claims more than the data proves: what is compared, on which sets of VMs or days, and what is said when that is not possible."""
import re
from types import SimpleNamespace
import unittest

from lattora_cases import Scene, compared, compared_days
import lattora_runs as runs
from lattora_run_text import comparison, headline, method
import report_static
import report_stats
import test_dynamic_runner
import test_lattora_app
from test_lattora_json import Call

A_PERCENT = re.compile(r'\d %')


class StaticTests(Call):
    def scene(self, places, **more):
        names = list(dict.fromkeys(name for _, name in places))
        folder = test_lattora_app.ScreenTests.scenario_run(self, places, algorithms=names, replications=1 + max(number for number, _ in places), **more)
        scene = Scene(runs.read(folder))
        self.assertIsNone(scene.problem and scene.problem.message)
        return scene

    def made(self, values, goal='power', **more):
        """A scene with these energies in J, or scores: {algorithm: {set: value}}."""
        scene = Scene.__new__(Scene)
        of = 1 + max((number for found in values.values() for number in found), default=0)
        scene.day, scene.found, scene.improved, scene.crowded, scene.data = None, {}, {}, False, {'resolved_config': {'objective': {'kind': goal}}}
        scene.energy = {('s', number, name): {'observed_energy_j': value * 1000, 'objective_score': value, 'evaluations': 1 if name == 'FirstFit' else 90} for name, found in values.items() for number, value in found.items()}
        scene.result = {'algorithms': [{'name': name, 'workload': 's', 'cases': len(found), 'without_placement': of - len(found)} for name, found in values.items()]}
        scene.cases = {key: SimpleNamespace(used=2) for key in scene.energy}
        return scene

    def test_only_the_sets_that_all_of_them_placed_are_compared(self):
        scene = self.scene({(0, 'FirstFit'): [0, 0], (0, 'BestFit'): [0, 1], (1, 'FirstFit'): None, (1, 'BestFit'): [2, 3]})
        title, rows, lost, warned = comparison(scene, scene.best())
        self.assertEqual((title, lost, warned), ('Energy, 1 of 2 workloads', [('FirstFit', 'no placement for 1 workload')], ['Only workloads that all of them placed are compared.']))
        self.assertEqual([row[0] for row in rows], ['FirstFit', 'BestFit'])
        # The numbers are those of `lattora report`.
        cases = {(number, name): {'objective_score': 1, 'energy_j': 1000 * scene.energy_of(key) if (key := ('own', number, name)) in scene.energy else None, 'workload': 'x'}
                 for number in (0, 1) for name in ('FirstFit', 'BestFit')}
        first, second = report_static.pair_table(['FirstFit', 'BestFit'], 'FirstFit', cases, 2).rows
        self.assertEqual(scene.fair('own').percent('BestFit'), first['energy_percent'])
        self.assertIsNone(second['energy_percent'])

    def test_without_a_common_set_there_is_no_percentage_no_bar_and_no_winner(self):
        scene = self.scene({(0, 'FirstFit'): [0, 0], (0, 'BestFit'): None, (1, 'FirstFit'): None, (1, 'BestFit'): [2, 3]})
        title, rows, lost, warned = comparison(scene, scene.best())
        self.assertEqual((title, rows), ('No comparison', []))
        self.assertEqual(lost, [('FirstFit', 'placed 1 of 2 workloads'), ('BestFit', 'placed 1 of 2 workloads')])
        self.assertEqual(warned, ['No workload was finished by all of them, so their energy cannot be compared.'])
        self.assertNotRegex(' '.join((title, *warned, *headline(scene), method(scene, scene.best()))), A_PERCENT)

    def test_an_algorithm_that_placed_nothing_leaves_the_others_comparable(self):
        title, rows, lost, warned = comparison(self.made({'FirstFit': {0: 100, 1: 200}, 'HO': {0: 110, 1: 220}, 'GA': {}}), ('s', 0, 'HO'))
        self.assertEqual((title, [row[3] for row in rows], lost), ('Energy, mean of 2 workloads', ['least', '+10.0 %'], [('GA', 'no placement for 2 workloads')]))
        self.assertEqual(warned, [])

    def test_a_tie_is_not_better(self):
        for near in (100, 100 * (1 + 1e-13), 100 * (1 - 1e-13)):
            scene = self.made({'HO': {0: 100, 1: 100}, 'FirstFit': {0: near, 1: near}})
            self.assertNotIn('better', method(scene, ('s', 0, 'HO')))
            self.assertEqual([row[3] for row in comparison(scene, ('s', 0, 'HO'))[1]], ['equal', 'equal'])
        self.assertEqual(report_stats.difference(100 * (1 + 1e-13), 100), (0, 0))

    def test_a_search_that_lost_to_a_simple_rule_is_never_excused(self):
        def said(values, short=False, **more):
            scene = self.made(values, **more)
            scene.improved = {('s', 0, 'GA'): (9, .3)}
            return method(scene, ('s', 0, 'GA'), short)
        self.assertTrue(said({'GA': {0: 90}, 'FirstFit': {0: 80}, 'BestFit': {0: 85}}).endswith(' FirstFit did better with one try.'))
        self.assertTrue(said({'GA': {0: 90, 1: 70}, 'FirstFit': {0: 80, 1: 75}}).endswith(' FirstFit did better on average with one try.'))
        self.assertTrue(said({'GA': {0: 90}, 'FirstFit': {0: 80}}, goal='weighted').endswith(' FirstFit reached a better score with one try.'))
        self.assertRegex(said({'GA': {0: 90, 1: 70}, 'FirstFit': {0: 80, 1: 75}}, short=True), r'^GA: [\d,]+ tries, too short\. The second half still saved 30\.0 %\. FirstFit did better on average\.$')
        for fair in ({'GA': {0: 90}, 'FirstFit': {0: 95}}, {'GA': {0: 90}, 'HO': {0: 80}}, {'GA': {0: 90, 1: 900}, 'FirstFit': {0: 95}}, {'GA': {0: 90}, 'FirstFit': {1: 1}}):
            self.assertNotIn('one try', said(fair))


class DayTests(unittest.TestCase):
    def scene(self, days, names=('None', 'Drain')):
        """`days`: for each day {planner: (energy, work, how the VMs ended)}."""
        cases = [{'replication': str(number), 'replanner': name, 'energy_mj': str(day[name][0] * 10 ** 6), 'work_done_mips_ms': str(day[name][1]), 'moves_done': '3', 'boots': '1',
                  **dict.fromkeys(('finished', 'rejected', 'unfinished', 'violations', 'undecided'), '1')} for number, day in enumerate(days) for name in names]
        outcomes = {(str(number), name): day[name][2] for number, day in enumerate(days) for name in names}
        scene = Scene.__new__(Scene)
        scene.day = SimpleNamespace(fair=compared_days(cases, outcomes, names, len(days)), names=list(names), hosts=[0] * 8, replications=len(days), lit=lambda key: 4)
        scene.data, scene.problem, scene.cases, scene.words = {'state': 'complete'}, None, {}, None
        return scene

    def said(self, scene, key=(0, 'Drain')):
        return comparison(scene, key), headline(scene, key), headline(scene, key, True)

    def test_a_day_with_other_work_does_not_count(self):
        scene = self.scene([{'None': (100, 50, 'a'), 'Drain': (90, 50, 'a')}, {'None': (200, 50, 'a'), 'Drain': (180, 50, 'a')}, {'None': (100, 50, 'a'), 'Drain': (30, 9, 'b')}])
        (title, rows, lost, warned), whole, short = self.said(scene)
        self.assertEqual((title, warned), ('Energy, 2 of 3 days', ['Only days on which every VM ended the same way are compared.']))
        self.assertEqual([(row[0], row[1], row[3]) for row in rows], [('Drain', 270, '-10.0 %'), ('None', 300, '')])
        for title, facts in (whole, short):
            self.assertEqual(title, 'Drain needs 10.0 % less energy than no moves')
            self.assertIn('In 2 of 3 simulated days: only there every VM ended the same way.', facts)
            self.assertIn('6 moves', facts)

    def test_more_work_on_one_day_does_not_hide_less_on_another(self):
        scene = self.scene([{'None': (100, 50, 'a'), 'Drain': (70, 60, 'a')}, {'None': (100, 50, 'a'), 'Drain': (80, 40, 'a')}])
        (_, _, _, warned), whole, short = self.said(scene)
        self.assertEqual(warned, ['The work done differs too: Drain 20.0 %.'])
        for title, facts in (whole, short):
            self.assertEqual(title, 'Drain needs 25.0 % less energy than no moves, but the work differs too')
            self.assertIn('The work done differs by 20.00 % a day, so part of the difference is not saved energy.', facts)
            self.assertNotIn('the same work', facts)
        self.assertIn('the same work done', headline(self.scene([{'None': (100, 50, 'a'), 'Drain': (70, 50, 'a')}]), (0, 'Drain'))[1])
        self.assertIn('0.05 % less work done', headline(self.scene([{'None': (100, 10000, 'a'), 'Drain': (70, 9995, 'a')}]), (0, 'Drain'))[1])

    def test_without_a_common_day_there_is_no_percentage(self):
        unequal = self.scene([{'None': (100, 50, 'a'), 'Drain': (30, 9, 'b')}])
        apart = self.scene([{'None': (100, 50, 'a'), 'Drain': (30, 50, 'a'), 'HO': (30, 50, 'b')}, {'None': (100, 50, 'a'), 'Drain': (30, 50, 'b'), 'HO': (30, 50, 'a')}], ('None', 'Drain', 'HO'))
        for scene in (unequal, apart):
            (title, rows, lost, warned), *said = self.said(scene)
            self.assertEqual((title, rows), ('No comparison', []))
            self.assertTrue(lost)
            for title, facts in said:
                self.assertNotRegex(' '.join((title, facts, *warned)), A_PERCENT)
                self.assertIn('cannot be compared', facts)

    def test_one_planner_with_other_work_leaves_the_others_comparable(self):
        scene = self.scene([{'None': (100, 50, 'a'), 'Drain': (70, 50, 'a'), 'HO': (10, 5, 'b')}], ('None', 'Drain', 'HO'))
        (title, rows, lost, _), *_ = self.said(scene)
        self.assertEqual((title, [row[0] for row in rows], lost), ('Energy, 1 day', ['Drain', 'None'], [('HO', 'not the same VMs finished')]))
        self.assertIn('cannot be compared', headline(scene, (0, 'HO'))[1])

    def test_a_real_record_gives_the_numbers_of_the_result(self):
        fixture = test_dynamic_runner.DynamicRunnerTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        scene = Scene(runs.read(fixture.run_with('complete', '--config', str(fixture.write()))[2]))
        self.assertIsNone(scene.problem and scene.problem.message)
        fair, overall = scene.fair(None), {pair['algorithm']: pair for pair in scene.result['overall']}
        self.assertTrue(overall)
        for name, pair in overall.items():
            self.assertEqual(len(fair.sets), pair['replications_with_same_outcome'])
            self.assertAlmostEqual(fair.percent(name), -pair['saving_percent'], 6)
        for row in scene.result['algorithms']:
            self.assertAlmostEqual(next(kj for name, kj, _ in fair.rows if name == row['name']), row['energy_kj_total'], 5)


class RuleTests(unittest.TestCase):
    def test_the_order_and_the_percentages_come_from_the_same_sets(self):
        fair = compared({'A': {0: 100, 1: 100}, 'B': {0: 90}, 'C': {}}, 2)
        self.assertEqual((fair.sets, [name for name, *_ in fair.rows]), ([0], ['B', 'A']))
        self.assertAlmostEqual(fair.percent('A'), 100 / 9)
        self.assertIsNone(fair.percent('C'))
        self.assertEqual(compared({}, 0).rows, [])


if __name__ == '__main__':
    unittest.main()
