#!/usr/bin/env python3
"""Independent, streaming static scenario-schema-3 verification (stdlib only).

Nothing recorded is trusted: the request digest, the resolved document, the
effective map, per-replication generation, feasibility classes, the case matrix
and its seeds, the final placements with the host-relative power/energy model,
the selected objective and its declared normalization, scalar trace order and
the eligible-best chains, the rule-started members, the constructive baselines' exact placements (or lack
of one), the placement of Given against the stored file, the summary means and every counter are re-derived from the request bytes and the configuration model. Predicted objective
components are checked separately from post-simulation observed outcomes.
Scalar traces alone establish budgets/order/eligible-best consistency; coherently changed
discarded-candidate scalars pass those checks. search_replay therefore repeats every search
from its seed and compares each evaluation exactly. Runs above its size limit are only
checked unless --replay is given; the output always says which of the two happened.
Provenance metadata records artifact identity, not artifact authenticity.
Numerical tolerance: abs=1e-10, rel=2e-12, as in frozen schema-2 verification.
"""
import argparse
import csv
from datetime import datetime
import hashlib
import json
import re
import sys
from pathlib import Path

from algorithm_table import GIVEN
import cpu_sharing
import placement_file
import placement_reference
import scenario_runner
import search_replay
from statistics_validator import close, finite, require, seed
from stress_validator import digest, integer, load, rows, take, trace_order

SCENARIO_SCHEMA_VERSION = 3
SHARED_CPU_SCHEMA_VERSION = 4
OVERLOAD_SCHEMA_VERSION = 5
PROTOCOL = 'static_scenario_v3'
PHASE = 'scenario'
OBJECTIVE_VERSION = 1
POWER_NORMALIZATION = 'sum_host_max_w'
UTILIZATION_NORMALIZATION = 'reserved_peak_fraction'
SLA_MODEL = 'unsupported_constant_full'
# The engine's minimum event interval fixes the observed common workload release.
RELEASE_SECONDS = 0.125
PHASES = ('INITIAL', 'CHILD', 'RIVER_MALE', 'RIVER_FEMALE', 'PREDATOR', 'DEFENSE', 'ESCAPE', 'RANDOM')
ID = 'scenario_schema_version,run_id,phase,scenario,replication,algorithm,population,iterations'
CASE = ID + ',scenario_seed,workload_seed,optimizer_seed,scenario_sha256,status,error_code,error_message,vm_count,host_count,evaluations,objective_kind,objective_version,objective_score,predicted_power_w,predicted_reserved_peak_utilization,normalized_power,normalized_utilization,observed_utilization,observed_energy_j,observed_energy_kwh,observed_sla_violations,observed_sla_rate,observed_completed_cloudlets,observed_failed_cloudlets,observed_censored_cloudlets,observed_horizon_s,release_s,simulations,search_simulations,allocation_wall_ns'
PLACE = ID + ',vm_id,host_id'
OVERLOAD = 'scenario_schema_version,run_id,host_id,needed_mips,capacity_mips,exact_need_hundredths'
OUTCOME_FIELDS = CASE.split(',')[CASE.split(',').index('objective_score'):CASE.split(',').index('simulations')]
TRACE = ID + ',evaluation,iteration,stage,candidate_index,feasible,objective_score,predicted_power_w,predicted_reserved_peak_utilization,normalized_power,normalized_utilization,accepted,best_objective_score,best_power_w'
SUMMARY = 'scenario_schema_version,run_id,phase,scenario,algorithm,n,no_placement,objective_kind,objective_version,objective_mean,predicted_power_mean_w,predicted_reserved_peak_utilization_mean,normalized_power_mean,normalized_utilization_mean,observed_utilization_mean,observed_energy_mean_j,observed_sla_mean,allocation_mean_ns'
EVIDENCE_LIMIT = ('Scalar traces check order, budgets and eligible-best consistency; they cannot '
                  'independently replay discarded candidates or guarantee detection of coherent non-best scalar tampering.')
ALLOCATION_TIMING = ('End-to-end search including synchronous buffered scalar trace writing; '
                     'not pure CPU or directly comparable to frozen allocation timing.')
# These two texts are written again here, so that a run cannot claim other limits than the checker knows.
MODEL_LIMITS = ('Only constant full utilization (1.0), one cloudlet per VM, VmSchedulerSpaceShared, '
                'CloudletSchedulerSpaceShared, no migrations, no overcommit, a single simultaneous release and a linear '
                "idle-to-max power curve over the host's own total MIPS are simulated. PE, MIPS, RAM, bandwidth and storage "
                'limits are static reservation admission checks; they are not simulated network or storage contention.')
