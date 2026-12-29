"""Independent replay of every recorded search from its seed and inputs (stdlib only, no Java).

A replay draws the same java.util.Random numbers, evaluates the same candidates and compares
every trace row and the final placement exactly. Placements and scores need only + - * / and
sqrt, which IEEE 754 fixes on every platform, so any difference in them is a real difference.

HO also uses Math.pow, Math.sin, Math.cos and Math.exp, whose last bit Java leaves open. Genes
that depend on them carry the range of values any Java platform may produce. The endpoints go
through the engine's own expressions; rounding is monotonic, so the range stays complete. When
a decision (a host, an order, a branch) is not the same over the whole range, the replay of
that search stops as inconclusive instead of guessing. No other algorithm uses these functions.

To add an algorithm, write one function like _genetic and register it in SEARCHES.
"""
import csv
from itertools import islice
import math
from pathlib import Path
import struct

from placement_reference import CONSTRUCTIVE, constructive_placement
from scenario_runner import SEARCH_ALGORITHMS, generated_spec, planned_work, unused_idle, vm_count
from statistics_validator import JavaRandom, require

# Java allows 1 ulp of error; the rest covers the math library this Python uses.
ULPS = 4
# Larger runs are replayed only when asked. One step took at most 0.11 microseconds here, so this is a few seconds.
STEP_LIMIT = 50_000_000
# RuleStartHO redraws at most this many hosts of a proposal that repeats a member's request.
REPEAT_REDRAWS = 3


class Inconclusive(Exception):
    """The rest of this search cannot be replayed with certainty."""


def java_log(x):
    """StrictMath.log for positive normal doubles: the fdlibm algorithm Java specifies bit for bit."""
    bits = struct.unpack('>Q', struct.pack('>d', x))[0]
    high = bits >> 32
    exponent, high = (high >> 20) - 1023, high & 0xfffff
    carry = (high + 0x95f64) & 0x100000
    x = struct.unpack('>d', struct.pack('>Q', (high | (carry ^ 0x3ff00000)) << 32 | bits & 0xffffffff))[0]
    k = float(exponent + (carry >> 20))
    f = x - 1.0
    k_high, k_low = k * 6.93147180369123816490e-01, k * 1.90821492927058770002e-10
    if (0xfffff & (2 + high)) < 3:
        if f == 0.0:
            return k_high + k_low
        r = f * f * (0.5 - 0.33333333333333333 * f)
        return f - r if k == 0 else k_high - ((r - k_low) - f)
    s = f / (2.0 + f)
    z = s * s
    w = z * z
    t1 = w * (3.999999999940941908e-01 + w * (2.222219843214978396e-01 + w * 1.531383769920937332e-01))
    t2 = z * (6.666666666666735130e-01 + w * (2.857142874366239149e-01
                                              + w * (1.818357216161805012e-01 + w * 1.479819860511658591e-01)))
    r = t2 + t1
    if (high - 0x6147a) | (0x6b851 - high) > 0:
        half = 0.5 * f * f
        return f - (half - s * (half + r)) if k == 0 else k_high - ((half - (s * (half + r) + k_low)) - f)
    return f - s * (f - r) if k == 0 else k_high - ((s * (f - r) - k_low) - f)


class SearchRandom(JavaRandom):
    """The rest of java.util.Random: nextDouble, and the polar nextGaussian with its cached second value."""
    def __init__(self, value):
        super().__init__(value)
        self.spare = None

    def uniform(self):
        first = (self.state * 0x5DEECE66D + 11) & 0xffffffffffff
        self.state = (first * 0x5DEECE66D + 11) & 0xffffffffffff
        return ((first >> 22 << 27) + (self.state >> 21)) * 2.0 ** -53

    def gaussian(self):
        if self.spare is not None:
            value, self.spare = self.spare, None
            return value
        while True:
            v1, v2 = 2 * self.uniform() - 1, 2 * self.uniform() - 1
            s = v1 * v1 + v2 * v2
            if 0 < s < 1:
                break
        multiplier = math.sqrt(-2 * java_log(s) / s)
        self.spare = v2 * multiplier
        return v1 * multiplier


