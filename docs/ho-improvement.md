# Improving the Hippopotamus search for VM placement (issue 38)

## Conclusion

- **Added: `RuleStartHO`** (round 2). It starts from the placements of four simple rules and does not repeat requests.
  Against `HO` on 360 new workloads: -2.55% [-2.97, -2.13] at N10/T4 and -0.78% [-1.00, -0.55] at N20/T20.
- **At N10/T4 most of the gain is the start, not HO.** The start alone gives -2.06%, avoiding repeats alone
  -0.52%. At N20/T20 it is -0.37% and -0.50%.
- **GA with the same start is nearly as good.** The mean lead of 3% over it comes from one family, `held-hetero`. Without that
  family it is -0.48% at N10/T4 and +0.03% at N20/T20. On `held-ram` at N20/T20 that GA wins 53 of
  60. It took 29% to 84% of the time.
- **On identical hosts the search adds almost nothing to the rules.** `RuleStartHO` improved on the best rule in 1 and 2
  of 60 workloads.
- `HO` already beats a plain GA on average. The ten workloads behind this issue were too few to show it.

Negative differences are better. All scores are the configured objective on synthetic static workloads.

## Why HO behaves as it does

Published HO at N10/T4 on 120 tuning workloads per family: small / hetero / hetero-weighted / RAM. "Share of gain" is
the part of all improvement after the first candidate.

| Phase | Accepted % | Share of gain % | Genes at a bound % | Placement already seen % | VMs repaired % |
| --- | --- | --- | --- | --- | --- |
| INITIAL | 100 | 57 / 14 / 19 / 28 | 0 | 0 | 6 / 1 / 1 / 9 |
| RIVER_MALE | 37 / 63 / 63 / 46 | 14 / 25 / 61 / 56 | 30 / 24 / 6 / 15 | 64 / 35 / 12 / 19 | 14 / 31 / 8 / 48 |
| RIVER_FEMALE | 12 / 17 / 9 / 16 | 10 / 14 / 4 / 10 | 25 / 24 / 17 / 23 | 47 / 17 / 9 / 16 | 19 / 34 / 26 / 52 |
| PREDATOR | 0 | 0 | 0 | 1 / 0 / 0 / 0 | 6 / 1 / 1 / 10 |
| DEFENSE | 37 / 40 / 40 / 39 | 17 / 45 / 1 / 4 | 74 / 71 / 77 / 72 | 61 / 43 / 45 / 46 | 34 / 53 / 57 / 70 |
| ESCAPE | 7 / 21 / 34 / 18 | 2 / 3 / 15 / 3 | 31 / 33 / 21 / 30 | 70 / 33 / 9 / 26 | 22 / 46 / 24 / 58 |

- The defence formula alone sends 33% of genes to the first host and 54% to the last. In real runs it is about 33% and 40%.
- This is not simply a fault. Those hosts fill up and the greedy repair packs the rest. With power on mixed hosts, a control that learns
  nothing and asks only for these two hosts came within 10% to 18% of HO; GA was 63% to 151% worse. With the
  weighted objective the control was 20% to 58% worse, so there HO does search.
- Host order matters mainly with the weighted objective: 0.343 as declared, 0.390 shuffled (GA 0.478 to 0.490).
- On small instances the herd collapses: after 20 iterations 24% of members hold different placements, and 92% of ESCAPE
  proposals repeat an earlier one.
- Predators take a sixth of the budget and are never kept. Keeping better ones changed nothing.
- At N30/T40, HO against GA was -20.3% (hetero), -15.7% (hetero-weighted), -1.7% (RAM) and -0.1% (small).

## Round 1: changes to the equations

Each change alone, mean % difference to HO on tuning workloads (30 per family, host order declared and shuffled, both budgets):

