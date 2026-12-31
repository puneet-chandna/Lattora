"""Dynamic model: the four hand-worked cases, move results, ties at one instant, configurations and traces."""
from collections import namedtuple
import hashlib
from itertools import product
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import dynamic_model as model
import search_replay
from scenario_runner import ConfigError
from statistics_validator import JavaRandom, seed

HOST = {'count': 1, 'pes': 4, 'mips_per_pe': 1000, 'ram_mib': 8192, 'bw_mbps': 1000, 'storage_mib': 10000,
        'idle_w': 100, 'max_w': 200, 'migration_mib_per_s': 128}
Result = namedtuple('Result', 'case hosts vms rounds moves')
Row = {path: namedtuple('Row', header.split(',')[2:]) for path, header in model.HEADERS.items()}


def config(count=1, boot=None, moves=None, **changes):
    """A small valid configuration; `boot` is (boot_ms, boot_w) and turns empty hosts off, `moves` adds Drain."""
    host = dict(HOST, count=count)
    document = {'config_version': 1, 'name': 'case', 'master_seed': 7, 'replications': 1, 'horizon_ms': 100000,
                'unused_hosts': 'idle', 'arrival_rule': 'FirstFit', 'max_wait_ms': 60000, 'replanners': ['None'],
                'hosts': [host], 'trace': {'file': 'vms.csv'}}
    if boot is not None:
        document['unused_hosts'] = 'off'
        host['boot_ms'], host['boot_w'] = boot
    if moves is not None:
        document.update({'replanners': ['None', 'Drain'], 'replan_every_ms': 60000, 'max_moves_per_round': 1000,
                         'move_price_j_per_gib': 0, **moves})
    return {**document, **changes}


def trace(*rows):
    """Rows of (arrival_ms, run_ms, pes, ram_mib) as trace bytes; other sizes are small enough never to matter."""
    lines = [f'{vm},{arrival},{run},{pes},1000,{ram},10,100' for vm, (arrival, run, pes, ram) in enumerate(rows)]
    return ('\n'.join([','.join(model.TRACE_FIELDS), *lines]) + '\n').encode()


def run(document, *rows, replanner=None):
    resolved = model.resolve(document)
    rounds, moves = [], []
    case = model.Simulation(resolved, model.parse_trace(trace(*rows), resolved), replanner or resolved['replanners'][-1],
                            lambda row: rounds.append(Row['raw/rounds.csv'](*row)),
                            lambda row: moves.append(Row['raw/moves.csv'](*row))).run()
    return Result(Row['raw/cases.csv'](*case.case_row('sha')), [Row['raw/hosts.csv'](*row) for row in case.host_rows()],
                  [Row['raw/vms.csv'](*row) for row in case.vm_rows()], rounds, moves)


def joules(host):
    return (host.energy_idle_mj + host.energy_cpu_mj + host.energy_boot_mj) / 1000


class HandCaseTest(unittest.TestCase):
    """Section 10 of docs/dynamic-model.md."""

    def test_arrival_boot_and_departure(self):
        result = run(config(boot=(10000, 150)), (5000, 60000, 2, 1024))
        self.assertEqual([10500000, 1500000, 1], [result.case.energy_mj, result.case.energy_boot_mj, result.case.boots])
        self.assertEqual((0, 'FINISHED', 0, 0, 5000, 15000, 75000, 0, 0, 'VIOLATION'), tuple(result.vms[0]))
        result = run(config(), (5000, 60000, 2, 1024))
        self.assertEqual([13000000, 0, 0], [result.case.energy_mj, result.case.energy_boot_mj, result.case.boots])
        self.assertEqual((0, 'FINISHED', 0, 0, 5000, 5000, 65000, 0, 0, 'OK'), tuple(result.vms[0]))

    def test_contention_rejection_and_unfinished_work(self):
        result = run(config(horizon_ms=120000), (0, 60000, 4, 10), (20000, 30000, 4, 10), (30000, 60000, 4, 10),
                     (35000, 30000, 4, 10))
        self.assertEqual([(0, 'FINISHED', 0, 0, 0, 0, 60000, 0, 0, 'OK'),
                          (1, 'FINISHED', 0, 0, 60000, 60000, 90000, 0, 0, 'VIOLATION'),
                          (2, 'UNFINISHED', 0, 0, 90000, 90000, None, 0, 3000000, 'VIOLATION'),
                          (3, 'REJECTED', None, None, None, None, 95000, 0, 3000000, 'VIOLATION')], list(map(tuple, result.vms)))
        case = result.case
        self.assertEqual((24000000, 480000000, 2, 1, 1, 3, 0), (case.energy_mj, case.work_done_mips_ms, case.finished,
                         case.rejected, case.unfinished, case.violations, case.undecided))

    MOVE_THAT_PAYS = ((0, 40000, 3, 1024), (0, 200000, 1, 2048), (0, 200000, 2, 4096))

    def test_a_move_that_pays_off(self):
        document = config(2, (0, 0), {}, horizon_ms=220000)
        result = run(document, *self.MOVE_THAT_PAYS)
        self.assertEqual([12500, 33340], list(map(joules, result.hosts)))
        self.assertEqual((45840000, 1, 2048), (result.case.energy_mj, result.case.moves_done, result.case.ram_moved_mib))
        self.assertEqual([(1, 1, 1, 0, 1, 60000, 60000, 76000, 'DONE')], list(map(tuple, result.moves)))
        self.assertEqual((1, 'FINISHED', 0, 1, 0, 0, 201600, 1, 0, 'OK'), tuple(result.vms[1]))
        # Predicted 275 W against 175 W over 60 s, then nothing left to gain.
        self.assertEqual((1, 60000, 2, 16500000, 10500000, 1), tuple(result.rounds[0]))
        self.assertEqual([1, 1], [row.evaluations for row in result.rounds[1:]])
        self.assertEqual([28000, 30000], list(map(joules, run(document, *self.MOVE_THAT_PAYS, replanner='None').hosts)))

    def test_the_move_price_stops_a_move_at_3000_joules_per_gib(self):
        # At 3000 the first step only equals staying, so host 1 is tried as well.
        for price, moves, evaluations in ((2999, 1, 2), (3000, 0, 3)):
            result = run(config(2, (0, 0), {'move_price_j_per_gib': price}, horizon_ms=120000), *self.MOVE_THAT_PAYS)
            self.assertEqual((moves, evaluations, 16500000), (len(result.moves), result.rounds[0].evaluations, result.rounds[0].score_stay_mj))
        self.assertEqual(16500000, result.rounds[0].score_plan_mj)

    REJECTED_MOVE = ((0, 100000, 1, 2048), (0, 100000, 1, 4096), (0, 40000, 2, 1024), (0, 100000, 2, 1024),
                     (70000, 20000, 1, 3072))

    def test_a_rejected_move_that_wastes_energy(self):
        document = config(2, (0, 0), {}, horizon_ms=120000)
        result = run(document, *self.REJECTED_MOVE)
        self.assertEqual([16400, 16340], list(map(joules, result.hosts)))
        self.assertEqual([(1, 1, 0, 0, 1, 60000, 60000, 76000, 'DONE'), (1, 2, 1, 0, 1, 60000, None, 76000, 'REJECTED')],
                         list(map(tuple, result.moves)))
        self.assertEqual((101600, 1), (result.vms[0].end_ms, result.vms[4].first_host))
        self.assertEqual([17000, 15500], list(map(joules, run(document, *self.REJECTED_MOVE, replanner='None').hosts)))