class Placements:
    """The engine's repair and objective in its own floating-point order."""
    def __init__(self, inputs, objective, idle_hosts=False):
        self.inputs, self.objective, self.idle_hosts = inputs, objective, idle_hosts
        self.hosts = inputs['hosts']
        self.vms = [(vm['pes'], vm['pes'] * vm['mipsPerPe'], vm['ramMiB'], vm['bwMbps'], vm['storageMiB'], vm['mipsPerPe'])
                    for vm in inputs['vms']]
        # The per-PE speed is a limit rather than a reservation, so it is compared but never consumed.
        self.capacity = [(host['pes'], host['pes'] * host['mipsPerPe'], host['ramMiB'], host['bwMbps'], host['storageMiB'],
                          host['mipsPerPe']) for host in self.hosts]
        self.normalizer = float(sum(host['maxW'] for host in self.hosts))
        self.by_power = objective['kind'] == 'power'
        self.weights = objective['weights']['power'], objective['weights']['utilization']
        self.watts = {}

    def _added_watts(self, mips):
        """Added power of one VM size on every host, as (host already used, host still empty)."""
        if mips not in self.watts:
            added = [(host['maxW'] - host['idleW']) * (float(mips) / float(capacity[1]))
                     for host, capacity in zip(self.hosts, self.capacity)]
            # With idle_hosts an empty host already draws its idle power, so opening it adds none.
            self.watts[mips] = [(0 + watts, (0 if self.idle_hosts else host['idleW']) + watts) for host, watts in zip(self.hosts, added)]
        return self.watts[mips]

    def _cheapest(self, choices, mips, free):
        watts, selected, least = self._added_watts(mips), None, math.inf
        for host in choices:
            total = self.capacity[host][1]
            reserved = total - free[host][1]
            cost = watts[host][reserved == 0]
            if not self.by_power:
                cost = self.weights[0] * (cost / self.normalizer) + self.weights[1] * (float(reserved + mips) / float(total))
            if cost < least:
                selected, least = host, cost
        return selected

    def place(self, low, high, choose=None):
        """Host per VM, or None. choose(count) replaces the cheapest-host fallback by an index into the feasible hosts."""
        count = len(self.capacity)
        free = [list(capacity) for capacity in self.capacity]
        plan = []
        for (pes, mips, ram, bandwidth, storage, speed), lowest, highest in zip(self.vms, low, high):
            host = wanted_host(lowest, highest, count)
            left = free[host]
            if not (pes <= left[0] and mips <= left[1] and ram <= left[2] and bandwidth <= left[3] and storage <= left[4]
                    and speed <= left[5]):
                choices = [index for index, (a, b, c, d, e, f) in enumerate(free)
                           if ram <= c and pes <= a and mips <= b and bandwidth <= d and storage <= e and speed <= f]
                if not choices:
                    return None
                host = choices[choose(len(choices))] if choose else self._cheapest(choices, mips, free)
                left = free[host]
            left[0] -= pes
            left[1] -= mips
            left[2] -= ram
            left[3] -= bandwidth
            left[4] -= storage
            plan.append(host)
        return plan

    def score(self, plan):
        """(power, reserved peak, normalized power, objective) of a feasible plan."""
        reserved = [0] * len(self.capacity)
        for vm, host in zip(self.vms, plan):
            reserved[host] += vm[1]
        power = peak = 0.0
        for host, capacity, mips in zip(self.hosts, self.capacity, reserved):
            if mips or self.idle_hosts:
                fraction = float(mips) / float(capacity[1])
                peak = max(peak, fraction)
                power += host['idleW'] + (host['maxW'] - host['idleW']) * fraction
        normalized = power / self.normalizer
        return power, peak, normalized, self.weights[0] * normalized + self.weights[1] * peak

    def rule_starts(self):
        """RuleStartHO's first members as genes; None where a rule places nothing or repeats an earlier rule."""
        plans = []
        for rule in CONSTRUCTIVE:
            plan = constructive_placement(rule, self.inputs, self.objective, self.idle_hosts)
            plans.append(None if plan in plans else plan)
        return [plan and [(host + 0.5) / len(self.hosts) for host in plan] for plan in plans]