| Change | small | hetero | hetero-weighted | RAM | All |
| --- | --- | --- | --- | --- | --- |
| Reflect genes at the bounds | -0.10 | +1.37 | -1.22 | +0.28 | +0.08 |
| Wrap genes at the bounds | -0.16 | +1.77 | +1.34 | +0.17 | +0.78 |
| Defence step limited to the range | -0.16 | +0.29 | +0.44 | -0.07 | +0.13 |
| Defence copies hosts from the predator | -0.26 | +1.38 | +0.66 | -0.05 | +0.43 |
| Keep a predator that is better | -0.17 | 0.00 | +0.10 | 0.00 | -0.02 |
| Write repaired hosts back into the genes | -0.08 | +3.72 | +0.29 | +0.22 | +1.04 |
| River copies hosts instead of blending numbers | -0.03 | +0.58 | +13.22 | +0.34 | +3.53 |
| Escape redraws about one VM | -0.46 | -0.82 | +6.22 | +0.26 | +1.30 |
| Escape redraws a share shrinking as 1/t | -0.51 | -0.01 | +5.97 | +0.01 | +1.36 |
| Escape redraws one VM in one of its three moves | -0.25 | -0.91 | +1.88 | +0.32 | +0.26 |
| No repeat of any earlier placement, 3 redraws (a) | -0.62 | -1.71 | +0.04 | -0.11 | -0.60 |
| Same, 1 redraw (a) | -0.54 | -1.11 | -0.43 | -0.02 | -0.52 |
| No repeat of a member's placement, 1 redraw (a) | -0.41 | -1.12 | -0.33 | +0.03 | -0.46 |
| Same, 3 redraws (a) | -0.66 | -1.28 | -0.41 | -0.07 | -0.61 |
| No repeat of a member's request, 1 redraw | -0.41 | -1.24 | -0.35 | -0.03 | -0.51 |
| **Same, 3 redraws: `DistinctHO`** | -0.66 | -1.42 | -0.68 | +0.04 | -0.68 |
| (b) + mixed escape | -0.69 | -1.22 | +0.80 | +0.08 | -0.26 |
| (b) + keep predator | -0.64 | -1.28 | +0.46 | -0.07 | -0.39 |
| (b) + mixed escape + keep predator | -0.65 | -1.22 | +0.38 | +0.11 | -0.35 |
| (b) + limited defence | -0.65 | -0.40 | +0.45 | -0.08 | -0.17 |

(a) needs extra repairs that the budget does not count. (b) is "no repeat of a member's placement, 3 redraws".

### Protocol 1

**Question.** Does HO that never evaluates a placement request the herd already holds
(`DistinctHO`) find better placements than the published `HO` with the same budget?

**Chosen on tuning data.** Families `tune-small`, `tune-hetero`, `tune-hetero-weighted`,
`tune-ram`, master seeds 3801 to 3804. No held-out workload was used to choose or adjust it.

**Held-out data.** Five families, 60 workloads each, master seeds 738101 to 738105, in
`ho-improvement/study.py`: `held-small` (power), `held-small-weighted` (new hosts, 0.5/0.5),
`held-hetero` (80 VMs, 30 hosts, four new classes, power), `held-hetero-weighted` (64 VMs, 24
hosts, 0.4/0.6), `held-ram` (56 VMs, 14 hosts, tight RAM, power). Only their feasibility was checked
beforehand.

**Budget.** `N + 3NT` evaluations for `HO`, `DistinctHO`, `GA` and `RandomSearch`, at N10/T4 (130)
and N20/T20 (1,220). One evaluation is one repair and one score for each of them.

**Measure.** Per workload, the relative difference in objective score. Mean with a 95% percentile
bootstrap (10,000 samples, seed 38, workloads resampled inside each family), exact wins, ties and
losses, gap to proven optimums, and recorded time.

**Decision rule.** Add `DistinctHO` only if all of these hold:

1. Pooled over the five families, its mean difference to `HO` has a 95% interval entirely below 0
   at both budgets.
2. No single family and budget has a 99.5% interval entirely above 0 against `HO`. The stricter
   level allows for ten comparisons.
3. Pooled against `GA`, no 95% interval lies entirely above 0.

Otherwise no algorithm is added. The run is done once.

### Result 1

300 held-out workloads, `DistinctHO` against `HO`: -0.27% [-0.79, +0.24] at N10/T4 and -0.33% [-0.60, -0.07] at N20/T20. It failed rule 1, so
nothing was added. It was better on both small families, which had not been predicted. `HO` against GA was -17.7% and -11.3%.
`GreedyDecreasing` beat HO in 53 of 60 `held-hetero-weighted` workloads at N10/T4.

## Round 2: start from the simple rules

Tuning, 120 workloads per family, mean % difference to HO over both budgets:

| Start | Avoid repeats | small | hetero | hetero-weighted | RAM | All |
| --- | --- | --- | --- | --- | --- | --- |
| random | yes | -1.12 | -1.44 | +0.37 | +0.00 | -0.55 |
| four rules | no | +0.09 | -0.14 | -5.46 | +0.01 | -1.37 |
| FirstFit, BestFit | yes | -1.11 | -1.41 | -5.24 | -0.03 | -1.95 |
| **four rules** | yes | -1.10 | -1.49 | -4.93 | -0.03 | -1.89 |
| GA, four rules | no | -0.45 | +7.53 | +9.95 | +1.62 | +4.66 |

