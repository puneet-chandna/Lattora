#!/usr/bin/env python3
"""Compare the algorithms of one completed scenario run with each other and with proven optimums.

The run is independently validated first and never modified. Gaps are reported only against an
optimum proven here; an unproven one stays UNKNOWN. Results are descriptive for the configured
workloads and are not a statistical superiority claim.
"""
import argparse
import csv
from itertools import combinations
import json
from pathlib import Path
import sys
import tempfile

import lattora_context
from algorithm_table import GIVEN
from lattora_context import CodedError, error_code
import cpu_sharing
import placement_file
import placement_reference
from research_runner import sanitize
import run_validation
import scenario_runner
import scenario_validator
from stress_validator import digest, load, require

COMPARISON_VERSION = 1
REFERENCES = ('replication', 'status', 'proof', 'optimum_objective_score', 'lower_bound', 'states', 'state_limit', 'placement')
CASES = ('replication', 'algorithm', 'status', 'objective_score', 'reference_status', 'optimum_objective_score', 'gap',
         'optimal', 'evaluations', 'evaluations_to_best', 'feasible_candidates', 'allocation_wall_ns')
ALGORITHMS = ('algorithm', 'cases', 'placed', 'no_placement', 'proven_placed', 'optimal', 'mean_gap', 'max_gap',
              'evaluations_per_case', 'mean_evaluations_to_best', 'candidate_feasibility_rate', 'mean_allocation_wall_ns')
PAIRS = ('algorithm_a', 'algorithm_b', 'workloads', 'a_better', 'equal', 'b_better', 'only_a_placed', 'only_b_placed',
         'neither_placed')


def _rows(path):
    with path.open(encoding='utf-8', newline='') as stream:
        yield from csv.DictReader(stream)


def _mean(values):
    values = list(values)
    return sum(values) / len(values) if values else None


@error_code('VALIDATION_FAILED')
def analyze(run, state_limit=placement_reference.DEFAULT_STATE_LIMIT):
    """References, cases, algorithm totals and paired outcomes of one validated run."""
    run = Path(run)
    validation = scenario_validator.validate(run)
    resolved = load(run/'config/resolved.json')
    placements, feasible, best_at = {}, {}, {}
    for row in _rows(run/'raw/placements.csv'):
        placements.setdefault((int(row['replication']), row['algorithm']), []).append(int(row['host_id']))
    for row in _rows(run/'raw/evaluations.csv'):
        key = int(row['replication']), row['algorithm']
        feasible[key] = feasible.get(key, 0) + (row['feasible'] == 'true')
        # The first evaluation that reached the final best score; later ties do not move it.
        if row['best_objective_score'] and best_at.get(key, (None,))[0] != row['best_objective_score']:
            best_at[key] = row['best_objective_score'], int(row['evaluation'])
    references, models, optimums, spec = [], {}, {}, None
    for replication in range(resolved['replications']):
        spec = scenario_runner.generated_spec(resolved, replication)
        inputs = spec['inputs']
        result, model = placement_reference.optimum(inputs, resolved['objective'], state_limit,
                                                    scenario_runner.unused_idle(resolved))
        models[replication], optimums[replication] = model, result
        references.append({'replication': replication, 'status': result['status'], 'proof': result['proof'],
                           'optimum_objective_score': result['objective_score'], 'lower_bound': result['lower_bound'],
                           'states': result['states'], 'state_limit': state_limit,
                           'placement': None if result['placement'] is None else ' '.join(map(str, result['placement']))})
    cases, scores = [], {}
    for row in _rows(run/'raw/cases.csv'):
        key = replication, algorithm = int(row['replication']), row['algorithm']
        reference = optimums[replication]
        placed, search = row['status'] == 'RUN_OK', algorithm in scenario_runner.SEARCH_ALGORITHMS
        proven = reference['status'] == 'PROVEN'
        gap = None
        if placed:
            scores[key] = models[replication].scaled(placements[key])
            require(reference['status'] != 'INFEASIBLE', 'A placed case contradicts the infeasibility proof')
            if proven:
                require(scores[key] >= reference['scaled'], 'A placed case beats the proven optimum; the reference is wrong')
                if scores[key] == reference['scaled']:
                    gap = 0.0
                elif reference['scaled']:  # A relative gap above a zero optimum (hosts declared at 0 W) is undefined.
                    gap = scores[key] / reference['scaled'] - 1
        cases.append({'replication': replication, 'algorithm': algorithm, 'status': row['status'],
                      'objective_score': models[replication].score(scores[key]) if placed else None,
                      'reference_status': reference['status'], 'optimum_objective_score': reference['objective_score'],
                      'gap': gap, 'optimal': str(scores[key] == reference['scaled']).lower() if placed and proven else None,
                      'evaluations': int(row['evaluations']), 'evaluations_to_best': best_at[key][1] if key in best_at else None,
                      'feasible_candidates': feasible.get(key, 0) if search else None,
                      'allocation_wall_ns': int(row['allocation_wall_ns'])})
    # Every replication has the same VMs if there is a Given.
    own = _your_placement(run, resolved, spec, optimums[0], scores) if GIVEN in resolved['algorithms'] else None
    crowded = GIVEN if own and 'overloaded_hosts' in own else None       # Nothing is compared with it: an overloaded host would look cheaper than it is.
    totals = []
    for algorithm in resolved['algorithms']:
        group = [case for case in cases if case['algorithm'] == algorithm]
        gaps = [case['gap'] for case in group if case['gap'] is not None]
        candidates = [case for case in group if case['feasible_candidates'] is not None]
        placed = sum(case['status'] == 'RUN_OK' for case in group)
        totals.append({'algorithm': algorithm, 'cases': len(group), 'placed': placed, 'no_placement': 0 if algorithm == crowded else len(group) - placed,
                       'proven_placed': sum(case['optimal'] is not None for case in group), 'optimal': sum(case['optimal'] == 'true' for case in group),
                       'mean_gap': _mean(gaps), 'max_gap': max(gaps, default=None),
                       'evaluations_per_case': group[0]['evaluations'],
                       'mean_evaluations_to_best': _mean(case['evaluations_to_best'] for case in group
                                                         if case['evaluations_to_best'] is not None),
                       'candidate_feasibility_rate': sum(case['feasible_candidates'] for case in candidates)
                       / sum(case['evaluations'] for case in candidates) if candidates else None,
                       'mean_allocation_wall_ns': _mean(case['allocation_wall_ns'] for case in group)})
    pairs = []
    for a, b in combinations([name for name in resolved['algorithms'] if name != crowded], 2):
        outcome = dict.fromkeys(PAIRS[3:], 0)
        for replication in range(resolved['replications']):
            left, right = scores.get((replication, a)), scores.get((replication, b))
            if left is None or right is None:
                name = 'neither_placed' if left is right else 'only_b_placed' if left is None else 'only_a_placed'
            else:
                name = 'equal' if left == right else 'a_better' if left < right else 'b_better'
            outcome[name] += 1
        pairs.append({'algorithm_a': a, 'algorithm_b': b, 'workloads': resolved['replications'], **outcome})
    return {'resolved': resolved, 'validation': validation, 'references': references, 'cases': cases, 'algorithms': totals, 'pairs': pairs,
            'your_placement': own}