def wanted_host(low, high, count):
    """The host a gene asks for before repair."""
    host = min(count - 1, math.floor(low * count))
    if low != high and host != min(count - 1, math.floor(high * count)):
        raise Inconclusive('last-bit differences between Java platforms may change a host')
    return host


class Candidate:
    """Genes with the range other Java platforms may hold; low and high are genes itself when that range is one value."""
    __slots__ = 'genes', 'low', 'high', 'plan', 'score', 'creation', 'wanted'

    def __init__(self, genes, low, high, plan, score, creation, wanted=None):
        self.genes, self.low, self.high, self.plan, self.score, self.creation = genes, low, high, plan, score, creation
        self.wanted = wanted  # The requested hosts, known only in a search that avoids repeats.

    @property
    def objective(self):
        return math.inf if self.score is None else self.score[3]

    @property
    def power(self):
        return math.inf if self.score is None else self.score[0]


def before(a, b):
    """The engine's total order: objective, power, genes in order, then the earlier candidate."""
    first, second = (a.objective, a.power), (b.objective, b.power)
    if first != second:
        return first < second
    for a_low, a_high, b_low, b_high in zip(a.low, a.high, b.low, b.high):
        if a_high < b_low:
            return True
        if b_high < a_low:
            return False
        if not a_low == a_high == b_low == b_high:
            raise Inconclusive('last-bit differences between Java platforms may reorder two tied candidates')
    return a.creation < b.creation


def best_of(candidates):
    best = candidates[0]
    for candidate in candidates[1:]:
        if before(candidate, best):
            best = candidate
    return best


def _around(value):
    """The range Java may return for a library function this Python evaluated as value."""
    margin = ULPS * math.ulp(value)
    return value - margin, value + margin


def _clamped(genes):
    return [0.0 if gene <= 0.0 else 1.0 if gene >= 1.0 else gene for gene in genes]


def _levy_scale():
    """0.05 * sigma (Eq14, beta 1.5) and its range; Gamma(1.25) is the engine's rounded constant."""
    def scale(sine, root, power):
        base = (3 * math.sqrt(math.pi) / 4) * sine / (0.9064024770554771 * 1.5 * root)
        return 0.05 * power(base ** (2.0 / 3))
    sine, root = math.sin(3 * math.pi / 4), 2 ** 0.25
    return (scale(sine, root, lambda value: value),
            scale(_around(sine)[0], _around(root)[1], lambda value: _around(value)[0]),
            scale(_around(sine)[1], _around(root)[0], lambda value: _around(value)[1]))


LEVY_SCALE = _levy_scale()


def defense(predator, incumbent, gaussians, f, c, d, g, noise=None):
    """Eq12-14 for one member as (genes, low, high). noise is None when the predator is better."""
    cosine = math.cos(2 * math.pi * g)
    lowest, highest = _around(cosine)
    divisor, low_divisor, high_divisor = c - d * cosine, c - d * highest, c - d * lowest
    if low_divisor <= 0 <= high_divisor:
        # The engine divides by whatever its cosine leaves, so sign and finiteness are open here.
        raise Inconclusive('last-bit differences between Java platforms may flip a divisor near zero')
    factor, low_factor, high_factor = f / divisor, f / high_divisor, f / low_divisor
    genes, low, high = [], [], []

    def reciprocal(old, position):
        distance = abs(predator[position] - old)
        return 1 / ((distance if noise is None else 2 * distance + noise[position]) or 2.0 ** -1022)

    for j, ((z1, z2), hunter) in enumerate(zip(gaussians, predator)):
        root = abs(z2) ** (2.0 / 3)
        thin, thick = _around(root)
        jump = LEVY_SCALE[0] * z1 / root
        jumps = ((LEVY_SCALE[1] * z1 / thick, LEVY_SCALE[2] * z1 / thin) if z1 >= 0 else
                 (LEVY_SCALE[2] * z1 / thin, LEVY_SCALE[1] * z1 / thick))
        near = far = nominal = reciprocal(incumbent.genes[j], j)
        old_low, old_high = incumbent.low[j], incumbent.high[j]
        if old_low != old_high:
            ends = reciprocal(old_low, j), reciprocal(old_high, j)
            # A range that spans the predator's own gene contains distance zero.
            near, far = min(ends), reciprocal(hunter, j) if old_low <= hunter <= old_high else max(ends)
        products = low_factor * near, low_factor * far, high_factor * near, high_factor * far
        genes.append(jump * hunter + factor * nominal)
        low.append(jumps[0] * hunter + min(products))
        high.append(jumps[1] * hunter + max(products))
    return genes, low, high