class MoveTest(unittest.TestCase):
    """Two hosts, planning every 10 s; VM 0 leaves early so that host 0 is the one to empty."""

    def moves(self, *rows, horizon=30000, count=2, **changes):
        settings = {'replan_every_ms': 10000, **changes}
        return run(config(count, (0, 0), settings, horizon_ms=horizon), *rows)

    def results(self, result):
        return [(move.vm_id, move.start_ms, move.end_ms, move.result) for move in result.moves]

    def test_a_vm_that_finishes_during_its_move_aborts_it_and_frees_both_hosts(self):
        # VM 1 (1 core) needs 1.8 s more; at 90% speed it ends at 12.0 s, before the 16 s copy.
        result = self.moves((0, 5000, 3, 10), (0, 11800, 1, 2048), (0, 100000, 2, 10), (12000, 1000, 2, 8182))
        self.assertEqual([(1, 10000, 12000, 'ABORTED')], self.results(result))
        self.assertEqual((0, 0, 0), (result.vms[1].last_host, result.vms[1].moves_done, result.case.ram_moved_mib))
        # A VM needing all RAM beside VM 2 starts at that very instant.
        self.assertEqual(12000, result.vms[3].start_ms)

    def test_a_finish_at_the_end_of_the_move_still_aborts_it(self):
        # 14.4 s of work left at 10 s is exactly the work of the 16 s move.
        result = self.moves((0, 5000, 3, 10), (0, 24400, 1, 2048), (0, 100000, 2, 10))
        self.assertEqual([(1, 10000, 26000, 'ABORTED')], self.results(result))

    TWO_MOVES = ((0, 5000, 2, 10), (0, 100000, 1, 1024), (0, 100000, 1, 1024), (0, 100000, 2, 10))

    def test_moves_share_a_host_one_at_a_time_and_plan_order_counts(self):
        self.assertEqual([(1, 10000, 18000, 'DONE'), (2, 18000, 26000, 'DONE')], self.results(self.moves(*self.TWO_MOVES)))

    def test_a_planned_move_is_dropped_by_a_finish_a_new_plan_or_the_horizon(self):
        rows = list(self.TWO_MOVES)
        rows[2] = (0, 15000, 1, 1024)
        self.assertEqual([(2, None, 15000, 'DROPPED'), (1, 10000, 18000, 'DONE')], self.results(self.moves(*rows)))
        rows = [row if vm != 1 else (0, 100000, 1, 2048) for vm, row in enumerate(self.TWO_MOVES)]
        result = self.moves(*rows, horizon=25000)
        # At 20 s VM 1 is still moving; the old plan for VM 2 goes and the new one names it again.
        self.assertEqual([(1, 2, 20000, 'DROPPED'), (1, 1, 25000, 'CUT'), (2, 1, 25000, 'DROPPED')],
                         [(move.round, move.plan_order, move.end_ms, move.result) for move in result.moves])
        self.assertEqual((0, 0), (result.vms[1].last_host, result.vms[1].moves_done))

    def test_horizon_at_a_move_end_and_at_a_finish(self):
        rows = self.TWO_MOVES
        at_end = self.moves(*rows, horizon=18000)
        self.assertEqual([(1, 10000, 18000, 'DONE'), (2, None, 18000, 'DROPPED')], self.results(at_end))
        self.assertEqual(1, at_end.vms[1].last_host)
        self.assertEqual('CUT', self.moves(*rows, horizon=17999).moves[0].result)
        for horizon, status in ((50000, 'FINISHED'), (49999, 'UNFINISHED')):
            result = run(config(horizon_ms=horizon), (0, 50000, 1, 10))
            self.assertEqual((status, 0 if status == 'FINISHED' else 100),
                             (result.vms[0].status, result.vms[0].remaining_percent_ms))

    def test_a_target_that_is_off_or_booting_rejects_the_move(self):
        # Planned at 15 s: VM 0 to host 1 (15..28 s) and then VM 1 to host 2, whose only VM leaves at 20 s.
        rows = [(0, 90000, 1, 1664), (0, 90000, 1, 10), (0, 90000, 3, 10), (0, 10000, 3, 10)]
        for late, boots in ((), 1), (((25000, 9000, 4, 10),), 2):
            result = run(config(3, (10000, 50), {'replan_every_ms': 15000}, horizon_ms=32000), *rows, *late)
            self.assertEqual([(0, 1, 15000, 28000, 'DONE'), (1, 2, None, 28000, 'REJECTED')],
                             [(m.vm_id, m.target, m.start_ms, m.end_ms, m.result) for m in result.moves if m.round == 1])
            self.assertEqual((boots, 0), (result.hosts[2].boots, result.vms[1].last_host))

    def test_max_moves_per_round_refuses_the_whole_host(self):
        rows = (*self.TWO_MOVES[:3], *[(0, 100000, 1, 10)] * 2)
        result = self.moves(*rows, max_moves_per_round=1)
        self.assertEqual(([], [1, 1]), (result.moves, [row.evaluations for row in result.rounds]))
        self.assertEqual(2, self.moves(*rows, max_moves_per_round=2).rounds[0].moves_planned)

    def test_a_later_move_overtakes_one_that_waits(self):
        # Host 0 is emptied into host 1 and host 2 into host 3; VM 2 waits for VM 1, VM 5 does not.
        rows = [(0, 5000, 2, 10), (0, 90000, 1, 1024), (0, 90000, 1, 1024),
                (0, 5000, 2, 10), (0, 90000, 2, 1024), (0, 90000, 2, 10), (0, 5000, 2, 10), (0, 90000, 2, 10), (0, 5000, 2, 10)]
        result = self.moves(*rows, count=4)
        self.assertEqual([(1, 1, 0, 1), (2, 2, 0, 1), (3, 5, 2, 3)],
                         sorted((m.plan_order, m.vm_id, m.source, m.target) for m in result.moves))
        self.assertEqual([10000, 18000, 10000], [m.start_ms for m in sorted(result.moves, key=lambda m: m.vm_id)])

    def test_no_slowdown_and_the_strongest_slowdown(self):
        rows = ((0, 5000, 3, 10), (0, 20000, 1, 1024), (0, 100000, 2, 10))
        self.assertEqual(20000, self.moves(*rows, migration_slowdown_percent=0).vms[1].end_ms)
        # 8 s at 10% do 0.8 s of the 10 s left.
        self.assertEqual(27200, self.moves(*rows, migration_slowdown_percent=90).vms[1].end_ms)