On 60 workloads per family, starting from `GreedyDecreasing` alone, `Greedy` alone or both did not help HO (+0.43%, +0.28%, +0.33%). The first
four slots were better than the last four (-1.62% against -0.73%) and like the middle ones (-1.38%).

### Protocol 2

SHA-256 of the protocol file `f91868eaaa28bab4556c1ddbd0627aac9ee5bde3d055f4e41ef130ef85136130` and of `study.py` `cff70022e86fcc34cc4daead824780fbfabf0f6cee7156ba5050bead3ce80591`, both recorded
before the run. `study.py` is unchanged since. Its text:

**Why a second round.** Round 1 added nothing. Its held-out table showed that GreedyDecreasing, with
one evaluation, beat HO on `held-hetero-weighted` at N10/T4, so HO ignores what cheap rules
already find. It also showed a gain of `DistinctHO` on both small families that had not been
predicted. Round 1's held-out data suggested both ideas, so they are tested on new seeds.

**Candidate, `RuleStartHO`.** The first four members are the placements of FirstFit, BestFit, Greedy
and GreedyDecreasing, written as genes that decode to exactly that placement. A rule that places
nothing, or repeats an earlier rule's placement, leaves a random member. The rest are random. Later proposals
never repeat a member's request (the rule of `DistinctHO`). Each start member costs one evaluation
of the same `N + 3NT`.