def _your_placement(run, resolved, spec, optimum, scores):
    """What `lattora run` says about the user's placement, but against the proven optimum if there is one."""
    kind = resolved['objective']['kind']
    found = placement_file.compared(run, _rows(run/'raw/cases.csv'), kind, resolved['unused_hosts'], scenario_runner.cpu_of(resolved))
    crowded = 'overloaded_hosts' in found
    if optimum['status'] != 'PROVEN' and not (crowded and optimum['status'] == 'INFEASIBLE'):
        return found
    better = None
    if optimum['status'] == 'PROVEN' and (crowded or scores[0, GIVEN] != optimum['scaled']):
        metrics = scenario_validator.placement_metrics(spec, list(optimum['placement']), resolved['objective'], scenario_runner.unused_idle(resolved))
        better = {'algorithm': None, 'equally_good': [], 'hosts_in_use': len(set(optimum['placement'])), 'power_w': metrics['power'],
                  'objective_value': metrics['objective']}
    return {**found, 'better': better, 'proven': True, 'text': placement_file.verdict(found, better, kind, resolved['unused_hosts'], scenario_runner.cpu_of(resolved), proven=True, crowd=placement_file.recorded_overload(run) if crowded else None)}


def _versus(pairs, a, b):
    """The pair's outcome seen from a, whichever way it was stored."""
    for pair in pairs:
        if (pair['algorithm_a'], pair['algorithm_b']) == (a, b):
            return pair
        if (pair['algorithm_a'], pair['algorithm_b']) == (b, a):
            return {**pair, 'a_better': pair['b_better'], 'b_better': pair['a_better'],
                    'only_a_placed': pair['only_b_placed'], 'only_b_placed': pair['only_a_placed']}
    return None


def _sentence(pairs, a, b):
    pair = _versus(pairs, a, b)
    text = f'{a} against {b}: better in {pair["a_better"]}, equal in {pair["equal"]}, worse in {pair["b_better"]} of {pair["workloads"]} workloads'
    extra = [f'only {name} placed every VM in {pair[key]}' for name, key in ((a, 'only_a_placed'), (b, 'only_b_placed')) if pair[key]]
    if pair['neither_placed']:
        extra.append(f'neither did in {pair["neither_placed"]}')
    return text + ('; ' + ', '.join(extra) if extra else '') + '.'