class SameInstantTest(unittest.TestCase):
    """Each neighbouring pair of steps, made due at the same instant."""

    def test_finish_before_move_end(self):
        # VM 3 leaves the target at 18 s, the instant VM 1 arrives there; VM 2 moves next and needs both to be done.
        result = run(config(2, (0, 0), {'replan_every_ms': 10000}, horizon_ms=30000),
                     (0, 5000, 2, 10), (0, 90000, 2, 1024), (0, 18000, 1, 10), (0, 90000, 1, 10))
        self.assertEqual((18000, 18000, 'DONE'), (result.vms[2].end_ms, result.moves[0].end_ms, result.moves[0].result))

    def test_boot_end_before_arrival(self):
        result = run(config(boot=(10000, 50), horizon_ms=30000), (0, 5000, 2, 10), (10000, 5000, 2, 10))
        # The second VM arrives as the boot ends: the host is already on, so it starts at once, without another boot.
        self.assertEqual([(0, 10000), (10000, 10000)], [(vm.placed_ms, vm.start_ms) for vm in result.vms])
        self.assertEqual((1, 10000, 5000), (result.hosts[0].boots, result.hosts[0].booting_ms, result.hosts[0].on_ms))

    def test_a_boot_end_and_a_move_end_together(self):
        hosts = 3
        result = run(config(hosts, (8000, 50), {'replan_every_ms': 20000}, horizon_ms=60000),
                     (0, 5000, 2, 10), (0, 90000, 2, 1024), (0, 90000, 2, 10), (20000, 5000, 4, 10))
        # VM 3 boots host 2 during 20..28 s, exactly while VM 1 moves; host 0 is off by the end of that instant.
        self.assertEqual((28000, 'DONE'), (result.moves[0].end_ms, result.moves[0].result))
        self.assertEqual((2, 28000), (result.vms[3].first_host, result.vms[3].start_ms))
        self.assertEqual((8000, 20000), (result.hosts[0].booting_ms, result.hosts[0].on_ms))

    def test_finish_makes_room_for_an_arrival(self):
        result = run(config(), (0, 10000, 4, 10), (10000, 10000, 4, 10))
        self.assertEqual((10000, 'OK'), (result.vms[1].start_ms, result.vms[1].sla))

    def test_finish_and_refill_do_not_switch_the_host_off(self):
        result = run(config(boot=(3000, 50)), (0, 10000, 4, 10), (13000, 10000, 4, 10))
        self.assertEqual((13000, 1), (result.vms[1].start_ms, result.case.boots))

    def test_place_before_give_up_and_zero_waiting(self):
        rows = ((0, 10000, 4, 10), (0, 10000, 4, 10))
        self.assertEqual('FINISHED', run(config(max_wait_ms=10000), *rows).vms[1].status)
        self.assertEqual(('REJECTED', 9999), run(config(max_wait_ms=9999), *rows).vms[1][1:2] + run(
            config(max_wait_ms=9999), *rows).vms[1][6:7])
        result = run(config(max_wait_ms=0), *rows)
        self.assertEqual(['FINISHED', 'REJECTED'], [vm.status for vm in result.vms])
        self.assertEqual(0, result.vms[1].end_ms)

    def test_a_small_vm_passes_a_bigger_one(self):
        result = run(config(), (0, 20000, 3, 10), (0, 10000, 2, 10), (0, 10000, 1, 10))
        self.assertEqual([0, 20000, 0], [vm.start_ms for vm in result.vms])

    def test_placing_comes_before_planning(self):
        # At 10 s host 0 holds one small VM and could be emptied, but a VM arriving then has just filled it.
        rows = ((0, 5000, 3, 10), (0, 90000, 1, 10), (0, 90000, 2, 10))
        document = config(2, (0, 0), {'replan_every_ms': 10000}, horizon_ms=20000)
        self.assertEqual(1, run(document, *rows).rounds[0].moves_planned)
        self.assertEqual(0, run(document, *rows, (10000, 90000, 3, 10)).rounds[0].moves_planned)

    def test_a_plan_starts_moving_at_once_and_an_emptied_host_switches_off_at_once(self):
        result = run(config(2, (0, 0), {'replan_every_ms': 10000}, horizon_ms=30000),
                     (0, 5000, 3, 10), (0, 90000, 1, 1024), (0, 90000, 2, 10))
        self.assertEqual((10000, 10000, 18000), (result.moves[0].planned_ms, result.moves[0].start_ms, result.moves[0].end_ms))
        self.assertEqual(18000, result.hosts[0].on_ms)

    def test_a_move_end_makes_room_for_a_waiting_vm(self):
        result = run(config(2, (0, 0), {'replan_every_ms': 10000}, horizon_ms=30000),
                     (0, 5000, 3, 10), (0, 90000, 1, 1024), (0, 90000, 2, 10), (11000, 1000, 4, 10))
        self.assertEqual((18000, 18000, 0), (result.moves[0].end_ms, result.vms[3].start_ms, result.vms[3].first_host))

    def test_a_move_starts_before_an_empty_target_switches_off(self):
        # The cheap host 1 loses its only VM at 10 s, the instant host 0 is emptied into it.
        document = config(boot=(0, 0), moves={'replan_every_ms': 10000}, horizon_ms=15000)
        document['hosts'].append(dict(document['hosts'][0], idle_w=50, max_w=60))
        result = run(document, (0, 90000, 3, 10), (0, 10000, 2, 10))
        self.assertEqual([(0, 0, 1, 10000)], [(m.vm_id, m.source, m.target, m.start_ms) for m in result.moves])
        self.assertEqual((1, 15000), (result.hosts[1].boots, result.hosts[1].on_ms))

    def test_no_round_boot_or_rejection_at_the_horizon(self):
        self.assertEqual(1, len(run(config(1, (0, 0), {'replan_every_ms': 10000}, horizon_ms=20000), (0, 5000, 1, 10)).rounds))
        booting = run(config(boot=(10000, 50), horizon_ms=10000), (0, 5000, 1, 10))
        self.assertEqual((0, 0, 0, None, 'UNFINISHED', 500000, 'VIOLATION'), (*booting.vms[0][2:6], booting.vms[0].status,
                         booting.vms[0].remaining_percent_ms, booting.vms[0].sla))
        self.assertEqual((0, 10000), (booting.hosts[0].on_ms, booting.hosts[0].booting_ms))
        waiting = run(config(max_wait_ms=10000, horizon_ms=10000), (0, 50000, 4, 10), (0, 50000, 4, 10))
        self.assertEqual([('UNFINISHED', 'UNDECIDED')] * 2, [(vm.status, vm.sla) for vm in waiting.vms])


def searching(*names, count=2, optimizer=None, horizon_ms=25000, **changes):
    """Hosts that boot at once and switch off when empty, planned every 10 s by these searches."""
    settings = {'replan_every_ms': 10000, 'replanners': ['None', *names], 'optimizer': optimizer or {'population': 4, 'iterations': 3}}
    return config(count, (0, 0), {**settings, **changes}, horizon_ms=horizon_ms)