**Chosen on tuning data only** (families and seeds of round 1's tuning): which rules and which slots.
FirstFit and BestFit alone did equally well. All four are used because the result then cannot be worse than any
of the four rules.

**Held-out data.** 60 workloads for each of six families, master seeds 742201 to 742206: the five of round 1 with new
seeds, and `held-identical` (48 VMs, 12 equal hosts, short of CPU, weighted 0.6/0.4), a kind not used before.
Only feasibility was checked. Budgets N10/T4 and N20/T20. All searches get the same evaluations.

**Primary rule.** Add `RuleStartHO` only if both hold:

1. Pooled over the six families, its mean difference to `HO` has a 95% interval below 0 at both budgets.
2. No family and budget has a 99.5% interval above 0 against `HO` (twelve comparisons).

**Controls, reported whatever they show.** `StartGA`: GA with the same four start members. `BestOfFour`: the
best of the four rules, four evaluations. If `StartGA` is as good as or better than `RuleStartHO`, the
documentation says so. `StartHO` (start only) and `DistinctHO` (no repeats only) show which part
gives the gain.

**Secondary, for the lead of round 1.** `DistinctHO` against `HO` on the two small families together, 95% interval at
each budget. It cannot change the primary decision.

Measures and intervals are those of round 1. The run is done once.

### Result 2

60 workloads per row, mean % difference. W/T/L counts better, equal and worse.

| Family | Budget | RuleStartHO vs HO, 95% interval | W/T/L | vs GA with same start | W/T/L | vs best of four rules | Start only vs HO | No repeats only vs HO | HO vs GA |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| held-small | N10/T4 | -1.46 [-2.22, -0.82] | 28/29/3 | -1.99 | 27/27/6 | -19.31 | -0.05 | -1.49 | -1.06 |
| held-small-weighted | N10/T4 | -0.57 [-1.22, +0.06] | 30/6/24 | -0.47 | 26/16/18 | -3.75 | +0.09 | -0.64 | -3.22 |
| held-hetero | N10/T4 | +0.26 [-1.58, +2.13] | 26/7/27 | -15.95 | 58/1/1 | -16.19 | +1.00 | +0.11 | -64.56 |
| held-hetero-weighted | N10/T4 | -8.56 [-9.81, -7.31] | 56/0/4 | +0.32 | 13/28/19 | -0.57 | -8.49 | -1.04 | -11.86 |
| held-ram | N10/T4 | -0.56 [-1.08, -0.11] | 28/12/20 | -0.25 | 29/7/24 | -1.05 | -0.50 | -0.09 | -3.03 |
| held-identical | N10/T4 | -4.44 [-4.75, -4.14] | 60/0/0 | -0.03 | 1/59/0 | -0.03 | -4.41 | +0.05 | -0.10 |
| **All 360** | N10/T4 | **-2.55 [-2.97, -2.13]** | 228/54/78 | -3.06 | 154/138/68 | -6.82 | -2.06 | -0.52 | -13.97 |
| held-small | N20/T20 | -1.04 [-1.42, -0.70] | 32/28/0 | -0.10 | 4/56/0 | -19.82 | -0.48 | -1.00 | +0.77 |
| held-small-weighted | N20/T20 | -0.48 [-0.74, -0.23] | 24/32/4 | -0.55 | 23/35/2 | -4.85 | -0.12 | -0.49 | -0.92 |
| held-hetero | N20/T20 | +0.06 [-0.20, +0.35] | 11/41/8 | -19.16 | 60/0/0 | -20.43 | -0.00 | -0.11 | -54.74 |
| held-hetero-weighted | N20/T20 | +0.29 [-0.87, +1.51] | 27/0/33 | +0.25 | 24/4/32 | -4.09 | +1.83 | -0.72 | -0.46 |
| held-ram | N20/T20 | -0.20 [-0.49, +0.01] | 32/6/22 | +0.53 | 4/3/53 | -1.43 | -0.19 | -0.21 | -1.04 |
| held-identical | N20/T20 | -3.29 [-3.57, -3.01] | 60/0/0 | +0.01 | 1/58/1 | -0.05 | -3.27 | -0.46 | +1.21 |
| **All 360** | N20/T20 | **-0.78 [-1.00, -0.55]** | 186/107/67 | -3.17 | 116/156/88 | -8.44 | -0.37 | -0.50 | -9.20 |

- **Primary rule: passed.** Both pooled intervals are below 0, and no 99.5% interval against HO lies above 0.
- **Secondary: the small-family lead of round 1 is confirmed.** `DistinctHO` against `HO` on the 120 small workloads: -1.07% [-1.50, -0.64]
  at N10/T4 and -0.75% [-0.97, -0.55] at N20/T20.
- At N20/T20 `held-identical` gives most of the gain. Without it `RuleStartHO` against `HO` is -0.27%.

Mean gap to the proven optimum (optimal of 60). No larger workload was proven.

| Family | Budget | HO | RuleStartHO | DistinctHO | GA | GA with same start |
| --- | --- | --- | --- | --- | --- | --- |
| held-small | N10/T4 | 2.22% (23) | 0.64% (41) | 0.63% (39) | 3.82% (16) | 2.97% (26) |
| held-small-weighted | N10/T4 | 1.91% (15) | 1.28% (19) | 1.21% (21) | 5.44% (3) | 1.77% (13) |
| held-small | N20/T20 | 1.09% (27) | 0.01% (59) | 0.06% (58) | 0.36% (56) | 0.11% (55) |
| held-small-weighted | N20/T20 | 0.60% (33) | 0.11% (51) | 0.09% (51) | 1.57% (25) | 0.68% (32) |

## How RuleStartHO departs from the paper

1. The first four members decode to exactly the placements of `FirstFit`, `BestFit`, `Greedy` and `GreedyDecreasing`. A rule that places nothing or
   repeats an earlier rule leaves a random member. Each costs one evaluation; computing a rule is not
   counted but is included in the recorded time.
2. After the first herd, a proposal that wants exactly the hosts a current member wants gets one random VM redrawn, up to three times,
   before repair. About one repeat in a thousand survives.

Equations, phases, acceptance and budget are those of `HO`. Predators are still never kept.

## Limits

- Six synthetic families with static demand. The four rules were not chosen on their own merit but because all of them cost
  four evaluations and the result then cannot be worse than any of them.
- The GA is simple and untuned. Times come from a shared machine and include writing the trace.

## Reproduce

`study.patch` adds the study-only arms `DistinctHO`, `StartHO` and `StartGA`. Use round `1` instead of `2` for the first test.

```sh
git apply docs/ho-improvement/study.patch && ./mvnw -DskipTests package
mkdir -p results/study && python3 docs/ho-improvement/study.py configs 2 results/study
for f in results/study/*x*.json; do
  run="results/study/$(basename "$f" .json)"
  java -jar target/lattora-2.1.0.jar --profile scenario --config "$f" --output-dir "$run"
  python3 docs/ho-improvement/study.py reduce "$run"/scenario-* "$run.reduced" && rm -r "$run"
done
python3 docs/ho-improvement/study.py analyse 2 results/study/*.reduced
git apply -R docs/ho-improvement/study.patch
```

Tuning used a throwaway prototype whose HO and GA were checked against the engine on every run, and whose chosen variant matched the engine's in every
compared run. It is not part of the repository.