class Search:
    """One bounded search: evaluates, accepts and reports candidates in the engine's order."""
    def __init__(self, algorithm, population, iterations, size, draws, placements, sink, seen, ranges):
        self.population, self.iterations, self.size = population, iterations, size
        self.draws, self.placements, self.sink, self.seen, self.ranges = draws, placements, sink, seen, ranges
        self.budget = population + 3 * population * iterations
        self.evaluations = 0
        self.choose = draws.integer if algorithm == 'RandomRepair' else None
        self.members = None  # Current members whose requests must not be repeated; None allows repeats.
        # Placements may read genes in their own way; otherwise every host has an equal part of 0..1.
        self.wanted_gene = getattr(placements, 'wanted', None) or (
            lambda low, high: wanted_host(low, high, len(placements.hosts)))

    def uniform(self):
        draw = self.draws.uniform
        return [draw() for _ in range(self.size)]

    def evaluate(self, genes, iteration, stage, member, dominant=-1, incumbent=None, eligible=True):
        """genes is a list, or (genes, low, high) when a platform may hold other values. Mirrors Search.evaluate."""
        if isinstance(genes, tuple) and not self.ranges:
            genes = genes[0]
        genes, low, high = genes if isinstance(genes, tuple) else (genes, genes, genes)
        plan = score = wanted = None
        # A gene that is not finite on every platform rejects the candidate on every platform.
        finite = all(map(math.isfinite, genes)) if low is genes else not any(
            smallest == largest and not math.isfinite(smallest) for smallest, largest in zip(low, high))
        if finite:
            if low is not genes and not (all(map(math.isfinite, low)) and all(map(math.isfinite, high))):
                raise Inconclusive('last-bit differences between Java platforms may overflow a gene')
            exact, genes = low is genes, _clamped(genes)
            low, high = (genes, genes) if exact else (_clamped(low), _clamped(high))
            if self.members is not None:
                wanted = self.avoid_repeat(genes, low, high)
            if low == high:
                low = high = genes
            plan = self.placements.place(low, high, self.choose)
            if plan is not None:
                score = self.placements.score(plan)
        candidate = Candidate(genes, low, high, plan, score, self.evaluations, wanted)
        self.evaluations += 1
        accepted = eligible and (incumbent is None or candidate.objective < incumbent.objective)
        self.sink(self.evaluations, iteration, stage, member, dominant, candidate, finite, accepted)
        return candidate

    def update(self, genes, iteration, stage, member, dominant, incumbent):
        candidate = self.evaluate(genes, iteration, stage, member, dominant, incumbent)
        return candidate if candidate.objective < incumbent.objective else incumbent

    def initial(self, starts=()):
        """The first population; a member with an entry in starts begins there instead of at random."""
        return [self.evaluate((starts[member] if member < len(starts) else None) or self.uniform(), 0, 'INITIAL', member)
                for member in range(self.population)]

    def wanted(self, low, high):
        return list(map(self.wanted_gene, low, high))

    def avoid_repeat(self, genes, low, high):
        """Redraw one VM's host at a time, in place, while a current member asks for the same hosts; return the request."""
        wanted = self.wanted(low, high)
        for _ in range(REPEAT_REDRAWS):
            if not any(member.wanted == wanted for member in self.members):
                break
            self.seen('repeat')
            vm = self.draws.integer(self.size)
            genes[vm] = low[vm] = high[vm] = self.draws.uniform()
            wanted[vm] = self.wanted_gene(genes[vm], genes[vm])
        return wanted