SHARED_MODEL_LIMITS = ('Every VM uses the same constant part of its CPU (workload.utilization) all the time, rounded up to a multiple of 8 MIPS for each core. A host may promise up to '
                       'overcommit.cpu times its cores to VMs (VmSchedulerTimeShared), but they never need more CPU than it has. Short peaks, waiting '
                       'for a core and the cost of switching between VMs are not simulated, so real VMs may be slower. Only one cloudlet per VM, '
                       'CloudletSchedulerSpaceShared, no migrations, a single simultaneous release and a linear idle-to-max power curve over the '
                       "host's own total MIPS are simulated. PE, MIPS, RAM, bandwidth and storage limits are static reservation admission checks; "
                       'they are not simulated network or storage contention.')

OVERLOAD_LIMITS = (' Only Given may need more CPU than a host has, up to placement.cpu_overload times. Then its overloaded hosts are calculated, '
                   'and it has no simulation, watts, energy or objective.')


def placement_metrics(spec, placements, objective, unused_idle=False):
    """Predicted and observed quantities from the host's own total MIPS; never assume frozen capacity.

    With unused_idle, a host without a VM draws its idle power until the horizon instead of nothing.
    """
    inputs = spec['inputs']
    hosts, vms, references, cpu = inputs['hosts'], inputs['vms'], spec['reference_seconds'], inputs.get('cpu')
    require(len(placements) == len(vms), 'Wrong final placement count')
    used = [[0] * 5 for _ in hosts]
    work = [0.0] * len(hosts)
    for vm, host_id, duration in zip(vms, placements, references):
        require(0 <= host_id < len(hosts), 'Unknown final host')
        host = hosts[host_id]
        require(vm['mipsPerPe'] <= host['mipsPerPe'], 'Final per-PE MIPS infeasible')
        require(vm['pes'] <= host['pes'], 'Final VM has more cores than its host')
        # `reserved` below is the CPU that the VMs use: with overcommit less than the speed that they were promised.
        demand, capacity = cpu_sharing.demand(vm, cpu), cpu_sharing.capacity(host, cpu)
        for dimension in range(5):
            used[host_id][dimension] += demand[dimension]
            require(used[host_id][dimension] <= capacity[dimension], 'Final placement infeasible')
        work[host_id] += demand[1] * duration
    horizon = max(references)
    normalizer = sum(host['maxW'] for host in hosts)
    require(normalizer > 0, 'Nonpositive power normalization')
    watts = energy = peak = 0.0
    for host, reserved, integral in zip(hosts, used, work):
        if reserved[1]:
            slope = host['maxW'] - host['idleW']
            total = host['pes'] * host['mipsPerPe']
            fraction = reserved[1] / total
            require(0 < fraction <= 1, 'Invalid reserved utilization')
            peak = max(peak, fraction)
            watts += host['idleW'] + slope * fraction
            energy += host['idleW'] * horizon + slope / total * integral
        elif unused_idle:
            watts += host['idleW']
            energy += host['idleW'] * horizon
    normalized_power = watts / normalizer
    require(0 < normalized_power <= 1, 'Predicted power outside its normalization')
    weights = objective['weights']
    score = weights['power'] * normalized_power + weights['utilization'] * peak
    total_capacity = sum(host['pes'] * host['mipsPerPe'] for host in hosts)
    observed_utilization = sum(work) / (total_capacity * horizon)
    require(0 < observed_utilization <= 1, 'Invalid observed utilization')
    return {'power': watts, 'reserved_peak_utilization': peak, 'normalized_power': normalized_power,
            'normalized_utilization': peak, 'objective': score, 'energy': energy, 'horizon': horizon,
            'observed_utilization': observed_utilization}


def candidate_order(algorithm, population, iterations):
    """Every scalar row's (iteration, stage, member); random controls draw independent candidates."""
    if algorithm in ('RandomSearch', 'RandomRepair'):
        return ((0, 'RANDOM', index) for index in range(population + 3 * population * iterations))
    return trace_order(algorithm, population, iterations)