class SearchRoundTest(unittest.TestCase):
    """The searches as planners."""

    def first_round(self, document, *rows):
        """The first round in which a search may run."""
        found = []
        resolved = model.resolve(document)
        model.Simulation(resolved, model.parse_trace(trace(*rows), resolved), resolved['replanners'][-1],
                         choose=lambda search_round: found.append(self.copy(search_round)) or []).run()
        return found[0]

    @staticmethod
    def copy(search_round):
        """Hosts and VMs go on changing after the round, so freeze what a plan depends on."""
        Frozen = namedtuple('Frozen', 'id free host type total mips demand request')
        hosts = {host.id: Frozen(host.id, host.free, None, host.type, host.total, None, None, None) for host in search_round.case.hosts}
        search_round.targets = [hosts[host.id] for host in search_round.targets]
        search_round.vms = [Frozen(vm.id, None, hosts[vm.host.id], None, None, vm.mips, vm.demand, vm.request) for vm in search_round.vms]
        return search_round

    def test_evaluations_with_and_without_a_search(self):
        for name in model.SEARCHES:
            with self.subTest(name=name):
                # Two hosts are on at 10 s; at 20 s only VM 0 is left and its host is the only one.
                result = run(searching(name), (0, 90000, 3, 10), (0, 15000, 2, 10))
                self.assertEqual([1 + 4 + 3 * 4 * 3, 1], [row.evaluations for row in result.rounds])
                self.assertEqual(42, result.case.evaluations)
                # No VM is left at all.
                self.assertEqual([1, 1], [row.evaluations for row in run(searching(name), (0, 5000, 1, 10)).rounds])
                # VM 2 moves from 10 s to 42 s to the cheap host 0: at 20 s both hosts are on, but no other VM runs.
                document = searching(name, count=1, optimizer={'population': 20, 'iterations': 5})
                document['hosts'].insert(0, dict(document['hosts'][0], idle_w=50, max_w=60))
                moving = run(document, (0, 15000, 3, 10), (0, 5000, 1, 10), (0, 90000, 1, 4096))
                self.assertEqual([(1, 2, 0, 10000)], [(move.round, move.vm_id, move.target, move.start_ms) for move in moving.moves])
                self.assertEqual([321, 1], [row.evaluations for row in moving.rounds])
                for row in (*result.rounds, *moving.rounds):
                    self.assertEqual(row.moves_planned == 0, row.score_plan_mj == row.score_stay_mj)

    def test_genes_become_moves(self):
        # VMs 0 to 2 on host 0, VM 3 on host 1, VM 4 on host 2, where only one core is free.
        rows = ((0, 90000, 1, 10), (0, 90000, 1, 10), (0, 90000, 2, 10), (0, 90000, 1, 10), (0, 90000, 3, 10))
        rows = (*rows[:3], (0, 90000, 2, 10), *rows[4:])
        search_round = self.first_round(searching('GA', count=3), *rows)
        self.assertEqual([0, 0, 0, 1, 2], [vm.host.id for vm in search_round.vms])
        below, above = math.nextafter(0.5, 0), math.nextafter(1.0, 0)

        def moves(*genes, limit=1000):
            search_round.case.max_moves = limit
            return [(vm.id, target.id) for vm, target in search_round.place(genes, genes)]
        for genes, expected in [
                ((0.0, below, 0.3, 0.1, 0.49), []), ((0.5, 0.5, 0.6, 0, 0), []),     # host 0 is their own
                ((0.7, 0, 0, 0.5, 0), [(0, 1)]),            # VM 3 does not fit on host 0, although VM 0 leaves it
                ((0.7, 0.7, 0.7, 0, 0), [(0, 1), (1, 1)]),  # planned moves fill the target
                ((2 / 3, 0.67, 0, 0, 0), [(1, 1)]),         # (2/3 - 0.5) * 2 * 3 is just below 1 in floating point
                ((above, 1.0, 1.0, 0, 0), [(0, 2)]),
                ((0, 0, 0.7, 0.9, 0.7), [(2, 1)])]:
            with self.subTest(genes=genes):
                self.assertEqual(expected, moves(*genes))
        self.assertEqual([(0, 1)], moves(0.7, 0.7, 0, 0, 0, limit=1))

    def test_an_open_gene_matters_only_if_the_vm_could_move(self):
        search_round = self.first_round(searching('HO'), (0, 90000, 3, 10), (0, 90000, 2, 10))
        below, above = math.nextafter(0.75, 0), math.nextafter(0.75, 1)
        for low, high in (((below, 0), (above, 0)), ((0, below), (0, above))):
            # VM 0 does not fit on host 1 and stays either way; VM 1 stays on host 1 or does not fit on host 0.
            self.assertEqual([], search_round.place(low, high))
        search_round = self.first_round(searching('HO'), (0, 90000, 2, 10), (0, 5000, 2, 10), (0, 90000, 2, 10))
        for low, high in (((below, 0), (above, 0)), ((0, 0.4), (0, 0.5)), ((0.4, 0), (0.8, 0))):
            with self.subTest(low=low), self.assertRaises(search_replay.Inconclusive):
                search_round.place(low, high)
        search_round.case.max_moves = 1
        self.assertEqual(1, len(search_round.place((0.8, below), (0.8, above))))

    @staticmethod
    def every_plan(search_round):
        """All allowed plans with their scores, calculated for every host from the rules alone."""
        case, hosts = search_round.case, search_round.case.hosts
        for wanted in product([None, *search_round.targets], repeat=len(search_round.vms)):
            plan = [(vm, target) for vm, target in zip(search_round.vms, wanted) if target is not None]
            room = {target.id: list(target.free) for target in search_round.targets}
            for vm, target in plan:
                room[target.id][1:] = [have - need for have, need in zip(room[target.id][1:], vm.demand[1:])]
            if (len(plan) > case.max_moves or any(vm.host is target for vm, target in plan)
                    or min(min(free) for free in room.values()) < 0):
                continue
            mips = [sum(vm.mips for vm in search_round.vms if dict((mover.id, target) for mover, target in plan).get(
                vm.id, vm.host).id == host.id) for host in hosts]
            score = sum(host.type.idle_w * 10000 + (host.type.max_w - host.type.idle_w) * 10000 * used // host.total
                        for host, used in zip(hosts, mips) if used)
            yield plan, score + 1000 * case.price * sum(vm.request.ram_mib for vm, _ in plan) // 1024

    def test_no_search_beats_the_best_of_all_plans_and_all_reach_it(self):
        rows = ((0, 90000, 1, 100), (0, 90000, 1, 900), (0, 5000, 2, 10), (0, 90000, 2, 3000), (0, 90000, 1, 500), (0, 5000, 1, 10),
                (0, 90000, 1, 7000))
        moved = set()
        for limit, price in ((1000, 7), (2, 7), (1000, 100000)):
            for name in model.SEARCHES:
                document = searching(name, count=3, optimizer={'population': 40, 'iterations': 40}, max_moves_per_round=limit,
                                     move_price_j_per_gib=price)
                document['hosts'][0]['pes'] = 5
                search_round = self.first_round(document, *rows)
                plans = list(self.every_plan(search_round))
                for plan, score in plans:
                    self.assertEqual(score, search_round.exact_score(plan))
                best = min(score for _, score in plans)
                result = run(document, *rows).rounds[0]
                with self.subTest(name=name, limit=limit, price=price):
                    self.assertGreater(len(plans), 20)
                    self.assertEqual(best, result.score_plan_mj)
                    small = {**document, 'optimizer': {'population': 2, 'iterations': 1}}
                    self.assertGreaterEqual(run(small, *rows).rounds[0].score_plan_mj, best)
                    moved.add((limit, price, result.moves_planned > 0))
        self.assertEqual({(1000, 7, True), (2, 7, True), (1000, 100000, False)}, moved)

    def test_every_round_has_its_own_seed(self):
        resolved = model.resolve(searching(*model.SEARCHES, horizon_ms=35000))
        requests = model.parse_trace(trace((0, 90000, 3, 10), (0, 90000, 2, 10)), resolved)
        for replication, name in product((0, 4), model.SEARCHES):
            seeds, original = [], search_replay.SearchRandom
            with patch.object(search_replay, 'SearchRandom', lambda value: seeds.append(value) or original(value)):
                model.Simulation(resolved, requests, name, replication=replication).run()
            self.assertEqual([seed(7, 'dynamic', 'case', replication, 'optimizer', f'{name}:{number}') for number in (1, 2, 3)], seeds)


