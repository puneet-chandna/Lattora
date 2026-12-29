#!/usr/bin/env python3
"""Held-out tests for issue 38: write the scenario documents, then analyse the validated runs.

  study.py configs ROUND DIR          write one document per family and budget (round 1 or 2)
  study.py check ROUND                feasibility only, no placement is computed
  study.py reduce RUN_DIR OUT.json    validate one run and keep only what the analysis needs
  study.py analyse ROUND JSON...      paired differences, gaps and time

The study-only algorithms need study.patch on top of the released engine.
"""
import json, random, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import placement_comparison, scenario_runner

REPLICATIONS = 60
BUDGETS = ((10, 4), (20, 20))
RULES = ['FirstFit', 'BestFit', 'Greedy', 'GreedyDecreasing']
ALGORITHMS = {1: ['HO', 'GA', 'Greedy', 'GreedyDecreasing', 'RandomSearch', 'DistinctHO'],
              2: ['HO', 'GA', *RULES, 'RandomSearch', 'RuleStartHO', 'DistinctHO', 'StartHO', 'StartGA']}
WORK = {'length_seconds': {'min': 30, 'max': 120}, 'utilization': 1.0, 'release_seconds': 0.0}
POWER = {'kind': 'power'}


def host(count, pes, mips, ram, idle, full):
    return dict(count=count, pes=pes, mips_per_pe=mips, ram_mib=ram, bw_mbps=20000, storage_mib=2000000, idle_w=idle, max_w=full)


def weighted(power):
    return {'kind': 'weighted', 'weights': {'power': power, 'utilization': round(1 - power, 1)}}


# name: round 1 seed, objective, hosts, VM count, PEs, MIPS per PE, RAM
FAMILIES = {
    'held-small': (738101, POWER, [host(2, 16, 3000, 32768, 175, 250), host(2, 8, 3000, 16384, 70, 160)],
                   8, [1, 2, 4], [1000, 2000, 3000], [2048, 4096, 8192]),
    'held-small-weighted': (738102, weighted(0.5), [host(1, 32, 2400, 49152, 200, 420), host(2, 12, 3000, 24576, 95, 190),
                                                    host(2, 6, 2400, 16384, 40, 100)],
                            9, [1, 2, 3], [1200, 1800, 2400], [2048, 4096, 6144]),
    'held-hetero': (738103, POWER, [host(9, 8, 2000, 16384, 85, 135), host(6, 24, 2400, 49152, 190, 330),
                                    host(10, 16, 3000, 32768, 160, 260), host(5, 32, 1600, 65536, 230, 370)],
                    80, [1, 2], [800, 1200, 1600], [1024, 2048, 4096]),
    'held-hetero-weighted': (738104, weighted(0.4), [host(8, 16, 3000, 32768, 165, 255), host(6, 32, 1600, 65536, 225, 375),
                                                     host(10, 8, 2000, 16384, 80, 140)],
                             64, [1, 2], [800, 1200, 1600], [1024, 2048, 4096]),
    'held-ram': (738105, POWER, [host(5, 16, 3000, 24576, 150, 240), host(9, 12, 2400, 24576, 110, 200)],
                 56, [1, 2], [1000, 2000], [4096, 6144]),
    # New in round 2: identical hosts, short of CPU rather than RAM.
    'held-identical': (None, weighted(0.6), [host(12, 16, 2400, 65536, 170, 280)], 48, [2, 3, 4], [1200, 2000], [2048, 4096])}
ROUND_2_SEED = 742201  # plus the position of the family above


def families(study):
    return [name for name in FAMILIES if study == 2 or FAMILIES[name][0]]


def document(study, name, population, iterations):
    seed, objective, hosts, count, pes, mips, ram = FAMILIES[name]
    seed = seed if study == 1 else ROUND_2_SEED + list(FAMILIES).index(name)
    return dict(config_version=1, name=name, master_seed=seed, replications=REPLICATIONS, algorithms=ALGORITHMS[study], objective=objective,
                optimizer=dict(population=population, iterations=iterations), hosts=hosts,
                vms=dict(count=count, pes=pes, mips_per_pe=mips, ram_mib=ram, bw_mbps=[1000], storage_mib=[10000]), workload=WORK)


def interval(groups, level=95, samples=10000):
    """Percentile bootstrap of the mean, resampling workloads inside each family; fixed seed 38."""
    rng, size = random.Random(38), sum(map(len, groups))
    means = sorted(sum(sum(rng.choices(group, k=len(group))) for group in groups) / size for _ in range(samples))
    tail = (100 - level) / 200
    return means[int(tail * samples)], means[int((1 - tail) * samples) - 1]


def reduce(run, output):
    # Only the small families can be proven; a short attempt is enough to label the others UNKNOWN.
    result = placement_comparison.analyze(Path(run), 200000 if 'held-small' in run else 500)
    scores, wins = {}, {}
    for case in result['cases']:
        scores.setdefault(case['algorithm'], {})[case['replication']] = case['objective_score']
    for pair in result['pairs']:
        for a, b in ((pair['algorithm_a'], pair['algorithm_b']), (pair['algorithm_b'], pair['algorithm_a'])):
            seen = placement_comparison._versus(result['pairs'], a, b)
            wins[f'{a}/{b}'] = [seen['a_better'], seen['equal'], seen['b_better']]
    kept = dict(name=result['resolved']['name'], optimizer=result['resolved']['optimizer'], scores=scores, wins=wins,
                algorithms=result['algorithms'], proven=sum(row['status'] == 'PROVEN' for row in result['references']))
    Path(output).write_text(json.dumps(kept))