def _independent(search):
    incumbent = Candidate([], [], [], None, None, -1)
    while search.evaluations < search.budget:
        incumbent = search.update(search.uniform(), 0, 'RANDOM', search.evaluations, -1, incumbent)
    return incumbent


def _genetic(search):
    draws, n, size = search.draws, search.population, search.size
    population, generation = search.initial(), 0

    def tournament():
        return best_of([population[draws.integer(len(population))] for _ in range(3)]).genes[:]

    while search.evaluations < search.budget:
        generation += 1
        children = [best_of(population)]
        while len(children) < n and search.evaluations < search.budget:
            a, b = tournament(), tournament()
            if draws.uniform() < 0.8 and size > 1:
                cut = 1 + draws.integer(size - 1)
                a[cut:], b[cut:] = b[cut:], a[cut:]
            for child in (a, b):
                if len(children) == n or search.evaluations == search.budget:
                    break
                child = [draws.uniform() if draws.uniform() < 1.0 / size else gene for gene in child]
                children.append(search.evaluate(child, generation, 'CHILD', len(children)))
        population = children
    return best_of(population)


def _toward(x, step, target, scale, origin):
    """x + step * (target - scale * origin) per gene, where each operand is (genes, low, high)."""
    genes = [v + h * (p - scale * q) for v, h, p, q in zip(x[0], step, target[0], origin[0])]
    if all(low is values for values, low, _ in (x, target, origin)):
        return genes
    low, high = [], []
    for v_low, v_high, h, p_low, p_high, q_low, q_high in zip(x[1], x[2], step, target[1], target[2], origin[1], origin[2]):
        ends = h * (p_low - scale * q_high), h * (p_high - scale * q_low)
        low.append(v_low + min(ends))
        high.append(v_high + max(ends))
    return genes, low, high


def _mean(members):
    def average(rows):
        totals = [0.0] * len(rows[0])
        for row in rows:  # sum() would compensate; the engine adds in this order.
            totals = [total + gene for total, gene in zip(totals, row)]
        return [total / len(rows) for total in totals]
    genes = average([member.genes for member in members])
    if all(member.low is member.genes for member in members):
        return genes, genes, genes
    return genes, average([member.low for member in members]), average([member.high for member in members])