class RuleStartTest(unittest.TestCase):
    """RuleStartHO: the start from Drain's plan of the same round, and no repeated requests."""

    # At 10 s host 0 runs VM 1 (1 core), host 1 is off again, and hosts 2 and 3 run 3 of their 4 cores.
    ONE_TO_EMPTY = ((0, 5000, 3, 10), (0, 90000, 1, 10), (0, 5000, 4, 10), (0, 90000, 3, 10), (0, 90000, 3, 10))
    SMALL = {'population': 2, 'iterations': 1}

    def follow(self, document, *rows, name='RuleStartHO', choose=None):
        """The result, and per search its evaluations as (branches so far, stage, member, candidate, accepted) and branches."""
        searches, original = [], search_replay.run

        def noted(algorithm, population, iterations, size, draws, placements, sink, **options):
            evaluations, branches = [], []
            searches.append((evaluations, branches))
            return original(algorithm, population, iterations, size, draws, placements,
                            lambda _, iteration, stage, member, dominant, candidate, finite, accepted: evaluations.append(
                                (len(branches), stage, member, candidate, accepted)), branches.append, **options)
        with patch.object(search_replay, 'run', noted):
            if choose is None:
                return run(document, *rows, replanner=name), searches
            simulation = model.Simulation
            with patch.object(model, 'Simulation', lambda *args: simulation(*args, choose=choose)):
                return run(document, *rows, replanner=name), searches

    @staticmethod
    def moves(plan):
        return [(vm.id, target.id) for vm, target in plan]

    @staticmethod
    def draws(name, number, size, count):
        random = search_replay.SearchRandom(seed(7, 'dynamic', 'case', 0, 'optimizer', f'{name}:{number}'))
        return [[random.uniform() for _ in range(size)] for _ in range(count)]

    def test_the_first_member_is_the_plan_of_drain(self):
        # The hosts that are on are 0, 2 and 3, so host 2 is at position 1. A cheaper host 3, at position 2, is chosen instead.
        for watts, target, gene, score in ((200, 2, 0.5 + 1.5 / 6, 3750000), (150, 3, 0.5 + 2.5 / 6, 3250000)):
            document = searching('RuleStartHO', count=3, optimizer=self.SMALL, horizon_ms=15000)
            document['hosts'].append({**document['hosts'][0], 'count': 1, 'max_w': watts})
            result, [(evaluations, _)] = self.follow(document, *self.ONE_TO_EMPTY)
            first, second = (row[3] for row in evaluations[:2])
            with self.subTest(watts=watts):
                self.assertEqual(([gene, 0.25, 0.25], [(1, target)], float(score)), (first.genes, self.moves(first.plan), first.objective))
                # It draws no numbers: the second member has the first draws of the seed.
                self.assertEqual(self.draws('RuleStartHO', 1, 3, 1), [second.genes])
                self.assertEqual([('INITIAL', 0), ('INITIAL', 1)], [row[1:3] for row in evaluations[:2]])
                self.assertEqual((8, 9), (len(evaluations), result.rounds[0].evaluations))
                self.assertEqual((1, score), (result.rounds[0].moves_planned, result.rounds[0].score_plan_mj))

    def test_without_a_plan_of_drain_the_first_member_is_random(self):
        # Neither VM fits on the other host; in the second case moving is too dear.
        for rows, price in ((((0, 90000, 3, 10), (0, 90000, 3, 10)), 0),
                            (((0, 5000, 3, 10), (0, 90000, 1, 1024), (0, 90000, 2, 10)), 1000000)):
            document = searching('RuleStartHO', optimizer=self.SMALL, horizon_ms=15000, move_price_j_per_gib=price)
            self.assertEqual(0, run(document, *rows, replanner='Drain').rounds[0].moves_planned)
            result, [(evaluations, _)] = self.follow(document, *rows)
            self.assertEqual(self.draws('RuleStartHO', 1, 2, 2), [row[3].genes for row in evaluations[:2]])
            self.assertEqual((8, 9), (len(evaluations), result.rounds[0].evaluations))

    # At 10 s: VM 1 (2 cores) on host 0, VM 2 (1 core) on host 1, VM 4 (2 cores) on host 2, VM 6 (3 cores) on the big, cheap host 3.
    ALL_TO_THE_BIG_HOST = ((0, 5000, 2, 10), (0, 90000, 2, 10), (0, 90000, 1, 10), (0, 5000, 3, 10), (0, 90000, 2, 10), (0, 5000, 2, 10),
                           (0, 90000, 3, 10))

    def big_host(self, name='RuleStartHO', **changes):
        document = searching(name, count=3, optimizer=self.SMALL, horizon_ms=15000, **changes)
        document['hosts'].append({**document['hosts'][0], 'count': 1, 'pes': 8, 'max_w': 150})
        return document

    def test_a_start_that_is_already_the_best_plan_stays(self):
        drain = run(self.big_host(), *self.ALL_TO_THE_BIG_HOST, replanner='Drain')
        # The emptiest host goes first. One full host at 150 W for 10 s is the least that is possible.
        self.assertEqual([(2, 3), (1, 3), (4, 3)], [(move.vm_id, move.target) for move in sorted(drain.moves, key=lambda move: move.plan_order)])
        self.assertEqual((4, 1500000), (drain.rounds[0].evaluations, drain.rounds[0].score_plan_mj))
        result, [(evaluations, _)] = self.follow(self.big_host(), *self.ALL_TO_THE_BIG_HOST)
        self.assertEqual([(1, 3), (2, 3), (4, 3)], [(move.vm_id, move.target) for move in sorted(result.moves, key=lambda move: move.plan_order)])
        self.assertEqual((9, 1500000), (result.rounds[0].evaluations, result.rounds[0].score_plan_mj))
        self.assertFalse(any(accepted for _, stage, member, _, accepted in evaluations if stage != 'INITIAL' and member == 0))

    def test_the_start_keeps_to_the_limit_of_moves(self):
        for limit, moves in ((1, [(2, 3)]), (2, [(1, 3), (2, 3)]), (3, [(1, 3), (2, 3), (4, 3)])):
            _, [(evaluations, _)] = self.follow(self.big_host(max_moves_per_round=limit), *self.ALL_TO_THE_BIG_HOST)
            self.assertEqual(moves, self.moves(evaluations[0][3].plan))
            self.assertEqual([0.5 + 3.5 / 8 if (vm, 3) in moves else 0.25 for vm in (1, 2, 4, 6)], evaluations[0][3].genes)

    def test_booting_and_moving_vms_take_no_part(self):
        document = searching('RuleStartHO', count=1, optimizer=self.SMALL)
        host = document['hosts'][0]
        # Only VM 7 has little enough RAM for host 1, which boots for it from 12 s to 27 s.
        document['hosts'] = [host, {**host, 'ram_mib': 100, 'boot_ms': 15000}, {**host, 'count': 2}]
        rows = ((0, 90000, 1, 4096), (0, 90000, 1, 200), (0, 5000, 2, 200), (0, 90000, 2, 200), (0, 5000, 2, 200), (0, 90000, 2, 200),
                (0, 15000, 2, 200), (12000, 90000, 4, 10))
        states = []

        def choose(search_round):
            """Round 1 moves VM 0 to host 2, which takes from 10 s to 42 s."""
            if search_round.number == 1:
                return [(search_round.vms[0], search_round.targets[1])]
            case = search_round.case

            def state():
                return ([(host.state, host.free, set(host.vms), host.move, host.rate, host.since) for host in case.hosts],
                        [(vm.state, vm.host, vm.move, vm.remaining, vm.since) for vm in case.vms],
                        list(case.planned), dict(case.active), case.evaluations, case.round, set(case.freed))
            before = state()
            plan = search_round.search(ranges=False)
            self.assertEqual(before, state())
            states.append(([host.id for host in search_round.targets], [vm.id for vm in search_round.vms]))
            return plan
        result, [(evaluations, _)] = self.follow(document, *rows, choose=choose)
        self.assertEqual([([0, 2, 3], [1, 3, 5])], states)
        # Afterwards hosts 0 to 3 would have 1, 4, 3 and 2 cores in use: 650 W. Drain moves VM 1 to host 2: 550 W.
        first = evaluations[0][3]
        self.assertEqual(([0.75, 0.25, 0.25], [(1, 2)], 5500000.0), (first.genes, self.moves(first.plan), first.objective))
        self.assertEqual((9, 6500000), (result.rounds[1].evaluations, result.rounds[1].score_stay_mj))
        self.assertLessEqual(result.rounds[1].score_plan_mj, 5500000)

    def test_no_search_without_two_hosts_and_a_vm(self):
        result, searches = self.follow(searching('RuleStartHO'), (0, 90000, 3, 10), (0, 15000, 2, 10))
        self.assertEqual(([41, 1], 1), ([row.evaluations for row in result.rounds], len(searches)))

    class Draws:
        """Numbers given by hand."""
        def __init__(self, *numbers):
            self.numbers = list(numbers)

        def uniform(self):
            return self.numbers.pop(0)

        def integer(self, limit):
            number = self.numbers.pop(0)
            assert number < limit
            return number

    def test_repeated_requests_are_redrawn(self):
        # VM 0 (3 cores) on host 0 and VM 1 (2 cores) on host 1; neither fits on the other host.
        checked = []

        def choose(search_round):
            def evaluated(genes, member, *numbers):
                """The genes scored for these ones when the only member was made from `member`."""
                draws, branches = self.Draws(*numbers), []
                search = search_replay.Search('RuleStartHO', 2, 1, 2, draws, search_round, lambda *row: None, branches.append, True)
                search.members = [search_replay.Candidate(member, member, member, [], None, 0, search.wanted(member, member))]
                candidate = search.evaluate(genes, 1, 'ESCAPE', 0)
                self.assertEqual([], draws.numbers)
                self.assertEqual(search.wanted(candidate.genes, candidate.genes), candidate.wanted)
                self.assertEqual([], candidate.plan)
                return candidate.genes, len(branches)
            stay, first, second = 0.25, 0.6, 0.9       # what a gene asks for: nothing, host 0, host 1
            for genes, member, numbers, expected in [
                    ([stay, stay], [0.1, 0.4], (1, second), ([stay, second], 1)),
                    # The same impossible request is a repeat; another request that also ends in no move is not.
                    ([second, stay], [0.8, 0.1], (0, 0.3), ([0.3, stay], 1)),
                    ([second, stay], [stay, stay], (), ([second, stay], 0)),
                    ([stay, first], [stay, stay], (), ([stay, first], 0)),
                    # So is staying on the own host by name.
                    ([first, stay], [stay, stay], (), ([first, stay], 0)), ([first, stay], [0.7, stay], (0, 0.0), ([0.0, stay], 1)),
                    # Limited to 0..1 first; exactly 0.5 asks for host 0 and 0.75 for host 1.
                    ([7.0, -3.0], [0.75, 0.0], (1, 0.5), ([1.0, 0.5], 1)), ([0.5, stay], [math.nextafter(0.75, 0), stay], (0, 1.0), ([1.0, stay], 1)),
                    # A redrawn gene may ask for the same again: three attempts, then the repeat is scored.
                    ([stay, stay], [stay, stay], (0, 0.3, 0, 0.6), ([0.6, stay], 2)),
                    ([stay, stay], [stay, stay], (0, 0.3, 1, 0.2, 0, 0.6), ([0.6, 0.2], 3)),
                    ([stay, stay], [stay, stay], (0, 0.3, 1, 0.2, 0, 0.1), ([0.1, 0.2], 3))]:
                with self.subTest(genes=genes, member=member):
                    self.assertEqual(expected, evaluated(genes[:], member, *numbers))
            checked.append(True)
            return []
        self.follow(searching('RuleStartHO', horizon_ms=15000), (0, 90000, 3, 10), (0, 90000, 2, 10), choose=choose)
        self.assertEqual([True], checked)

    def test_a_request_that_a_last_bit_decides_stays_open(self):
        def choose(search_round):
            below = math.nextafter(0.75, 0)
            for low, high in ((below, 0.75), (math.nextafter(0.5, 0), 0.5), (0.4, 0.8)):
                with self.assertRaises(search_replay.Inconclusive):
                    search_round.wanted(low, high)
            self.assertEqual([model.STAY, 0, 1], [search_round.wanted(*ends) for ends in ((0.1, 0.4), (0.5, below), (0.75, 1.0))])
            return []
        self.follow(searching('RuleStartHO', horizon_ms=15000), (0, 90000, 3, 10), (0, 90000, 2, 10), choose=choose)

    MANY = ((0, 90000, 1, 100), (0, 90000, 1, 900), (0, 5000, 2, 10), (0, 90000, 2, 3000), (0, 90000, 1, 500), (0, 5000, 1, 10),
            (0, 90000, 1, 7000), (0, 90000, 2, 10))

    def test_a_search_scores_a_request_of_a_current_member_again_only_after_three_redraws(self):
        repeats = {}
        for name in ('HO', 'RuleStartHO'):
            document = searching(name, count=3, optimizer={'population': 6, 'iterations': 8}, horizon_ms=15000)
            _, [(evaluations, branches)] = self.follow(document, *self.MANY, name=name)
            members, repeats[name], before = {}, [], 0
            for seen, stage, member, candidate, accepted in evaluations:
                request = [None if gene < 0.5 else min(2, math.floor((gene - 0.5) * 2 * 3)) for gene in candidate.genes]
                if stage != 'INITIAL' and request in members.values():
                    repeats[name].append(branches[before:seen].count('repeat'))
                before = seen
                if accepted:
                    members[member] = request
            self.assertEqual(name == 'RuleStartHO', 'repeat' in branches)
        self.assertEqual({0}, set(repeats['HO']))
        # Half of all genes ask to stay, so three redraws of one gene each are not always enough.
        self.assertEqual({3}, set(repeats['RuleStartHO']))
        self.assertLess(len(repeats['RuleStartHO']), len(repeats['HO']))

    def test_no_round_is_worse_than_drain(self):
        planned = set()
        document = searching('RuleStartHO', count=5, optimizer=self.SMALL, horizon_ms=100000, move_price_j_per_gib=300, max_moves_per_round=4)
        document['hosts'].append({**document['hosts'][0], 'count': 2, 'pes': 6, 'max_w': 180})
        random = JavaRandom(11)
        rows = [(3000 * at, 4000 + random.integer(50000), 1 + random.integer(3), 1 + random.integer(2000)) for at in range(30)]

        def choose(search_round):
            _, score, _, plan = search_round.case.drain()
            starts = search_round.rule_starts()
            if plan:
                self.assertEqual(sorted(self.moves(plan)), self.moves(search_round.place(starts[0], starts[0])))
            else:
                self.assertEqual([None], starts)
            found = search_round.search(ranges=False)
            self.assertLessEqual(float(search_round.exact_score(found)), float(score))
            planned.add(len(plan))
            return found
        self.follow(document, *rows, choose=choose)
        self.assertLessEqual({0, 1, 4}, planned)