def findings(result):
    """Plain statements, each a restatement of the tables. A simple rule may come out ahead."""
    names = result['resolved']['algorithms']
    rules = [name for name in names if name in placement_reference.CONSTRUCTIVE]
    searches = [name for name in names if name in ('HO', 'GA', 'RuleStartHO')]
    lines = [result['your_placement']['text']] if result['your_placement'] else []
    for search in searches:
        unbeaten = []
        for rule in rules:
            pair = _versus(result['pairs'], search, rule)
            if not pair['a_better'] and not pair['only_a_placed']:
                unbeaten.append(rule)
        if unbeaten:
            lines.append(f'{search} never improved on {" or ".join(unbeaten)}, at one evaluation per workload.')
        elif rules:
            lines.append(f'{search} improved on every simple rule in at least one workload.')
        if 'RandomSearch' in names:
            lines.append('Same budget and repair, no learning: ' + _sentence(result['pairs'], search, 'RandomSearch'))
    if {'Greedy', 'GreedyDecreasing'} <= set(names):
        lines.append('Effect of VM order: ' + _sentence(result['pairs'], 'GreedyDecreasing', 'Greedy'))
    if {'HO', 'RuleStartHO'} <= set(names):
        lines.append('Effect of starting from the simple rules without repeated requests: ' + _sentence(result['pairs'], 'RuleStartHO', 'HO'))
    if {'RandomSearch', 'RandomRepair'} <= set(names):
        lines.append('Effect of the repair rule: ' + _sentence(result['pairs'], 'RandomSearch', 'RandomRepair'))
    return lines


def _unsolved(result):
    """Say plainly when no algorithm placed a workload; an empty table row is easy to misread as success."""
    placed = {case['replication'] for case in result['cases'] if case['status'] == 'RUN_OK'}
    missing = [reference for reference in result['references'] if reference['replication'] not in placed]
    if not missing:
        return []
    proven = sum(reference['status'] == 'INFEASIBLE' for reference in missing)
    if 'overloaded_hosts' in (result['your_placement'] or {}):        # Given has a placement, so it would be wrong to say that there is none.
        return [f'**This run has no placement that could be simulated in {len(missing)} of {len(result["references"])} workloads.**' + (f' Proven that none exists{placement_file.none_after(scenario_runner.cpu_of(result["resolved"]))}: {proven}.' if proven else ''), '']
    return [f'**No algorithm placed every VM in {len(missing)} of {len(result["references"])} workloads.** '
            + (f'Proven to have no placement at all: {proven}.' if proven else ''), '']


def _table(header, rows):
    return ['| ' + ' | '.join(header) + ' |', '|' + ' --- |' * len(header)] + ['| ' + ' | '.join(row) + ' |' for row in rows]


def report(result, run_id):
    resolved, references = result['resolved'], result['references']
    proven = sum(reference['status'] == 'PROVEN' for reference in references)
    percent = lambda value: '-' if value is None else f'{100 * value:.2f}%'
    number = lambda value, digits: '-' if value is None else f'{value:,.{digits}f}'
    lines = [f'# Placement comparison: {resolved["name"]}', '',
             f'Run `{run_id}` · objective `{resolved["objective"]["kind"]}` · {resolved["replications"]} paired workloads '
             f'({scenario_runner.vm_count(resolved)} VMs, {sum(host["count"] for host in resolved["hosts"])} hosts) · master seed {resolved["master_seed"]}', '',
             f'Validation: {result["validation"]}.', '',
             f'Best possible placement proven for **{proven} of {len(references)}** workloads. '
             + ('Gaps use only those.' if proven else 'No gap is reported, because no optimum is known.'), '',
             *(['Unused hosts count as powered on and idle, so emptying a host saves no idle power.', '']
               if scenario_runner.unused_idle(resolved) else []),
             *(['\n\n'.join((cpu_sharing.sentence(cpu), *cpu_sharing.warnings(cpu))), ''] if (cpu := scenario_runner.cpu_of(resolved)) else []),
             *(_unsolved(result)),
             *(['The VMs are an explicit list, so every replication is the same workload; only the search seed differs.', '']
               if scenario_runner.is_listed(resolved) else []), '## Findings', '', *['- ' + line for line in findings(result)], '', '## Algorithms', '',
             *_table(('Algorithm', 'Placed', 'Optimal', 'Mean gap', 'Worst gap', 'Evaluations', 'Until best', 'Feasible candidates', 'Time ms'),
                     [(row['algorithm'], placement_file.called(result['your_placement']) if row['placed'] + row['no_placement'] < row['cases'] else f'{row["placed"]}/{row["cases"]}', f'{row["optimal"]}/{row["proven_placed"]}',
                       percent(row['mean_gap']), percent(row['max_gap']), f'{row["evaluations_per_case"]:,}',
                       number(row['mean_evaluations_to_best'], 1), percent(row['candidate_feasibility_rate']),
                       '-' if row['algorithm'] == GIVEN else number(row['mean_allocation_wall_ns'] / 1e6, 2)) for row in result['algorithms']]), '',
             'Gap is how far the objective score is above the proven optimum. "Optimal" means exactly equal, out of the placed '
             'workloads with a proven optimum. One evaluation does not cost the same time in every algorithm, so both are shown; '
             'time includes writing the evaluation trace.'
             + (' Given was made outside Lattora, so nobody knows its effort and time.' if result['your_placement'] else ''), '', '## Pairs', '',
             *_table(('A', 'B', 'A better', 'Equal', 'B better', 'Only A placed', 'Only B placed', 'Neither'),
                     [(row['algorithm_a'], row['algorithm_b'], *(str(row[key]) for key in PAIRS[3:])) for row in result['pairs']]), '',
             '## Limits', '',
             'Descriptive counts for this synthetic static model and these workloads. They are not a significance test, '
             'do not transfer to other workloads or budgets, and are not evidence of real datacenter savings.', '']
    return '\n'.join(lines)


