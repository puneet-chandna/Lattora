# Which planner moves VMs best? A study of six settings

**Short answer: the simple `Drain` rule is hard to beat.** `RuleStartHO`, which starts from the plan of `Drain`, saves about as
much energy as `Drain`. It clearly beats plain `HO` in five of six settings. In the largest setting, the searches that do not
start from `Drain` save only half as much.

## What was compared

Each setting is a change of the preset [`day-planners`](../EXPERIMENTS.md#dynamic-workloads) (12 equal servers, 160 VMs, one day,
searches with population 30 and 40 iterations), with 60 generated days:

| Setting | Change |
| --- | --- |
| `base` | none |
| `small-4` | 4 servers, 60 VMs |
| `big-40` | 40 servers, 500 VMs |
| `price0` | a move costs nothing in the plan's score |
| `search-small` | population 10, 10 iterations |
| `mixed-hosts` | 6 servers as before and 6 larger ones |

A day counts only if every VM ended the same way under all six planners. That left 343 of 360 days.

## Results

Energy saved against `None`, summed over the days that count:

| Setting | Days | `Drain` | `RuleStartHO` | `RandomSearch` | `HO` | `GA` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `small-4` | 60 | 7.36 % | 7.53 % | 7.69 % | 7.33 % | 7.27 % |
| `base` | 59 | 4.39 % | 4.51 % | 4.17 % | 3.59 % | 3.54 % |
| `price0` | 57 | 4.37 % | 4.38 % | 4.05 % | 3.85 % | 3.74 % |
| `search-small` | 57 | 4.64 % | 4.68 % | 3.35 % | 2.87 % | 2.95 % |
| `mixed-hosts` | 57 | 4.20 % | 4.20 % | 3.87 % | 3.33 % | 3.25 % |
| `big-40` | 53 | 3.77 % | 3.75 % | 1.94 % | 1.82 % | 1.86 % |

How much less energy `RuleStartHO` used, as the mean over the days in percent, with a 95 % bootstrap interval:

| Setting | than `Drain` | than `HO` |
| --- | --- | --- |
| `small-4` | +0.20 [-0.02, +0.44] | +0.19 [-0.13, +0.48] |
| `base` | +0.13 [+0.03, +0.23] | +0.95 [+0.77, +1.14] |
| `price0` | +0.01 [-0.10, +0.12] | +0.54 [+0.40, +0.68] |
| `search-small` | +0.04 [-0.06, +0.13] | +1.86 [+1.66, +2.05] |
| `mixed-hosts` | -0.00 [-0.12, +0.12] | +0.89 [+0.71, +1.07] |
| `big-40` | -0.02 [-0.06, +0.02] | +1.96 [+1.86, +2.07] |

- **`HO` alone is no better than random tries here.** `RandomSearch`, which learns nothing, saved more than `HO` in every setting.
- **More servers make a search without a good start worse.** There are more ways to move, but the number of tries stays the same.

## Limits

- The settings and VMs are invented. This says nothing about a real datacenter.
- The intervals are for one comparison each. They are not corrected for the number of comparisons.
- One seed was used for all days. It was not used while `RuleStartHO` was designed.
- Leaving out days with different outcomes can favour one planner a little. At most 7 of 60 days were left out.

## Repeat it

```sh
python3 docs/dynamic-planners/study.py run target/lattora-2.4.0.jar study
python3 docs/dynamic-planners/study.py analyse study/*.csv
```

This takes about 15 minutes. Two runs, on Windows and on Linux, gave the same energy in every case.
