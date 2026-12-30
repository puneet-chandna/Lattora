"""Every algorithm that places all VMs at once, in canonical order.

Written by hand and never made from the engine's table (Algorithms.java): the checker compares its own texts with those a run
records. A new algorithm needs an entry in both tables and an independent check: a rule in placement_reference, a search in
search_replay.SEARCHES. Given has its own check: the reader in placement_file.
"""
from collections import namedtuple

# searches: it spends the declared budget instead of building one plan. The other texts are recorded in every run that uses it.
Algorithm = namedtuple('Algorithm', 'name searches method start repair')
_UNIFORM = 'uniform random genes in VM id order'
_CHEAPEST = 'least added objective cost, lowest host id on ties'
ALL = (
    Algorithm('HO', True, 'population search (Hippopotamus Optimization)', _UNIFORM, _CHEAPEST),
    Algorithm('GA', True, 'population search (genetic algorithm)', _UNIFORM, _CHEAPEST),
    Algorithm('FirstFit', False, 'constructive rule: first feasible host', 'VM id order', 'none'),
    Algorithm('BestFit', False, 'constructive rule: least mean residual capacity', 'VM id order', 'none'),
    Algorithm('Greedy', False, 'constructive rule: least added objective cost', 'VM id order', 'none'),
    Algorithm('GreedyDecreasing', False, 'constructive rule: least added objective cost',
              'total MIPS then RAM, largest first, VM id on ties', 'none'),
    Algorithm('RandomSearch', True, 'independent random candidates, best kept', _UNIFORM, _CHEAPEST),
    Algorithm('RandomRepair', True, 'independent random candidates, best kept', _UNIFORM, 'uniform random feasible host'),
    Algorithm('RuleStartHO', True, 'population search (Hippopotamus Optimization), no repeated placement requests',
              'FirstFit, BestFit, Greedy and GreedyDecreasing placements, then uniform random genes', _CHEAPEST),
    Algorithm('Given', False, 'made outside Lattora and read from a file; its effort and time are unknown', 'none', 'none'))
# The placement of the user. It is no rule: nobody can build it again from the VMs and hosts.
GIVEN = 'Given'
NAMES = tuple(entry.name for entry in ALL)
SEARCHES = tuple(entry.name for entry in ALL if entry.searches)
RULES = tuple(entry.name for entry in ALL if not entry.searches and entry.name != GIVEN)