def comparisons(study):
    """Exact counts exist per pair of algorithms; BestOfFour is the least score of the four rules."""
    if study == 1:
        return [(a, b) for b in ('HO', 'GA', 'RandomSearch', 'GreedyDecreasing', 'Greedy') for a in ('DistinctHO', 'HO') if a != b]
    return [('RuleStartHO', 'HO'), ('RuleStartHO', 'StartGA'), ('RuleStartHO', 'BestOfFour'), ('RuleStartHO', 'GA'),
            ('RuleStartHO', 'StartHO'), ('RuleStartHO', 'DistinctHO'), ('StartHO', 'HO'), ('DistinctHO', 'HO'),
            ('StartGA', 'HO'), ('StartGA', 'GA'), ('HO', 'GA'), ('HO', 'GreedyDecreasing'), ('HO', 'BestOfFour')]


def analyse(study, paths):
    pooled = {}
    order = {(name, n, t): i for i, (n, t, name) in enumerate((n, t, name) for n, t in BUDGETS for name in families(study))}
    kept = [json.loads(Path(path).read_text()) for path in paths]
    for one in sorted(kept, key=lambda k: order[k['name'], k['optimizer']['population'], k['optimizer']['iterations']]):
        budget, scores = 'N{population}/T{iterations}'.format(**one['optimizer']), one['scores']
        print(f'\n## {one["name"]} {budget}, {one["proven"]}/{REPLICATIONS} optimums proven')
        for row in one['algorithms']:
            mean = [value for value in scores[row['algorithm']].values() if value is not None]
            gap = '' if row['mean_gap'] is None else f' gap {100 * row["mean_gap"]:.2f}% worst {100 * row["max_gap"]:.2f}% optimal {row["optimal"]}/{row["proven_placed"]}'
            print(f'{row["algorithm"]:17} placed {row["placed"]} score {sum(mean) / len(mean) if mean else float("nan"):.5f} ms {row["mean_allocation_wall_ns"] / 1e6:.2f}{gap}')
        if study == 2:
            scores['BestOfFour'] = {r: min((scores[rule][r] for rule in RULES if scores[rule][r] is not None), default=None) for r in scores['HO']}
        for a, b in comparisons(study):
            both = [(scores[a][r], scores[b][r]) for r in scores['HO'] if scores[a][r] is not None and scores[b][r] is not None]
            difference = [100 * (x / y - 1) for x, y in both]
            # A placement score differs by far more than rounding, so 1e-12 separates ties for the derived BestOfFour.
            wins = one['wins'].get(f'{a}/{b}') or [sum(x < y - 1e-12 for x, y in both), sum(abs(x - y) <= 1e-12 for x, y in both),
                                                   sum(x > y + 1e-12 for x, y in both)]
            pooled.setdefault((budget, a, b), []).append((one['name'], wins, difference))
            show(f'{a} vs {b}', [wins], [difference])
    for (budget, a, b), parts in pooled.items():
        show(f'POOLED {budget} {a} vs {b}', [w for _, w, _ in parts], [d for _, _, d in parts])
        if study == 2 and (a, b) == ('DistinctHO', 'HO'):
            small = [part for part in parts if part[0].startswith('held-small')]
            show(f'SMALL ONLY {budget} {a} vs {b}', [w for _, w, _ in small], [d for _, _, d in small])


def show(label, wins, groups):
    values = [value for group in groups for value in group]
    low, high = interval(groups)
    wide = interval(groups, 99.5)
    print(f'{label:45} W/T/L {"/".join(str(sum(column)) for column in zip(*wins))} of {len(values)}'
          f' mean {sum(values) / len(values):+.3f}% [{low:+.3f}, {high:+.3f}] 99.5% [{wide[0]:+.3f}, {wide[1]:+.3f}]')


def check(study):
    for name in families(study):
        # Feasibility depends only on the workloads, so the study-only algorithm names are left out here.
        resolved = scenario_runner.resolve_config(dict(document(study, name, 10, 4), algorithms=['HO']))
        kinds = [entry['kind'] for entry in scenario_runner.feasibilities(resolved)]
        specs = [scenario_runner.generated_spec(resolved, r)['inputs'] for r in range(REPLICATIONS)]
        use = lambda key: [sum(v[key] for v in s['vms']) / sum(h[key] for h in s['hosts']) for s in specs]
        print(name, resolved['master_seed'], {kind: kinds.count(kind) for kind in set(kinds)},
              ' '.join(f'{key} {min(use(key)):.0%}-{max(use(key)):.0%}' for key in ('ramMiB', 'pes')))


if __name__ == '__main__':
    command, *arguments = sys.argv[1:]
    if command == 'reduce':
        reduce(*arguments)
    elif command == 'check':
        check(int(arguments[0]))
    elif command == 'analyse':
        analyse(int(arguments[0]), arguments[1:])
    else:
        for name in families(int(arguments[0])):
            for population, iterations in BUDGETS:
                path = Path(arguments[1]) / f'{name}-{population}x{iterations}.json'
                path.write_text(json.dumps(document(int(arguments[0]), name, population, iterations), indent=2) + '\n')