def rule_members(algorithm, spec, objective, population, unused_idle=False):
    """Predicted components each rule-started member must show; None where the start is a random member."""
    members, seen = {}, []
    if algorithm == 'RuleStartHO':
        for member, rule in enumerate(placement_reference.START_RULES[:population]):
            placement = placement_reference.constructive_placement(rule, spec['inputs'], objective, unused_idle)
            if placement is not None and placement not in seen:
                seen.append(placement)
                members[member] = placement_metrics(spec, placement, objective, unused_idle)
    return members


def same(left, right):
    """Equal as JSON. With == alone, true would pass for 1."""
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def identity(row, expected):
    require([row[key] for key in ID.split(',')] == expected, 'Wrong/duplicate/reordered case identity')


def effective_bytes(resolved, config_sha256):
    """SORTED key=value lines re-derived from the resolution, not read from the artifact."""
    values = scenario_runner.effective(resolved, config_sha256)
    return ''.join(f'{key}={values[key]}\n' for key in sorted(values)).encode()


def trace_components(trace, objective, normalizer):
    """One scalar row's predicted components, or None for an infeasible candidate."""
    fields = ('objective_score', 'predicted_power_w', 'predicted_reserved_peak_utilization',
              'normalized_power', 'normalized_utilization')
    require(trace['feasible'] in ('true', 'false') and trace['accepted'] in ('true', 'false'),
            'Invalid scalar flags')
    if trace['feasible'] == 'false':
        require(all(trace[field] == '' for field in fields), 'Infeasible trace has numeric components')
        return None
    require(all(trace[field] != '' for field in fields), 'Feasible trace lacks components')
    score, power, peak, normalized_power, normalized_utilization = (finite(trace[field]) for field in fields)
    require(power > 0 and 0 < peak <= 1 and 0 <= normalized_power <= 1
            and 0 < normalized_utilization <= 1 and 0 <= score <= 1, 'Invalid weighted components')
    close(normalized_power, power / normalizer, 'normalized power')
    close(normalized_utilization, peak, 'normalized utilization')
    weights = objective['weights']
    close(score, weights['power'] * normalized_power + weights['utilization'] * normalized_utilization,
          'weighted objective score')
    return score, power, peak, normalized_power, normalized_utilization


def validate(directory, replay=False):
    """Raise ValueError unless the exact complete matrix and durable evidence validate; return the replay status line.

    replay=True also replays runs above the default size limit.
    """
    try:
        return search_replay.replay_run(directory, _validate(Path(directory)), force=replay)
    except (OSError, KeyError, TypeError, OverflowError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f'Invalid or missing scenario evidence: {error}') from error


def _kept_placement(directory):
    try:
        return placement_file.read(directory / 'config/placement.csv', links=False)
    except OSError as error:
        raise ValueError('config/placement.csv is not a regular file') from error