def write(result, run, output):
    """Derived files only, in a new directory outside the evidence, bound to the run by hash."""
    run_id = load(run/'run.json')['run_id']
    for name, header, rows in (('references.csv', REFERENCES, result['references']), ('cases.csv', CASES, result['cases']),
                               ('algorithms.csv', ALGORITHMS, result['algorithms']), ('pairs.csv', PAIRS, result['pairs'])):
        with (output/name).open('w', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=header, lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)
    (output/'report.md').write_text(report(result, run_id), encoding='utf-8')
    names = ('references.csv', 'cases.csv', 'algorithms.csv', 'pairs.csv', 'report.md')
    manifest = {'comparison_version': COMPARISON_VERSION, 'run_id': run_id, 'run_directory': str(run),
                'run_manifest_sha256': digest(run/'run.json'), 'state_limit': result['references'][0]['state_limit'],
                'algorithm_definitions': scenario_runner.algorithm_definitions(result['resolved']),
                'files': {name: digest(output/name) for name in names}}
    (output/'comparison.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')


def positive(value):
    if not value.isascii() or not value.isdigit() or not 0 < int(value) <= 10_000_000:
        raise argparse.ArgumentTypeError('state limit must be an integer from 1 to 10000000')
    return int(value)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog='lattora compare', allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     description=__doc__ + '\nFor a dynamic run it shows every planner against the case without moves, and for a tuning run the\nsettings and the answer. Both write no files.')
    parser.add_argument('directory', type=lattora_context.given_run, help='finished scenario, dynamic or tuning run: folder name, its last part, "latest" or a path')
    parser.add_argument('--output-dir', type=Path, help='scenario: parent for the new comparison directory')
    parser.add_argument('--state-limit', type=positive, default=placement_reference.DEFAULT_STATE_LIMIT,
                        help='scenario: placement states explored per workload before its optimum is reported as unknown (default: %(default)s)')
    parser.add_argument('--json', action='store_true', help='with "lattora compare": one JSON object on stdout, messages on stderr (beta: fields may still change)')
    return parser.parse_args(argv)


def compare(args, default_output=None):
    """Check the run, compare it and write the files. Return (their folder, the comparison)."""
    targets = run_validation.validation_targets(args.directory)
    if [kind for _, kind in targets] != ['scenario']:
        raise CodedError('NOT_SUPPORTED', 'Comparison needs a finished scenario, dynamic or tuning run.')
    run = targets[0][0].resolve()
    parent = (args.output_dir or default_output or scenario_runner.ROOT/'results').resolve()
    require(not parent.is_relative_to(args.directory.resolve()), 'Comparison output must be outside the selected experiment')
    if not lattora_context.writable(parent): raise lattora_context.ReadOnlyFolder(parent, evidence=args.directory.resolve())
    lattora_context.get_context().verify()
    result = analyze(run, args.state_limit)
    parent.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix='compare-', dir=parent))
    write(result, run, output)
    return output, result


def main(argv=None, *, options=None, default_output=None):
    output, _ = compare(options or parse_args(argv), default_output)
    print('\n'.join(map(sanitize, [*(output/'report.md').read_text(encoding='utf-8').split('\n'), f'Comparison written to: {output}'])))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError) as error:
        print(f'Comparison failed: {sanitize(error)}', file=sys.stderr)
        sys.exit(1)