class ArrivalRuleTest(unittest.TestCase):
    def first_hosts(self, rule, hosts, *rows, boot=None):
        document = config(boot=boot, arrival_rule=rule)
        extra = {} if boot is None else {'boot_ms': boot[0], 'boot_w': boot[1]}
        document['hosts'] = [{**HOST, **host, **extra} for host in hosts]
        return [vm.first_host for vm in run(document, *rows).vms]

    def test_each_rule(self):
        hosts = [{}, {'pes': 2}, {'max_w': 150}]
        one = (0, 1000, 1, 10)
        self.assertEqual([0, 0], self.first_hosts('FirstFit', hosts, one, one))
        self.assertEqual([1, 1, 0], self.first_hosts('BestFit', hosts, one, one, one))
        self.assertEqual([2, 2], self.first_hosts('Greedy', hosts, one, one))

    def test_equal_fractions_go_to_the_lower_id(self):
        # 1/3 and 2/6 are equal only as exact fractions.
        self.assertEqual([0], self.first_hosts('BestFit', [{'pes': 3}, {'pes': 3}], (0, 1000, 1, 10)))
        self.assertEqual([0], self.first_hosts('Greedy', [{'pes': 3, 'idle_w': 100, 'max_w': 110},
                                                         {'pes': 6, 'idle_w': 100, 'max_w': 120}], (0, 1000, 1, 10)))

    def test_greedy_counts_the_idle_power_of_an_off_host_only(self):
        one = (0, 1000, 1, 10)
        # The first host is dearer per MIPS, but it is on (or booting) once VM 0 is there.
        hosts = [{'idle_w': 100, 'max_w': 200}, {'idle_w': 101, 'max_w': 150}]
        for boot in ((0, 0), (5000, 0)):
            self.assertEqual([1, 1], self.first_hosts('Greedy', hosts, one, one, boot=boot))
            self.assertEqual([0, 0], self.first_hosts('Greedy', [hosts[0], {'idle_w': 126, 'max_w': 126}], one, one, boot=boot))

    def test_every_resource_limits_a_host(self):
        big = {'pes': 4, 'mips_per_pe': 1000, 'ram_mib': 8192, 'bw_mbps': 1000, 'storage_mib': 10000}
        for field, value in big.items():
            document = config(hosts=[dict(HOST, **{field: value - 1}), HOST])
            data = trace((0, 1000, 1, 10)).replace(b'1,1000,10,10,100', ','.join(map(str, big.values())).encode())
            resolved = model.resolve(document)
            case = model.Simulation(resolved, model.parse_trace(data, resolved), 'None').run()
            self.assertEqual(1, case.vms[0].first_host.id, field)