def _validate(directory):
    require((scenario_runner.PROTOCOL, scenario_runner.SCENARIO_SCHEMA_VERSION, scenario_runner.SHARED_CPU_SCHEMA_VERSION, scenario_runner.OVERLOAD_SCHEMA_VERSION, scenario_runner.PHASE)
            == (PROTOCOL, SCENARIO_SCHEMA_VERSION, SHARED_CPU_SCHEMA_VERSION, OVERLOAD_SCHEMA_VERSION, PHASE), 'Scenario protocol drifted from the configuration model')
    m = load(directory / 'run.json')
    require(m.get('experiment_kind') == 'static_scenario' and m.get('scenario_schema_version') in (SCENARIO_SCHEMA_VERSION, SHARED_CPU_SCHEMA_VERSION, OVERLOAD_SCHEMA_VERSION)
            and not ({'schema_version', 'stress_schema_version'} & m.keys()), 'Requires isolated scenario schema 3, 4 or 5')
    require(m.get('protocol') == PROTOCOL and m.get('profile') == PHASE, 'Wrong scenario protocol or profile')
    require(m['state'] == 'COMPLETE' and m['error'] is None, 'Requires COMPLETE successful scenario run')
    run_id = m['run_id']
    require(isinstance(run_id, str) and re.fullmatch(r'scenario-[A-Za-z0-9-]+', run_id), 'Invalid run identity')
    requested = (directory / 'config/requested.json').read_bytes()
    config_sha256 = hashlib.sha256(requested).hexdigest()
    require(m['config_sha256'] == config_sha256, 'Configuration digest does not match config/requested.json')
    resolved = scenario_runner.resolve_config(scenario_runner.load_config(directory / 'config/requested.json'))
    cpu = scenario_runner.cpu_of(resolved)
    overload = placement_file.allowed_load(resolved) > 100
    version = OVERLOAD_SCHEMA_VERSION if overload else SHARED_CPU_SCHEMA_VERSION if cpu else SCENARIO_SCHEMA_VERSION
    require(same(m['scenario_schema_version'], version), f'A run with these CPU settings has scenario schema {version}')
    equal = same if cpu or overload else lambda left, right: left == right      # Runs from before overcommit stay as valid as they were.
    require(equal(m['resolved_config'], resolved), 'Recorded resolution differs from the requested configuration')
    require(equal(load(directory / 'config/resolved.json'), resolved), 'config/resolved.json differs from the requested configuration')
    name, master, replications = resolved['name'], resolved['master_seed'], resolved['replications']
    algorithms, objective = resolved['algorithms'], resolved['objective']
    unused_idle = scenario_runner.unused_idle(resolved)
    require(objective['kind'] in ('power', 'utilization', 'weighted') and objective['version'] == OBJECTIVE_VERSION
            and objective['normalization']['power'] == POWER_NORMALIZATION
            and objective['normalization']['utilization'] == UTILIZATION_NORMALIZATION,
            'Unsupported or unversioned objective')
    normalizer = sum(host['maxW'] for host in scenario_runner.generated_spec(resolved, 0)['inputs']['hosts'])
    require(objective['normalization']['power_max_w_sum'] == normalizer,
            'Recorded power normalization differs from the host ceilings')
    require(m.get('objective') == objective, 'Recorded objective differs from the resolved configuration')
    require(m['config_name'] == name and type(m['master_seed']) is int and m['master_seed'] == master,
            'Recorded configuration identity differs from the resolved configuration')
    plan = scenario_runner.planned_work(resolved)
    require(m['effective_config'] == scenario_runner.effective(resolved, config_sha256), 'Wrong effective configuration')
    require((directory / 'effective.properties').read_bytes() == effective_bytes(resolved, config_sha256),
            'Altered effective.properties')
    require(type(plan['expected_cases']) is int and type(plan['expected_evaluations']) is int
            and plan['expected_cases'] > 0, 'Invalid planned work')
    # Read once, so its hash and the check of the placement are about the same bytes.
    kept = _kept_placement(directory) if overload else None
    # The placement file is the same in every replication, and so are its VMs. So are the hosts that it overloads.
    given, overloads = None, {}
    if overload:
        inputs = scenario_runner.generated_spec(resolved, 0)['inputs']
        given = placement_file.parse(kept, resolved, inputs)
        overloads = placement_file.overloads(given, inputs)
    overloaded_cases = replications if overloads else 0
    placed_cases = m['successful_cases']
    require(type(placed_cases) is int and 0 <= placed_cases <= plan['expected_cases'], 'Wrong successful_cases')
    counters = dict(expected_cases=plan['expected_cases'], attempted_cases=plan['expected_cases'],
                    successful_cases=placed_cases, no_placement_cases=plan['expected_cases'] - placed_cases - overloaded_cases, failed_cases=0, unattempted_cases=0,
                    expected_evaluations=plan['expected_evaluations'], completed_evaluations=plan['expected_evaluations'],
                    expected_simulations=plan['expected_cases'], completed_simulations=placed_cases,
                    search_simulations=0, **({'overloaded_cases': overloaded_cases} if overload else {}))
    for key, value in counters.items():
        require(type(m[key]) is int and m[key] == value, f'Wrong {key}')
    require(m['algorithm_definitions'] == scenario_runner.algorithm_definitions(resolved),
            'Wrong algorithm definitions')
    require(m['expected_cases'] == replications * len(algorithms), 'Wrong expected case count')
    require(m['feasibility'] == scenario_runner.feasibilities(resolved), 'Recorded feasibility differs from the derived classification')
    require(m['evidence_limit'] == EVIDENCE_LIMIT and m['allocation_timing'] == ALLOCATION_TIMING
            and m['model_limits'] == (SHARED_MODEL_LIMITS if cpu else MODEL_LIMITS) + (OVERLOAD_LIMITS if overload else ''), 'Missing evidence/timing/model limits')
    progress = load(directory / 'progress.json')
    progress_expected = {key: m[key] for key in ['experiment_kind', 'scenario_schema_version', 'run_id', 'state', 'error']
                         + list(counters)}
    progress_expected['current_case'] = None
    require(progress == progress_expected, 'Wrong complete progress state')
    require(datetime.fromisoformat(m['finished_at']) >= datetime.fromisoformat(m['started_at']), 'Invalid run times')
    require(m['cloudsim_version'] == '8.5.7' and type(m['git_dirty']) is bool and type(m['max_heap_bytes']) is int
            and m['max_heap_bytes'] > 0 and type(m.get('execution_workers')) is int and m['execution_workers'] >= 1,
            'Invalid provenance')
    for field in ['source_version', 'java_version', 'os', 'arch']:
        require(isinstance(m[field], str) and m[field], f'Missing provenance {field}')
    if m['artifact_sha256'] is None:
        require(m['source_version'] == 'development (unpackaged)' and m['git_revision'] == 'unknown' and m['git_dirty'],
                'Unlabeled unpackaged artifact')
    else:
        require(isinstance(m['artifact_sha256'], str) and re.fullmatch('[a-f0-9]{64}', m['artifact_sha256'])
                and isinstance(m['git_revision'], str) and re.fullmatch('[a-f0-9]{40}', m['git_revision']),
                'Invalid artifact provenance')
    files = {'config/requested.json', 'config/resolved.json', 'effective.properties', 'raw/cases.csv',
             'raw/placements.csv', 'raw/evaluations.csv', 'analysis/summary.csv'} | {f'scenarios/replication-{r}.json'
                                                                                    for r in range(replications)}
    if 'placement' in resolved:
        files.add('config/placement.csv')
    if overloads:
        files.add('analysis/overloaded_hosts.csv')
    require(isinstance(m['files'], dict) and set(m['files']) == files, 'Wrong required files')
    if 'placement' in resolved and kept is None:
        kept = _kept_placement(directory)
    for file in files:
        found = hashlib.sha256(kept).hexdigest() if file == 'config/placement.csv' else digest(directory / file)
        require(m['files'][file] == found, f'Hash mismatch: {file}')
    # The run directory itself must contain exactly the recorded evidence; nothing unlisted.
    listed = files | {'run.json', 'progress.json'}
    require({str(found.relative_to(directory)) for found in directory.rglob('*') if found.is_file()} == listed,
            'Unlisted evidence files in the run directory')
    summaries = {algorithm: [0] + [0.0] * 9 for algorithm in algorithms}
    recorded_placed = 0
    case_rows = rows(directory / 'raw/cases.csv', CASE)
    placement_rows = rows(directory / 'raw/placements.csv', PLACE)
    trace_rows = rows(directory / 'raw/evaluations.csv', TRACE)
    try:
        for replication in range(replications):
            spec = scenario_runner.generated_spec(resolved, replication)
            require(equal(load(directory / f'scenarios/replication-{replication}.json'), spec),
                    'Seed/dimension/canonical specification mismatch')
            require(spec['scenario_sha256'] == hashlib.sha256(spec['canonical_text'].encode('utf-8')).hexdigest(),
                    'Scenario fingerprint does not match its canonical text')
            classification = scenario_runner.feasibility(spec['inputs'], replication)
            require(classification['kind'] != 'INFEASIBLE_PROVED', 'Completed run records an infeasibility proof')
            if classification['kind'] == 'CONSTRUCTIBLE':
                # The witness must pass the same admission checks as every recorded placement.
                placement_metrics(spec, scenario_runner.witness(spec['inputs'])[1], objective, unused_idle)
            seeds = spec['inputs']['seeds']
            v, h = len(spec['inputs']['vms']), len(spec['inputs']['hosts'])
            for algorithm in algorithms:
                search = algorithm in scenario_runner.SEARCH_ALGORITHMS
                expected_id = [str(version), run_id, PHASE, name, str(replication), algorithm,
                               str(resolved['optimizer']['population']) if search else '',
                               str(resolved['optimizer']['iterations']) if search else '']
                row = take(case_rows, 'case')
                identity(row, expected_id)
                # An overloaded host would look cheaper than it is, so such a case has a placement but no numbers.
                crowded = algorithm == GIVEN and bool(overloads)
                placed = row['status'] == 'RUN_OK' and not crowded
                require((row['status'], row['error_code'], row['error_message']) == (
                    ('RUN_OK', '', '') if placed else ('OVERLOADED', '', '') if crowded else
                    ('NO_PLACEMENT', 'ALGORITHM_NO_FEASIBLE_PLACEMENT', 'No feasible final placement')), 'Invalid case status')
                require(row['scenario_seed'] == str(seeds['scenarioSeed']) and row['workload_seed'] == str(seeds['workloadSeed'])
                        and row['optimizer_seed'] == (str(seed(master, PHASE, name, replication, 'optimizer', algorithm))
                                                      if search else '')
                        and row['scenario_sha256'] == spec['scenario_sha256'], 'Seed/spec/hash mismatch')
                require(row['objective_kind'] == objective['kind'] and integer(row['objective_version'], 'objective_version')
                        == OBJECTIVE_VERSION, 'Wrong recorded objective')
                for field, value in [('vm_count', v), ('host_count', h),
                                     ('evaluations', plan['evaluation_budget'] if search else 1),
                                     ('simulations', 1 if placed else 0), ('search_simulations', 0)]:
                    require(integer(row[field], field) == value, f'Wrong {field}')
                final = metrics = None
                if placed:
                    for field, value in [('observed_sla_violations', 0), ('observed_completed_cloudlets', v),
                                         ('observed_failed_cloudlets', 0), ('observed_censored_cloudlets', 0)]:
                        require(integer(row[field], field) == value, f'Wrong {field}')
                if placed or crowded:
                    final = []
                    for vm in range(v):
                        placement = take(placement_rows, 'placement')
                        identity(placement, expected_id)
                        require(integer(placement['vm_id'], 'vm_id') == vm, 'Wrong/duplicate/reordered VM placement')
                        final.append(integer(placement['host_id'], 'host_id'))
                if placed:
                    metrics = placement_metrics(spec, final, objective, unused_idle)
                else:
                    require(all(row[field] == '' for field in OUTCOME_FIELDS), 'A case without a simulation has outcome values')
                if algorithm in placement_reference.CONSTRUCTIVE:
                    require(placement_reference.constructive_placement(algorithm, spec['inputs'], objective, unused_idle) == final,
                            f'{algorithm} placement differs from its declared rule')
                if algorithm == GIVEN:
                    if given is None:
                        given = placement_file.parse(kept, resolved, spec['inputs'])
                    require(final == given, 'Given placement differs from config/placement.csv')
                for field, value in [] if not placed else [
                                     ('objective_score', metrics['objective']),
                                     ('predicted_power_w', metrics['power']),
                                     ('predicted_reserved_peak_utilization', metrics['reserved_peak_utilization']),
                                     ('normalized_power', metrics['normalized_power']),
                                     ('normalized_utilization', metrics['normalized_utilization']),
                                     ('observed_utilization', metrics['observed_utilization']),
                                     ('observed_energy_j', metrics['energy']),
                                     ('observed_energy_kwh', metrics['energy'] / 3600000),
                                     ('observed_horizon_s', metrics['horizon']), ('release_s', RELEASE_SECONDS),
                                     ('observed_sla_rate', 0)]:
                    close(row[field], value, field)
                nanos = integer(row['allocation_wall_ns'], 'allocation_wall_ns')
                require(0 <= nanos < 1 << 63, 'Invalid allocation time')
                if search:
                    best_objective = best_power = None
                    incumbents = [None] * resolved['optimizer']['population']
                    started = rule_members(algorithm, spec, objective, len(incumbents), unused_idle)
                    for evaluation, (iteration, stage, member) in enumerate(
                            candidate_order(algorithm, resolved['optimizer']['population'], resolved['optimizer']['iterations']), 1):
                        trace = take(trace_rows, 'evaluation')
                        identity(trace, expected_id)
                        require(stage in PHASES and (integer(trace['evaluation'], 'evaluation'),
                                                     integer(trace['iteration'], 'iteration'), trace['stage'],
                                                     integer(trace['candidate_index'], 'candidate_index'))
                                == (evaluation, iteration, stage, member), 'Wrong scalar evaluation sequence/budget')
                        components = trace_components(trace, objective, normalizer)
                        score = None if components is None else components[0]
                        power = None if components is None else components[1]
                        accepted = trace['accepted'] == 'true'
                        if stage == 'INITIAL' and member in started:
                            require(components is not None, 'Start member differs from its declared rule')
                            for value, key in zip(components, ('objective', 'power', 'reserved_peak_utilization',
                                                               'normalized_power', 'normalized_utilization')):
                                close(value, started[member][key], 'Start member of its declared rule: ' + key)
                        # Random controls keep one incumbent; population searches keep one per member.
                        slot = 0 if stage == 'RANDOM' else member
                        if stage in ('INITIAL', 'CHILD'):
                            require(accepted, 'Population insertion must be accepted')
                        elif stage == 'PREDATOR':
                            require(not accepted, 'Predator cannot be eligible')
                        else:
                            require(accepted == (score is not None
                                                 and (incumbents[slot] is None or score < incumbents[slot])),
                                    'Wrong slot acceptance')
                        if stage == 'INITIAL' or accepted and stage != 'CHILD':
                            incumbents[slot] = score
                        if accepted and score is not None:
                            best_objective = score if best_objective is None else min(best_objective, score)
                            best_power = power if best_power is None else min(best_power, power)
                        if best_objective is None:
                            require(trace['best_objective_score'] == '' and trace['best_power_w'] == '',
                                    'Unexpected eligible best')
                        else:
                            close(trace['best_objective_score'], best_objective, 'eligible-best objective chain')
                            close(trace['best_power_w'], best_power, 'eligible-best power chain')
                    require((best_objective is not None) == placed, 'Case status disagrees with its scalar trace')
                    if placed:
                        close(row['objective_score'], best_objective, 'Final eligible trace best')
                if not placed:
                    continue
                recorded_placed += 1
                totals = summaries[algorithm]
                totals[0] += 1
                for index, key in enumerate(('objective', 'power', 'reserved_peak_utilization', 'normalized_power',
                                             'normalized_utilization', 'observed_utilization', 'energy'), 1):
                    totals[index] += metrics[key]
                totals[8] += 0
                totals[9] += nanos
        for iterator, label in [(case_rows, 'cases'), (placement_rows, 'placements'), (trace_rows, 'evaluations')]:
            require(next(iterator, None) is None, f'Extra/duplicate {label}')
        require(recorded_placed == placed_cases, 'Placed case count disagrees with its rows')
    finally:
        for iterator in [case_rows, placement_rows, trace_rows]:
            iterator.close()
    if overloads:
        recorded = [tuple(integer(row[field], field) for field in ('host_id', 'needed_mips', 'capacity_mips', 'exact_need_hundredths')) for row in rows(directory / 'analysis/overloaded_hosts.csv', OVERLOAD)
                    if require(row['scenario_schema_version'] == str(version) and row['run_id'] == run_id, 'Wrong identity of an overloaded host') is None]
        require(recorded == [(host, *load) for host, load in overloads.items()], 'Recorded overloaded hosts differ from the placement')
    summary_rows = rows(directory / 'analysis/summary.csv', SUMMARY)
    try:
        for algorithm in algorithms:
            row = take(summary_rows, 'summary')
            totals = summaries[algorithm]
            require([row[key] for key in ['scenario_schema_version', 'run_id', 'phase', 'scenario', 'algorithm', 'n', 'no_placement']]
                    == [str(version), run_id, PHASE, name, algorithm, str(totals[0]), str(0 if algorithm == GIVEN and overloads else replications - totals[0])], 'Wrong summary identity/count/order')
            require(row['objective_kind'] == objective['kind']
                    and integer(row['objective_version'], 'objective_version') == OBJECTIVE_VERSION,
                    'Wrong summary objective')
            for field, total in zip(['objective_mean', 'predicted_power_mean_w',
                                     'predicted_reserved_peak_utilization_mean', 'normalized_power_mean',
                                     'normalized_utilization_mean', 'observed_utilization_mean',
                                     'observed_energy_mean_j', 'observed_sla_mean', 'allocation_mean_ns'], totals[1:]):
                if totals[0]:
                    close(row[field], total / totals[0], field)
                else:
                    require(row[field] == '', 'Summary mean without a placed case')
        require(next(summary_rows, None) is None, 'Extra summary')
    finally:
        summary_rows.close()
    return resolved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_directory', type=Path)
    parser.add_argument('--replay', action='store_true',
                        help='replay the searches of a run of any size; large runs are otherwise only checked')
    args = parser.parse_args()
    try:
        status = validate(args.run_directory, args.replay)
    except ValueError as error:
        print(f'INVALID: {error}', file=sys.stderr)
        return 1
    print(f'VALID static_scenario scenario_schema_version={load(args.run_directory / "run.json")["scenario_schema_version"]}; {status}')
    if not status.startswith('REPLAYED'):
        print(EVIDENCE_LIMIT)
    return 0


if __name__ == '__main__':
    sys.exit(main())