def _hippopotamus(search, starts=None):
    """HO; with starts (genes, or None for a random member) it is RuleStartHO, which begins there and avoids repeating a current member's request."""
    draws, n, size = search.draws, search.population, search.size
    integer, uniform = draws.integer, draws.uniform
    population = search.initial(starts or ())
    if starts is not None:
        for member in population:
            member.wanted = search.wanted(member.low, member.high)
        search.members = population  # The live list: later acceptances replace its entries.
    for t in range(1, search.iterations + 1):
        dominant = best_of(population)
        leader, best = dominant.creation, (dominant.genes, dominant.low, dominant.high)
        warmth = math.exp(-float(t) / search.iterations)
        if _around(warmth)[0] <= 0.6 <= _around(warmth)[1]:
            raise Inconclusive('last-bit differences between Java platforms may change the exploration branch')
        for i in range(n // 2):
            old = population[i]
            x = old.genes, old.low, old.high
            i1, i2, rho1, rho2 = 1 + integer(2), 1 + integer(2), integer(2), integer(2)
            count, indices = 1 + integer(n), list(range(n))
            for k in range(count):
                chosen = k + integer(n - k)
                indices[k], indices[chosen] = indices[chosen], indices[k]
            mean = _mean([population[k] for k in indices[:count]])
            r1, r2, r3, r4, r5 = search.uniform(), search.uniform(), search.uniform(), search.uniform(), uniform()
            steps = (lambda: [i2 * r + 1 - rho1 for r in r1], lambda: [2 * r - 1 for r in r2], lambda: r3,
                     lambda: [i1 * r + 1 - rho2 for r in r4], lambda: [r5] * size)
            first, second, y1 = integer(5), integer(5), uniform()
            search.seen(('h', first))
            search.seen(('h', second))
            male = _toward(x, [y1] * size, best, i1, x)
            if warmth > 0.6:
                search.seen('warm')
                female = _toward(x, steps[first](), best, i2, mean)
            elif uniform() > 0.5:
                search.seen('cool-near')
                female = _toward(x, steps[second](), mean, 1, best)
            else:
                search.seen('cool-restart')
                female = [uniform()] * size
            after = search.update(male, t, 'RIVER_MALE', i, leader, old)
            population[i] = search.update(female, t, 'RIVER_FEMALE', i, leader, after)
        for i in range(n // 2, n):
            old = population[i]
            predator = search.evaluate(search.uniform(), t, 'PREDATOR', i, leader, eligible=False)
            f, c, d, g = 2 + 2 * uniform(), 1 + 0.5 * uniform(), 2 + uniform(), 2 * uniform() - 1
            gaussians = []
            for _ in range(size):
                z1, z2 = draws.gaussian(), draws.gaussian()
                while z2 == 0:
                    search.seen('gaussian-redraw')
                    z2 = draws.gaussian()
                gaussians.append((z1, z2))
            close = (predator.power < old.power if search.placements.by_power else predator.objective < old.objective)
            search.seen(('predator-better', close))
            genes = defense(predator.genes, old, gaussians, f, c, d, g, None if close else search.uniform())
            population[i] = search.update(genes, t, 'DEFENSE', i, leader, old)
        for i in range(n):
            old = population[i]
            vector, gaussian, scalar = search.uniform(), draws.gaussian(), uniform()
            choice, r10 = integer(3), uniform()
            search.seen(('escape', choice))
            direction = [2 * r - 1 for r in vector] if choice == 0 else [gaussian if choice == 1 else scalar] * size
            moves = [r10 * s / t for s in direction]
            genes = [v + move for v, move in zip(old.genes, moves)]
            if old.low is not old.genes:
                genes = (genes, [v + move for v, move in zip(old.low, moves)], [v + move for v, move in zip(old.high, moves)])
            population[i] = search.update(genes, t, 'ESCAPE', i, leader, old)
    return best_of(population)


SEARCHES = {'HO': _hippopotamus, 'GA': _genetic, 'RandomSearch': _independent, 'RandomRepair': _independent,
            'RuleStartHO': lambda search: _hippopotamus(search, search.placements.rule_starts())}


def run(algorithm, population, iterations, size, draws, placements, sink, seen=lambda branch: None, ranges=True):
    """Best candidate of one search, whose plan is None without a placement.

    sink receives every evaluation in order; seen receives the name of every branch taken, for coverage checks.
    Without ranges HO follows this Python's own pow, sin, cos and exp, right or wrong, and stops only when a branch or divisor is in doubt.
    """
    search = Search(algorithm, population, iterations, size, draws, placements, sink, seen, ranges)
    best = SEARCHES[algorithm](search)
    if search.evaluations != search.budget:
        raise ValueError(f'{algorithm} replay spent {search.evaluations} of {search.budget} evaluations')
    return best


def steps(resolved):
    """Rough upper bound on the replay's work, in host checks plus the bookkeeping around them."""
    plan = planned_work(resolved)
    searches = resolved['replications'] * sum(algorithm in SEARCH_ALGORITHMS for algorithm in resolved['algorithms'])
    hosts = sum(host_class['count'] for host_class in resolved['hosts'])
    return searches * plan['evaluation_budget'] * (vm_count(resolved) + 4) * (hosts + 30)


class _Recorded:
    """Compares one search's recorded rows with the replayed evaluations as they are produced."""
    def __init__(self, case, rows):
        self.name, self.rows = f'{case["algorithm"]} in replication {case["replication"]}', rows
        self.evaluation, self.best = 0, (None, None)

    def __call__(self, evaluation, iteration, stage, member, dominant, candidate, finite, accepted):
        row = next(self.rows, {})
        self.evaluation = evaluation
        power, peak, normalized, objective = candidate.score or (None,) * 4
        if accepted and candidate.score is not None:
            best_objective, best_power = self.best
            self.best = (objective if best_objective is None else min(best_objective, objective),
                         power if best_power is None else min(best_power, power))
        expected = {'evaluation': evaluation, 'iteration': iteration, 'stage': stage, 'candidate_index': member,
                    'feasible': candidate.plan is not None, 'objective_score': objective, 'predicted_power_w': power,
                    'predicted_reserved_peak_utilization': peak, 'normalized_power': normalized,
                    'normalized_utilization': peak, 'accepted': accepted, 'best_objective_score': self.best[0],
                    'best_power_w': self.best[1]}
        for field, value in expected.items():
            text = row.get(field)
            if value is None:
                same = text == ''
            elif isinstance(value, bool):
                same = text == str(value).lower()
            else:
                same = bool(text) and (float(text) if isinstance(value, float) else text) == (
                    value if isinstance(value, float) else str(value))
            require(same, f'{self.name} evaluation {evaluation} was not produced by its recorded seed: '
                          f'{field} is {text!r}, the replay gives {value}')


def replay_run(directory, resolved, force=False):
    """Replay every search of a run whose consistency is already validated; return one line saying what was replayed.

    Raises ValueError for any recorded evaluation or placement the recorded seed does not produce.
    """
    names = [algorithm for algorithm in resolved['algorithms'] if algorithm in SEARCH_ALGORITHMS]
    if not names:
        return 'CHECKED: this run contains no search to replay'
    needed = steps(resolved)
    if needed > STEP_LIMIT and not force:
        return (f'CHECKED, NOT REPLAYED: replaying needs up to {needed:,} steps, above the limit of {STEP_LIMIT:,}; '
                'validate with --replay to replay it anyway')
    optimizer, budget = resolved['optimizer'], planned_work(resolved)['evaluation_budget']
    size = vm_count(resolved)
    searches, open_cases = 0, []
    raw = Path(directory) / 'raw'
    with (raw / 'cases.csv').open(encoding='utf-8', newline='') as cases, \
            (raw / 'placements.csv').open(encoding='utf-8', newline='') as placed, \
            (raw / 'evaluations.csv').open(encoding='utf-8', newline='') as evaluations:
        placed, evaluations = csv.DictReader(placed), csv.DictReader(evaluations)
        replication = placements = None
        for case in csv.DictReader(cases):
            final = [int(row['host_id']) for row in islice(placed, size)] if case['status'] == 'RUN_OK' else None
            if case['algorithm'] not in names:
                continue
            if case['replication'] != replication:
                replication = case['replication']
                placements = Placements(generated_spec(resolved, int(replication))['inputs'], resolved['objective'],
                                        unused_idle(resolved))
            recorded = _Recorded(case, evaluations)
            searches += 1
            try:
                if case['algorithm'] not in SEARCHES:
                    raise Inconclusive('no replay exists for this algorithm')
                best = run(case['algorithm'], optimizer['population'], optimizer['iterations'], size,
                           SearchRandom(int(case['optimizer_seed'])), placements, recorded)
                require(best.plan == final, f'{recorded.name} did not end with the placement its recorded seed produces')
            except Inconclusive as reason:
                open_cases.append(f'{recorded.name} from evaluation {recorded.evaluation + 1} ({reason})')
                for _ in islice(evaluations, budget - recorded.evaluation):
                    pass
    if open_cases:
        return (f'CHECKED, NOT FULLY REPLAYED: {searches - len(open_cases)} of {searches} searches replayed exactly; '
                f'left open: {"; ".join(open_cases[:3])}'
                + (f'; and {len(open_cases) - 3} more' if len(open_cases) > 3 else ''))
    return (f'REPLAYED: all {searches} searches ({searches * budget:,} evaluations) and their final placements '
            'match an independent replay from the recorded seeds')