class FitIndexTest(unittest.TestCase):
    def test_it_finds_what_a_plain_scan_finds(self):
        random = JavaRandom(3)
        entries = [tuple(random.integer(5) for _ in range(6)) for _ in range(37)]
        index = model.FitIndex(entries)
        for _ in range(2000):
            position = random.integer(37)
            entries[position] = model.ABSENT if random.integer(3) == 0 else tuple(random.integer(5) for _ in range(6))
            index.set(position, entries[position])
            limit, start = tuple(1 + random.integer(5) for _ in range(6)), random.integer(70)
            expected = next((at for at in range(start, 37) if model.fits(entries[at], limit)), None)
            self.assertEqual(expected, index.first(limit, start))


class ConfigurationTest(unittest.TestCase):
    GENERATE = {'vms': 20, 'gap_ms': {'min': 0, 'max': 900}, 'run_ms': [5000, 1000, 1000], 'pes': [2, 1], 'mips_per_pe': [1000],
                'ram_mib': {'min': 1, 'max': 1024}, 'bw_mbps': [10], 'storage_mib': [100]}

    def generated(self, **changes):
        document = config()
        del document['trace']
        return {**document, 'generate': {**self.GENERATE, **changes}}

    def refused(self, field, document):
        with self.assertRaises(ConfigError) as caught:
            model.resolve(document)
        self.assertIn(field, str(caught.exception))

    def test_defaults_order_and_null(self):
        resolved = model.resolve(config(moves={'migration_slowdown_percent': None}, replanners=['Drain', 'None'], generate=None))
        self.assertEqual((['None', 'Drain'], 10), (resolved['replanners'], resolved['migration_slowdown_percent']))
        self.assertNotIn('generate', resolved)
        self.assertNotIn('migration_slowdown_percent', model.resolve(config(replan_every_ms=None)))
        self.assertEqual([5000, 1000, 1000], model.resolve(self.generated())['generate']['run_ms'])

    def test_every_required_key_is_required(self):
        document = config(moves={})
        for key in document:
            missing = {name: value for name, value in document.items() if name != key}
            self.refused(key, missing)
            self.refused(key, {**document, key: None})
        for key in HOST:
            self.refused('hosts[0].' + key, config(hosts=[dict(HOST, **{key: None})]))
        for key in self.GENERATE:
            self.refused('generate.' + key, self.generated(**{key: None}))

    def test_bad_values_name_their_field(self):
        for field, value in [('config_version', 2), ('config_version', True), ('name', 'Big'), ('name', 'a' * 65), ('master_seed', 1 << 63),
                             ('replications', 2), ('replications', 0), ('horizon_ms', 0), ('horizon_ms', 2678400001),
                             ('unused_hosts', 'on'), ('arrival_rule', 'HO'), ('max_wait_ms', -1), ('max_wait_ms', 1.5),
                             ('replanners', []), ('replanners', ['Drain']), ('replanners', ['None', 'None']),
                             ('replanners', ['None', 'HO']), ('replanners', 'None'), ('replan_every_ms', 999),
                             ('max_moves_per_round', 1001), ('move_price_j_per_gib', 1000000001),
                             ('migration_slowdown_percent', 91), ('hosts', []), ('hosts', [HOST] * 17), ('hosts', {}),
                             ('hosts', [dict(HOST, count=600)] * 2), ('trace', {}), ('trace', 'vms.csv'), ('trace.other', {'other': 1}),
                             ('trace', {'file': ''}), ('trace', {'file': '\ud800'}), ('surprise', 1)]:
            with self.subTest(field=field, value=value):
                self.refused(field, {**config(moves={}), field.split('.')[0]: value})

    def test_keys_that_need_another_choice(self):
        for key in model.REPLAN_BOUNDS:
            self.refused(key, config(**{key: 1000}))
        self.refused('hosts[0].boot_ms', config(hosts=[dict(HOST, boot_ms=0)]))
        self.refused('hosts[0].boot_w', config(unused_hosts='off', hosts=[dict(HOST, boot_ms=0)]))
        self.refused('generate', config(generate=self.GENERATE))
        self.refused('trace', {key: value for key, value in config().items() if key != 'trace'})

    def test_optimizer(self):
        def document(optimizer={'population': 4, 'iterations': 2}, names=('None', 'GA'), **changes):
            return config(moves={'optimizer': optimizer, **changes}, replanners=list(names))
        self.assertEqual({'population': 4, 'iterations': 2}, model.resolve(document())['optimizer'])
        self.assertEqual(['None', 'Drain', 'HO', 'GA', 'RandomSearch', 'RuleStartHO'],
                         model.resolve(document(names=('RuleStartHO', 'RandomSearch', 'GA', 'None', 'HO', 'Drain')))['replanners'])
        self.assertEqual({'population': 4, 'iterations': 2}, model.resolve(document(names=('None', 'RuleStartHO')))['optimizer'])
        for optimizer in (None, {'population': 5, 'iterations': 2}):
            self.refused('optimizer', document(optimizer, ('None', 'RuleStartHO')))
        for names in (('None', 'RuleStartHO', 'RuleStartHO'), ('RuleStartHO',), ('None', 'RuleStartGA'), ('None', 'RandomRepair')):
            self.refused('replanners', document(names=names))
        self.assertNotIn('optimizer', model.resolve(document(None, ('None', 'Drain'))))
        for field, optimizer in [('', None), ('', []), ('.population', {'iterations': 2}), ('.iterations', {'population': 4}),
                                 ('.iterations', {'population': 4, 'iterations': None}), ('.population', {'population': 3, 'iterations': 2}),
                                 ('.population', {'population': 0, 'iterations': 2}), ('.iterations', {'population': 4, 'iterations': 0}),
                                 ('.population', {'population': True, 'iterations': 2}), ('.seed', {'population': 4, 'iterations': 2, 'seed': None})]:
            with self.subTest(optimizer=optimizer):
                self.refused('optimizer' + field, document(optimizer))
        for names in (('None',), ('None', 'Drain')):
            unused = config(moves={}, optimizer={'population': 4, 'iterations': 2}, replanners=list(names))
            self.refused('optimizer', unused if len(names) > 1 else config(optimizer={'population': 4, 'iterations': 2}))

    def test_the_evaluation_limit_counts_replications_searches_and_rounds(self):
        # 3 replications * 2 searches * 9 rounds * (2 + 6 * T) evaluations.
        def document(iterations, **changes):
            settings = {'replan_every_ms': 10000, 'optimizer': {'population': 2, 'iterations': iterations}, **changes}
            generated = {**self.generated(), 'replications': 3}
            return {**generated, **{key: value for key, value in config(moves=settings, replanners=['None', 'Drain', 'HO', 'GA']).items()
                                    if key not in ('trace', 'replications')}}
        most = (2147483647 // 54 - 2) // 6
        model.resolve(document(most))
        self.refused('optimizer', document(most + 1))
        # A third search counts as well; Drain does not.
        three = ['None', 'HO', 'GA', 'RuleStartHO']
        fewer = (2147483647 // 81 - 2) // 6
        model.resolve({**document(fewer), 'replanners': three})
        self.refused('optimizer', {**document(fewer + 1), 'replanners': three})
        # The rounds before the horizon count: 90 s give 8 of them, 90.001 s give 9.
        self.assertEqual(8, model.round_limit(model.resolve({**document(1), 'horizon_ms': 90000})))
        self.refused('optimizer', {**document(most + 1), 'horizon_ms': 90001})
        model.resolve({**document(most + 1), 'horizon_ms': 90000})

    def test_bounds_across_fields(self):
        self.refused('replan_every_ms', config(moves={'replan_every_ms': 1000}, horizon_ms=10001001))
        model.resolve(config(moves={'replan_every_ms': 1000}, horizon_ms=10001000))
        self.refused('hosts[0].max_w', config(hosts=[dict(HOST, max_w=99)]))
        self.refused('hosts[0].pes', config(hosts=[dict(HOST, mips_per_pe=250001)]))
        self.refused('hosts[0].surprise', config(hosts=[dict(HOST, surprise=1)]))

    def test_generated_ranges(self):
        for field, value in [('vms', 100001), ('run_ms', []), ('run_ms', [0]), ('run_ms', [1] * 4097), ('gap_ms', 5),
                             ('pes', {'min': 2, 'max': 1}), ('pes', {'min': 1}), ('run_ms', {'min': 1, 'max': 2147483648}),
                             ('ram_mib', [2147483648]), ('ram_mib', [1, None]), ('ram_mib', {'min': 1, 'max': 2, 'step': 1})]:
            with self.subTest(field=field, value=str(value)[:40]):
                self.refused('generate.' + field, self.generated(**{field: value}))
        model.resolve(self.generated(run_ms={'min': 1, 'max': 2147483647}))

    def test_strict_json(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'config.json'
            text = json.dumps(config())
            for changed in (text + ' x', text.replace('"name"', '"master_seed": 1, "name"'), text.replace('100000', '1e999999999'),
                            text.replace('100000', '100000.5'), '[' * 100000, '[]', ''):
                path.write_text(changed)
                with self.assertRaises(ConfigError):
                    model.read_config(path)
            path.write_text(text.replace('100000', '1.0e5'))
            self.assertEqual(model.resolve(config()), model.read_config(path))


class TraceTest(unittest.TestCase):
    def test_bad_rows_name_the_row_and_field(self):
        good = trace((0, 1000, 1, 10), (5, 1000, 1, 10)).decode()
        for old, new, row, field in [
                ('1,5,', '2,5,', 3, 'vm_id'), ('1,5,', '1,05,', 3, 'arrival_ms'), ('1,5,', '1,-5,', 3, 'arrival_ms'),
                ('1,5,', '1,,', 3, 'arrival_ms'), ('1,5,', '1,100000,', 3, 'arrival_ms'), ('0,0,', '0,6,', 3, 'arrival_ms'),
                ('5,1000,', '5,0,', 3, 'run_ms'), ('5,1000,', '5,2678400001,', 3, 'run_ms'), ('5,1000,', '5,' + '9' * 5000 + ',', 3, 'run_ms'),
                ('5,1000,1,', '5,1000,5,', 3, 'pes'), ('5,1000,1,1000', '5,1000,1,1001', 3, 'mips_per_pe'),
                ('5,1000,1,1000,10', '5,1000,1,1000,8193', 3, 'ram_mib'), ('5,1000,1,1000,10,10', '5,1000,1,1000,10,2147483648', 3, 'bw_mbps'),
                ('10,100\n1,', '10,10001\n1,', 2, 'storage_mib'), ('10,100\n1,', '10\n1,', 2, 'storage_mib'),
                ('10,100\n1,', '10,100\r\n1,', 2, 'storage_mib'), ('vm_id', 'id', 1, 'vm_id'), ('10,100\n1,', '10,"100"\n1,', 2, 'storage_mib')]:
            with self.subTest(new=new[:30]):
                self.assertIn(old, good)
                with self.assertRaisesRegex(ConfigError, f'^trace row {row}: .*{field}'):
                    model.parse_trace(good.replace(old, new, 1).encode(), model.resolve(config()))

    def test_file_shape(self):
        good, resolved = trace((0, 1000, 1, 10)), model.resolve(config())
        self.assertEqual([(0, 1000, 1, 1000, 10, 10, 100)], model.parse_trace(good, resolved))
        for bad in (b'', good[:-1], good + b'\n', b'\xef\xbb\xbf' + good, trace(), good.replace(b'1000', b'\xff', 1),
                    good.split(b'\n')[0]):
            with self.assertRaisesRegex(ConfigError, 'trace'):
                model.parse_trace(bad, resolved)
        with self.assertRaisesRegex(ConfigError, '^overcommit is only possible in a scenario: in a dynamic experiment every VM uses all of its CPU$'):
            model.resolve({'config_version': 1, 'overcommit': {'cpu': 2}})
        with self.assertRaisesRegex(ConfigError, '^placement.cpu_overload is only possible in a scenario: in a dynamic experiment Lattora chooses every host and never overloads one$'):
            model.resolve({'config_version': 1, 'placement': {'cpu_overload': 2}})
        with self.assertRaisesRegex(ConfigError, 'row 2: run_ms'):
            model.parse_trace(good.replace(b'1000', b'\xff', 1), resolved)

    def test_a_vm_must_fit_one_host_in_every_field_together(self):
        resolved = model.resolve(config(hosts=[dict(HOST, pes=1), dict(HOST, ram_mib=100)]))
        with self.assertRaisesRegex(ConfigError, 'row 2: ram_mib does not fit'):
            model.parse_trace(trace((0, 1000, 2, 101)), resolved)

    def test_generation_follows_the_stated_draws(self):
        document = ConfigurationTest().generated()
        document['replications'] = 2
        resolved = model.resolve(document)
        for replication in (0, 1):
            timing, sizes = (JavaRandom(seed(7, 'dynamic', 'case', replication, part)) for part in ('timing', 'sizes'))
            arrival, lines = 0, [','.join(model.TRACE_FIELDS)]
            for vm in range(20):
                arrival += timing.integer(901)
                run_ms = [5000, 1000, 1000][timing.integer(3)]
                pes, mips = [2, 1][sizes.integer(2)], [1000][sizes.integer(1)]
                ram = 1 + sizes.integer(1024)
                lines.append(f'{vm},{arrival},{run_ms},{pes},{mips},{ram},{[10][sizes.integer(1)]},{[100][sizes.integer(1)]}')
            data = model.generate_trace(resolved, replication)
            self.assertEqual('\n'.join(lines) + '\n', data.decode())
            self.assertEqual(20, len(model.parse_trace(data, resolved)))
        self.assertNotEqual(model.generate_trace(resolved, 0), data)

    def test_a_generated_trace_must_pass_the_same_checks(self):
        document = ConfigurationTest().generated(gap_ms=[60000])
        resolved = model.resolve(document)
        with self.assertRaisesRegex(ConfigError, 'row 3: arrival_ms must be below horizon_ms'):
            model.parse_trace(model.generate_trace(resolved, 0), resolved)


class ResultFilesTest(unittest.TestCase):
    def test_every_raw_file_in_order(self):
        document = config(2, (0, 0), {}, horizon_ms=220000)
        data = trace(*HandCaseTest.MOVE_THAT_PAYS)
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'config.json').write_text(json.dumps(document))
            model.write_results(model.read_config(folder / 'config.json'), folder / 'out', data)
            text = {path: (folder / 'out' / path).read_text().splitlines() for path in model.HEADERS}
            self.assertEqual(data, (folder / 'out/traces/replication-0.csv').read_bytes())
        for path, header in model.HEADERS.items():
            self.assertEqual(header, text[path][0])
        self.assertEqual(['0,None', '0,Drain'], [','.join(line.split(',')[:2]) for line in text['raw/cases.csv'][1:]])
        self.assertEqual(hashlib.sha256(data).hexdigest(), text['raw/cases.csv'][1].split(',')[2])
        self.assertEqual(['0,Drain,1,1,1,0,1,60000,60000,76000,DONE'], text['raw/moves.csv'][1:])
        self.assertEqual('0,Drain,1,FINISHED,0,1,0,0,201600,1,0,OK', text['raw/vms.csv'][5])
        self.assertEqual((3, 4, 6), (len(text['raw/rounds.csv']) - 1, len(text['raw/hosts.csv']) - 1, len(text['raw/vms.csv']) - 1))


class CommandTest(unittest.TestCase):
    def test_the_command_writes_a_run_with_searches(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'config.json').write_text(json.dumps(searching(*model.SEARCHES)))
            (folder / 'vms.csv').write_bytes(trace(*MoveTest.TWO_MOVES))
            with patch('sys.argv', ['dynamic_model.py', str(folder / 'config.json'), str(folder / 'out')]):
                self.assertEqual(0, model.main())
            cases = (folder / 'out/raw/cases.csv').read_text().splitlines()
        self.assertEqual(['None', *model.SEARCHES], [line.split(',')[1] for line in cases[1:]])


if __name__ == '__main__':
    unittest.main()
