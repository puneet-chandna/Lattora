"""Independent placement references (stdlib only): the constructive rules and proven optimums.

Nothing here reads engine results. The constructive rules are re-derived so the validator
can check a recorded placement, or a recorded lack of one, host by host. Optimums use exact
integer scores, so a gap of zero means equality rather than closeness within a tolerance.
"""
from fractions import Fraction
from math import gcd, lcm

import algorithm_table

CONSTRUCTIVE = algorithm_table.RULES
# RuleStartHO starts from these, in this order; a new rule does not change that search.
START_RULES = ('FirstFit', 'BestFit', 'Greedy', 'GreedyDecreasing')
DEFAULT_STATE_LIMIT = 20_000
# Larger instances are reported as unknown without searching; each explored state scans every host.
MAX_REFERENCE_CELLS = 20_000
# Below this many raw assignments the optimum is also checked by plain enumeration.
ENUMERATION_LIMIT = 100_000


def _demand(vm):
    return vm['pes'], vm['pes'] * vm['mipsPerPe'], vm['ramMiB'], vm['bwMbps'], vm['storageMiB']


def _capacity(host):
    return host['pes'], host['pes'] * host['mipsPerPe'], host['ramMiB'], host['bwMbps'], host['storageMiB']


def constructive_placement(algorithm, inputs, objective, unused_idle=False):
    """Host id per VM id, or None when the rule cannot place a VM. Mirrors the engine's float evaluation order.

    With unused_idle, a host without a VM already draws its idle power, so using it adds none.
    """
    hosts, vms = inputs['hosts'], inputs['vms']
    capacity = [_capacity(host) for host in hosts]
    used = [[0] * 5 for _ in hosts]
    normalizer = float(sum(host['maxW'] for host in hosts))
    weights = objective['weights']

    def fits(vm, demand, index):
        return (vm['mipsPerPe'] <= hosts[index]['mipsPerPe']
                and all(need <= cap - taken for need, cap, taken in zip(demand, capacity[index], used[index])))

    def residual(demand, index):
        total = 0.0
        for need, cap, taken in zip(demand, capacity[index], used[index]):
            total += float(cap - taken - need) / cap
        return total / 5

    def added_cost(demand, index):
        host = hosts[index]
        watts = (0 if used[index][1] or unused_idle else host['idleW']) + (host['maxW'] - host['idleW']) * (demand[1] / capacity[index][1])
        if objective['kind'] == 'power':
            return watts
        return (weights['power'] * (watts / normalizer)
                + weights['utilization'] * ((used[index][1] + demand[1]) / capacity[index][1]))

    # A rule without its own check here must fail, not pass for another one.
    costs = {'BestFit': residual, 'Greedy': added_cost, 'GreedyDecreasing': added_cost}
    if algorithm != 'FirstFit' and algorithm not in costs:
        raise ValueError(f'No independent check for the rule {algorithm}')
    order = list(vms)
    if algorithm == 'GreedyDecreasing':
        order.sort(key=lambda vm: (-vm['pes'] * vm['mipsPerPe'], -vm['ramMiB'], vm['id']))
    result = [None] * len(vms)
    for vm in order:
        demand = _demand(vm)
        choices = (index for index in range(len(hosts)) if fits(vm, demand, index))
        if algorithm == 'FirstFit':
            selected = next(choices, None)
        else:
            # min keeps the first of equal costs, which is the lowest host id.
            selected = min(choices, key=lambda index: costs[algorithm](demand, index), default=None)
        if selected is None:
            return None
        used[selected] = [taken + need for taken, need in zip(used[selected], demand)]
        result[vm['id']] = selected
    return result


class ExactModel:
    """The declared objective in integers: score = scaled / denominator, with no rounding."""

    def __init__(self, inputs, objective, unused_idle=False):
        self.hosts, self.vms = inputs['hosts'], inputs['vms']
        self.capacity = [_capacity(host) for host in self.hosts]
        self.demand = [_demand(vm) for vm in self.vms]
        power, utilization = (Fraction(str(objective['weights'][key])) for key in ('power', 'utilization'))
        weight_scale = lcm(power.denominator, utilization.denominator)
        mips_scale = lcm(*(capacity[1] for capacity in self.capacity))
        normalizer = sum(host['maxW'] for host in self.hosts)
        power_weight = int(power * weight_scale)
        # Idle cost is paid when a host opens. If unused hosts idle too, it is one constant and opening is free.
        self.idle = [power_weight * host['idleW'] * mips_scale for host in self.hosts]
        self.constant = 0
        if unused_idle:
            self.constant, self.idle = sum(self.idle), [0] * len(self.hosts)
        self.slope = [power_weight * (host['maxW'] - host['idleW']) * (mips_scale // capacity[1])
                      for host, capacity in zip(self.hosts, self.capacity)]
        self.peak = [int(utilization * weight_scale) * normalizer * (mips_scale // capacity[1]) for capacity in self.capacity]
        self.denominator = weight_scale * mips_scale * normalizer

    def fits(self, vm, host, used):
        return (self.vms[vm]['mipsPerPe'] <= self.hosts[host]['mipsPerPe']
                and all(taken + need <= cap for taken, need, cap in zip(used, self.demand[vm], self.capacity[host])))

    def scaled(self, placement):
        """Exact scaled score of a complete placement; raises when it is infeasible."""
        used = [(0,) * 5 for _ in self.hosts]
        if len(placement) != len(self.vms):
            raise ValueError('Reference placement has the wrong VM count')
        for vm, host in enumerate(placement):
            if not self.fits(vm, host, used[host]):
                raise ValueError('Reference placement is infeasible')
            used[host] = tuple(taken + need for taken, need in zip(used[host], self.demand[vm]))
        return self._score([state[1] for state in used])

    def _score(self, mips):
        return (self.constant + sum(self.idle[h] + self.slope[h] * value for h, value in enumerate(mips) if value)
                + max(self.peak[h] * value for h, value in enumerate(mips)))

    def score(self, scaled):
        return float(Fraction(scaled, self.denominator))


def _enumerate(model):
    """Best scaled score over every feasible assignment, or None. Shares no pruning with the bounded search."""
    best = None
    used = [(0,) * 5 for _ in model.hosts]

    def place(vm):
        nonlocal best
        if vm == len(model.vms):
            score = model._score([state[1] for state in used])
            best = score if best is None else min(best, score)
            return
        for host, before in enumerate(used):
            if model.fits(vm, host, before):
                used[host] = tuple(taken + need for taken, need in zip(before, model.demand[vm]))
                place(vm + 1)
                used[host] = before
    place(0)
    return best


class _LimitReached(Exception):
    pass


def optimum(inputs, objective, state_limit=DEFAULT_STATE_LIMIT, unused_idle=False):
    """Prove the best placement, or say it is unknown. An UNKNOWN result never carries an optimum.

    Branch and bound over host-load states. Two partial placements whose identical hosts carry
    the same loads have the same completions and the same score so far, so one is enough.
    """
    model = ExactModel(inputs, objective, unused_idle)
    if len(model.hosts) * len(model.vms) > MAX_REFERENCE_CELLS:
        return {'status': 'UNKNOWN', 'states': 0, 'state_limit': state_limit, 'proof': None, 'placement': None,
                'scaled': None, 'objective_score': None, 'lower_bound': None}, model
    order = sorted(range(len(model.vms)), key=lambda vm: (model.demand[vm], model.vms[vm]['mipsPerPe']), reverse=True)
    order.sort(key=lambda vm: -model.demand[vm][1])
    host_count, vm_count = len(model.hosts), len(model.vms)
    kinds = {}
    kind = [kinds.setdefault((model.hosts[h]['mipsPerPe'], model.capacity[h], model.idle[h], model.slope[h],
                              model.peak[h]), len(kinds)) for h in range(host_count)]
    # Per remaining suffix: total demand, and the least MIPS cost with every VM on its cheapest admissible host.
    rest = [(0,) * 5] * (vm_count + 1)
    dynamic = [0] * (vm_count + 1)
    placeable = True
    for position in range(vm_count - 1, -1, -1):
        vm = order[position]
        slopes = [model.slope[h] for h in range(host_count) if model.fits(vm, h, (0,) * 5)]
        placeable = placeable and bool(slopes)
        rest[position] = tuple(total + need for total, need in zip(rest[position + 1], model.demand[vm]))
        dynamic[position] = dynamic[position + 1] + min(slopes, default=0) * model.demand[vm][1]
    # Peak can never drop below the load level that spreads all MIPS evenly; compare in peak units per host.
    total_mips, total_capacity = rest[0][1], sum(capacity[1] for capacity in model.capacity)
    level = -(-model.peak[0] * model.capacity[0][1] * total_mips // total_capacity)
    idle_step = gcd(*model.idle)
    by_dimension = [sorted(range(host_count), key=lambda h: Fraction(model.idle[h], model.capacity[h][d])) for d in range(5)]

    def idle_bound(position, used):
        """Least idle cost of the extra hosts the remaining demand must open, from each capacity alone."""
        bound = 0
        for d in range(5):
            missing = rest[position][d] - sum(model.capacity[h][d] - used[h][d] for h in range(host_count) if used[h][1])
            cost = 0
            for h in by_dimension[d]:
                if missing <= 0:
                    break
                if not used[h][1]:
                    size = model.capacity[h][d]
                    cost += model.idle[h] if missing >= size else Fraction(model.idle[h] * missing, size)
                    missing -= size
            if missing > 0:
                return None
            bound = max(bound, cost)
        # Whole hosts are opened, so their idle cost is a multiple of the common step.
        return 0 if not idle_step else -(-Fraction(bound) // idle_step) * idle_step

    best_score = best_plan = None
    seen = set()
    used = [(0,) * 5 for _ in range(host_count)]
    plan = [None] * vm_count
    lower = None

    def place(position, power, peak):
        nonlocal best_score, best_plan, lower
        extra = idle_bound(position, used)
        if extra is None:
            return
        bound = power + dynamic[position] + extra + max(peak, level)
        if position == 0:
            lower = bound
        if best_score is not None and bound >= best_score:
            return
        if position == vm_count:
            best_score, best_plan = power + peak, plan[:]
            return
        state = (position, tuple(sorted(zip(kind, used))))
        if state in seen:
            return
        if len(seen) >= state_limit:
            raise _LimitReached
        seen.add(state)
        vm = order[position]
        mips = model.demand[vm][1]
        choices, tried = [], set()
        for h in range(host_count):
            if (kind[h], used[h]) not in tried and model.fits(vm, h, used[h]):
                tried.add((kind[h], used[h]))
                cost = (0 if used[h][1] else model.idle[h]) + model.slope[h] * mips
                reached = max(peak, model.peak[h] * (used[h][1] + mips))
                choices.append((cost + reached, h, cost, reached))
        for _, h, cost, reached in sorted(choices):
            before = used[h]
            used[h] = tuple(taken + need for taken, need in zip(before, model.demand[vm]))
            plan[vm] = h
            place(position + 1, power + cost, reached)
            used[h] = before

    try:
        if placeable:
            place(0, model.constant, 0)
        proven = True
    except (_LimitReached, RecursionError):
        proven = False
    result = {'status': 'PROVEN' if proven else 'UNKNOWN', 'states': len(seen), 'state_limit': state_limit,
              'proof': None, 'placement': None, 'scaled': None, 'objective_score': None,
              'lower_bound': None if lower is None else model.score(lower)}
    if not proven:
        return result, model
    if best_score is None:
        result.update(status='INFEASIBLE', proof='branch_and_bound', lower_bound=None)
    else:
        if model.scaled(best_plan) != best_score:
            raise ValueError('Reference optimum does not match its own placement')
        result.update(proof='branch_and_bound', placement=best_plan, scaled=best_score,
                      objective_score=model.score(best_score), lower_bound=model.score(best_score))
    if host_count ** vm_count <= ENUMERATION_LIMIT:
        if _enumerate(model) != best_score:
            raise ValueError('Branch and bound disagrees with plain enumeration')
        result['proof'] = 'branch_and_bound+enumeration'
    return result, model
