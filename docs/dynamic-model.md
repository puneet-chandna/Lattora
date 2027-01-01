# Dynamic workloads: the model

Status: **approved on 29 December 2026 for issue #13.** Steps 1 to 4 of the [plan](#12-implementation-plan) work:
arrivals, energy, waiting, moves and all six re-planners. `lattora run --profile dynamic` runs them, and `lattora report`
makes a report from a finished run. [The user guide](../EXPERIMENTS.md#dynamic-workloads) shows how to use it, and
[the format document](dynamic-format.md) has the exact rules and files.
[Section 13](#13-decisions) lists the five decisions.

## 1. What it is for

For each workload, static runs give every rule the same fixed set of VMs: all VMs start together,
nothing moves, and nobody ever waits. SLA violations are zero by construction.

**The question for the dynamic model:** *VMs come and go. How much energy does moving
running VMs save, and what does it cost in delay?*

| It could answer, for a given trace and hosts | It could not answer |
| --- | --- |
| How much migration is worth it, and when it starts to cost more than it saves | What a real datacenter would save in money or kWh |
| How a placement rule behaves as gaps open up over time | How applications respond (latency, page loads) |
| Whether HO or GA re-planning beats a simple "empty the least used host" rule | Which algorithm is best in general |
| How the answer changes if empty servers stay on or need time to boot | Effects of network topology, storage, cooling or hardware failures |
| How many VMs wait, are refused or finish late on N hosts | How many servers to buy, until #14 calibrates the model with measured data |

**Smallest useful version:** VMs arrive, run a fixed amount of work and leave. Hosts can
switch off. One simple rule places new VMs. At fixed intervals a planner may move VMs.

**Left out:** CPU overcommit, CPU demand that changes over time, network topology, shared
storage limits, host failures, random migration failures, VM priorities and resizing.

**Boundaries:** frozen profiles and static `scenario` runs do not change. #34 covers listed
VMs and #35 idle power in static runs, #14 measured hardware and real traces, #20 tuning.

## 2. CloudSim Plus or our own event loop

**Recommendation: a small event loop of our own for dynamic runs.** Static runs stay on
CloudSim Plus. I read the 8.5.7 sources and ran a small throwaway probe against it.

| Need | CloudSim Plus 8.5.7 | Good enough? |
| --- | --- | --- |
| Arrivals, departures | Submission delay and VM lifetime | Yes |
| Migration time | VM RAM / (50% of target bandwidth), by default | Yes, for one move |
| Several moves at once | Each gets the full rate. Two moves to one host both took 16 s | No |
| Double reservation | Reserved on both hosts during the move. **Afterwards the target stays charged twice:** a 1000 MB, 1-core VM left 2000 MB and 2 cores in use | No |
| CPU cost of moving | VM runs at 90%. The target showed 0 extra CPU in the probe | Partly |
| Order at one instant | Time, then internal tag number, then creation order | Not a rule we chose |
| Exact time | Work is cut to whole MI and events have a minimum gap. The probe finished at 101.735 s, exact is 101.725 s | No |

The double charge comes from `HostAbstract.removeMigratingInVm`, which releases nothing
before the VM is allocated again. [Upstream issue 502](https://github.com/cloudsimplus/cloudsimplus/issues/502)
reports the same symptom; it is closed, but 8.5.7 still behaves this way. Static runs never
migrate, so they are not affected.

Our loop needs nine steps (section 5) and whole numbers, so Python can check it exactly.
CloudSim Plus stays as a cross-check for runs without moves or boots.

## 3. Entities, units and the trace

Time is a whole number of **milliseconds** from 0. Inputs, event times and energy totals are integers.

| Entity | Fields |
| --- | --- |
| Host | As today, plus `migration_mib_per_s`, `boot_ms` (0 = at once), `boot_w`. State: `OFF`, `BOOTING`, `ON` |
| VM | `arrival_ms`, `run_ms` (time needed at full speed) and the five reserved resources |
| Move | VM, source, target, planned, start and end time, result |

A VM uses all of its reserved CPU while it runs, as in the static model. It leaves when
its work is done. So each policy is given the same work, and delay shows up as time.

**Trace file.** UTF-8 CSV, LF line ends, whole numbers, sorted by arrival, IDs from 0:

```csv
vm_id,arrival_ms,run_ms,pes,mips_per_pe,ram_mib,bw_mbps,storage_mib
0,0,40000,3,1000,1024,100,1000
```

- **Your own trace:** you supply this file. A bad row stops the run before it starts and
  names the row and field. A VM too big for every empty host is a bad row.
- **Generated trace:** the configuration gives ranges or lists for the gap between
  arrivals, `run_ms` and the resources. The engine writes the file, then reads it back,
  so both kinds use the same path. Whole-number draws keep Java and Python identical.
  The gaps are not a Poisson process; supply your own trace if you need one.
- **Seeds:** the existing SHA-256 seed rule with a new phase name, `dynamic`. Separate
  streams cover VM sizes, timing, and each algorithm's re-planning round.
- **Hashes:** SHA-256 of the configuration in `run.json`, and of the exact trace bytes on every case row.

The public [Azure packing trace](https://github.com/Azure/AzurePublicDataset/blob/master/AzureTracesForPacking2020.md)
(CC-BY) has VM start and end times, but its sizes are fractions of a machine. Converting it
needs hardware assumptions. The example [`recorded-cloud`](recorded-cloud.md) does that with a small part of it.

## 4. Energy

| Host state | Power |
| --- | --- |
| `OFF` | 0 W |
| `BOOTING` | `boot_w` for `boot_ms` |
| `ON` | `idle_w + (max_w - idle_w) * busy CPU / total CPU` |

`unused_hosts` must be set, with no default:

- `off`: hosts start off and switch off the moment nothing is reserved on them. Placing a
  VM on one boots it, and the VM waits. Switching off is instant and free. Each boot is counted.
- `idle`: every host is on for the whole run and never boots.

This choice can decide the result. Even an efficient server
[used about half its full power when idle](https://static.googleusercontent.com/media/research.google.com/en//pubs/archive/33387.pdf)
in 2007. With `idle` and identical hosts, packing VMs together **cannot** lower predicted power.

The engine adds up time on, time booting and busy CPU per host, then calculates energy once
at the end in whole millijoules.

## 5. What happens, in order

Between events nothing changes, so energy and work are added up for the gap first. Then
everything due at the same instant runs in this order. Ties inside a step go to the lower
ID, except where stated.

1. **Finish.** VMs with no work left leave and free their space. If one was moving, the move is `ABORTED`.
2. **Moves end.** The VM now runs on the target; the source space is freed. *At the horizon, stop here.*
3. **Boots end.** The host is on and its VMs start.
4. **Arrivals** join the waiting list.
5. **Place** waiting VMs in arrival order. A small VM may pass a bigger one that does not fit.
6. **Give up.** VMs that have waited `max_wait_ms` are `REJECTED`. They got a last try in step 5.
7. **Re-plan**, if this is a planned time.
8. **Start moves** in plan order.
9. **Switch off** empty hosts, when `unused_hosts` is `off`.

So a leaving VM makes room for one arriving at the same instant, and new VMs take space
before moves do. Finish times round up to the next millisecond.

## 6. Who decides what

| Role | When | Choices | May decide |
| --- | --- | --- | --- |
| Arrival rule | Step 5 | `FirstFit`, `BestFit`, `Greedy` | The host for one new VM. Hosts that are off are allowed |
| Re-planner | Every `replan_every_ms` | `None`, `Drain`, `HO`, `GA`, `RandomSearch`, `RuleStartHO` | Which running VMs move, and to which host that is already on |

HO and GA only re-plan. For one arriving VM there are only H choices, which a simple rule
can check completely, so a population search adds nothing. All compared re-planners share
one arrival rule, so the difference comes from the moves.

**What they can see:** hosts, reservations, and where VMs are now. **Not** future arrivals
or how long a VM will still run. A real operator does not know these either.

**Score, lower is better:**

```text
score (J) = predicted watts after the moves * replan_every_s
          + move_price_j_per_gib * GiB of RAM moved
```

`move_price_j_per_gib` is the knob for "how much migration is worth it": 0 moves for any
gain, a high price never moves. It only guides the planner and is never added to measured
energy. "Move nothing" is always scored first, and a plan must be strictly better to win.

- **`Drain`** visits hosts from least to most used CPU. It tries to empty each one completely,
  VM by VM in ID order, into the hosts that add the least power, and keeps the step only if
  the score improves. A host that received a VM in this plan is not emptied, and an emptied
  host receives none.
- **`HO`, `GA`, `RandomSearch`** use one number from 0 to 1 per running VM. Below 0.5 means
  stay; the rest maps to a host. A move that does not fit becomes "stay".
- **`RuleStartHO`** is `HO` that starts from the plan of `Drain`. When a proposal asks for the same as
  a current member, it changes the choice of one VM at random, up to three times. In each round its
  plan is at least as good as that of `Drain`. Added on 30 December 2026 with the owner's agreement.

Every planned move must fit while all current reservations are still held, so two full hosts
cannot swap VMs. VMs already moving stay fixed. `max_moves_per_round` limits every planner.

**Budgets:** each search gets exactly `N + 3NT` evaluations per round plus one for "move
nothing". `Drain` uses at most one per host plus one. The run records rounds and totals.

**Decision time** is real time, measured separately and written to its own file. In the
simulation a decision takes no time. The report warns if a real decision took longer than
the re-planning interval.

## 7. Migration

| Topic | Rule |
| --- | --- |
| Duration | `RAM / slower of the two hosts' migration_mib_per_s`, rounded up to 1 ms |
| Bandwidth | A separate migration link. Each host takes part in one move at a time; others wait their turn |
| Space | All five resources are reserved on **both** hosts until the move ends |
| Disruption | The VM runs at 90% speed during the move (`migration_slowdown`, default 10%) |
| Energy | The source spends the lost 10% on copying, the target spends another 10%, and both hosts stay on |

The duration and the 10% default (which includes the short pause) follow
[Beloglazov and Buyya (2012)](https://doi.org/10.1002/cpe.1867). Their 10% comes from
[tests with web applications](https://arxiv.org/abs/1109.4974); other workloads may differ.
Real tools [copy changed memory again](https://www.usenix.org/legacy/event/nsdi05/tech/full_papers/clark/clark_html/).
This model copies once; a lower link speed can imitate that.

| Result | Meaning |
| --- | --- |
| `DONE` | The VM runs on the target |
| `REJECTED` | At its turn the target was full or off. The VM stays and there is no retry until the next plan |
| `ABORTED` | The VM finished during the copy; both reservations are freed |
| `DROPPED` | Never started: the VM had left, a new plan replaced this one, or the run ended |
| `CUT` | Still copying at the horizon |

## 8. Contention, slowdown and SLA

**No overcommit in the first version.** Running VMs never slow each other down.
Contention is for space (VMs wait) and for migration links (moves wait). Changing demand
and overcommit should come together later; alone, changing demand only changes energy.

```text
slowdown = (finish - arrival) / run_ms        violation: slowdown > 1.10
```

Slowdown can exceed 1 by waiting for space, waiting for a boot, or migration. The 1.10 limit
is the one used today.

**At the horizon** the clock stops for everyone, and energy covers exactly 0 to the horizon.

| VM | How it counts |
| --- | --- |
| Finished | Its slowdown |
| `REJECTED` | A violation, with no slowdown value |
| `UNFINISHED` (running or waiting) | Slowdown is *at least* `(horizon - arrival) / run_ms`. Above 1.10 it is a violation, otherwise **undecided** |

SLA is a range: `violations / all VMs` up to `(violations + undecided) / all VMs`. Unfinished
work is never counted as done.

## 9. Metrics and fair comparison

**Per run:** energy (idle, CPU, boot), work done and left, finished/rejected/unfinished
counts, SLA range, moves by result, GiB moved, and boots. The report (step 5) adds the mean and
95th percentile of wait and slowdown from the VM rows.

All policies get the same trace bytes, hosts, arrival rule, horizon and settings; searches
get the same budget per round. `None` is always included. Results are paired per trace.

**An energy saving is reported only if both policies finished the same VMs.** Otherwise the
report shows energy and work side by side without a saving, because refusing work also
saves energy. Results are descriptive. Choosing settings such as the move price needs
separate workloads (#20).

## 10. Four cases by hand

Every host: 4 cores of 1000 MIPS, 8192 MiB, 100 W idle, 200 W full, link 128 MiB/s. Each busy
core adds 25 W. Arrival rule `FirstFit`. Bandwidth and storage always fit. Times in seconds.

### Case 1: arrival, boot, departure

One host, boot 10 s at 150 W. One 2-core VM arrives at 5 and needs 60 s. Horizon 100.

| `unused_hosts` | Timeline | Energy | Slowdown |
| --- | --- | --- | --- |
| `off` | off 0–5; boot 5–15: 1500 J; run 15–75 at 150 W: 9000 J; off | **10,500 J** | 70/60 = 1.167, violation |
| `idle` | idle 0–5: 500 J; run 5–65: 9000 J; idle 65–100: 3500 J | **13,000 J** | 1.0 |

### Case 2: contention, rejection, unfinished work

One host, `idle`, `max_wait` 60 s, horizon 120. Every VM needs all 4 cores.

| VM | Arrives | Needs | What happens | Result |
| --- | --- | --- | --- | --- |
| 0 | 0 | 60 | Runs 0–60 | Slowdown 1.0 |
| 1 | 20 | 30 | Waits; starts at 60, the instant VM 0 leaves; runs 60–90 | 70/30 = 2.333, violation |
| 2 | 30 | 60 | At 90 its limit is reached, but step 5 comes before step 6; runs 90–120 | Unfinished, 30 s left, at least 90/60 = 1.5, violation |
| 3 | 35 | 30 | Limit reached at 95 | Rejected, violation |

Energy: 200 W × 120 s = **24,000 J**. Work done: 120 s × 4000 MIPS = 480,000 MI. SLA: 3 of 4, none
undecided.

### Case 3: a move that pays off

Two hosts, `off`, no boot time, `Drain` every 60 s, move price 0, horizon 220. All arrive at 0.

| VM | Cores | RAM | Needs | Starts on |
| --- | --- | --- | --- | --- |
| 0 | 3 | 1024 | 40 | host 0 |
| 1 | 1 | 2048 | 200 | host 0 |
| 2 | 2 | 4096 | 200 | host 1, as host 0 is full |

At 60, host 0 is the least used. Moving VM 1 lowers predicted power from 275 W to 175 W.
It takes 2048/128 = 16 s. In that time VM 1 does 14.4 s of work, so it ends at 201.6.

| Time | Host 0 | Host 1 |
| --- | --- | --- |
| 0–40 | 200 W: 8000 J | 150 W: 6000 J |
| 40–60 | 125 W: 2500 J | 150 W: 3000 J |
| 60–76, moving | 125 W: 2000 J | 152.5 W: 2440 J |
| 76–200 | off | 175 W: 21,700 J |
| 200–201.6 | off | 125 W: 200 J |
| **Sum** | **12,500 J** | **33,340 J** |

Total **45,840 J**. Without moves it is 28,000 + 30,000 = 58,000 J. The move saves
**12,160 J** and delays VM 1 by 1.6 s (slowdown 1.008). The planner expects to save
100 W × 60 s = 6000 J for 2 GiB, so it moves only if the price is below 3000 J per GiB.

### Case 4: a rejected move that wastes energy

Same hosts and settings, horizon 120.

| VM | Arrives | Cores | RAM | Needs | Starts on |
| --- | --- | --- | --- | --- | --- |
| 0 | 0 | 1 | 2048 | 100 | host 0 |
| 1 | 0 | 1 | 4096 | 100 | host 0 |
| 2 | 0 | 2 | 1024 | 40 | host 0 |
| 3 | 0 | 2 | 1024 | 100 | host 1 |
| 4 | 70 | 1 | 3072 | 20 | host 1; host 0 has only 2048 MiB free |

At 60 the plan is to empty host 0: VM 0, then VM 1. VM 0 moves during 60–76. At 70, VM 4 takes the
last core of host 1. At 76 it is VM 1's turn, but host 1 is full: **`REJECTED`**. Host 0 has
to stay on. VM 0 finishes at 101.6.

| | Host 0 | Host 1 | Total |
| --- | --- | --- | --- |
| With moves | 16,400 J | 16,340 J | **32,740 J** |
| Without moves | 17,000 J | 15,500 J | **32,500 J** |

Here migration costs **240 J more** and delays a VM. The model can show both outcomes.

A throwaway script using the section 5 order reproduced every number above.

## 11. Independent checks, scale and memory

The Python validator shares no code with the engine. From the configuration and trace it:

1. rebuilds the generated trace and compares every byte and hash;
2. replays the nine steps using the recorded decisions, and compares every event;
3. checks all five capacities on every host after each instant, counting both ends of a move;
4. adds up energy and work a second way, from each VM's recorded intervals, and needs an
   **exact** whole-number match;
5. recalculates slowdown, SLA range and summaries;
6. re-derives every `FirstFit`, `BestFit`, `Greedy` and `Drain` decision.

For `HO`, `GA`, `RandomSearch` and `RuleStartHO` it checks the plan, its score and the budget, and repeats the
search from its seed, as `scripts/search_replay.py` already does for static runs. Runs too large
to repeat are only checked, and the report says so.

**Limits:** 1000 hosts, 100,000 VMs per trace, 10,000
re-planning rounds, 31 days, and 1,000,000 MIPS per host so that totals per host fit in 64-bit integers.
Settings above a limit are rejected before the run.

**Memory** should grow with hosts plus VMs, not with time: results and per-round summaries are
streamed to disk, and single search evaluations are not stored. An interrupted or
out-of-memory run stays marked incomplete, as today.

## 12. Implementation plan

| PR | Content | Proof |
| --- | --- | --- |
| 1 | Configuration, trace reader and generator, Python twin | Same bytes and hashes in Java and Python; bad rows named |
| 2 | Event loop, arrival rules, energy, waiting, horizon, validator | Cases 1 and 2 exact; CloudSim Plus agrees on small runs within a stated time tolerance; altered files rejected |
| 3 | Moves and `Drain` | Cases 3 and 4 exact; tests for `ABORTED`, `DROPPED`, `CUT` and ties |
| 4 | `HO`, `GA`, `RandomSearch` re-planning | Exact budgets; tiny cases compared with trying every plan; all 450 frozen research cases unchanged |
| 5 | `lattora run --profile dynamic`, report, user guide | Same input gives the same files, except timing; no saving shown for unequal work |
| 6 | Scale and long runs, local only | Recorded peak memory, garbage collection and monitor cost; interrupted runs never look complete |

PRs 1 to 3 already answer "is migration worth it?" with a simple rule.

## 13. Decisions

| # | Question | Decided | What the other choice would mean |
| --- | --- | --- | --- |
| 1 | Own event loop, or CloudSim Plus events? | **Own loop** | We must work around the double charge and the unshared bandwidth, exact checks become tolerances, and PRs 2 and 3 grow |
| 2 | CPU overcommit in the first version? | **No** | We need a sharing rule, demand that changes over time and new cases. SLA becomes richer, and one more PR is needed |
| 3 | When does a VM leave? | **When its work is done** | Leaving at a fixed time suits long-running services better, but slow policies then do less work, so energy is harder to compare |
| 4 | What may HO and GA decide? | **Only re-planning** | If they also place arrivals, every arrival costs a full search and the effect of moves is harder to isolate |
| 5 | Default for empty hosts? | **None; the user must choose** | A default of `off`, as in #35, is shorter to configure but quietly favours migration |

## 14. Sources and what is not checked

CloudSim Plus 8.5.7 sources (mainly `DatacenterSimple`, `HostAbstract`, `VmScheduler*`,
`CloudletSchedulerAbstract`, `CloudSimEvent`) and a small probe run. Papers and data, linked where
used: Beloglazov and Buyya 2012 (sections 5.3, 5.4); Voorsluys et al. 2009; Clark et al. 2005;
Barroso and Hölzle 2007; Azure Trace for Packing 2020.

**Not checked:** the extra 10% CPU on the target is an assumption. [Strunk and Dargie (2013)](https://doi.org/10.1109/AINA.2013.137)
report that migration costs energy, but I saw only summaries, so no number comes from them.
I did not look for typical boot times and powers, so they have no defaults.

**Size, measured once on a 12-thread laptop** (1000 hosts, 100,000 VMs, one day, `BestFit`, `None` and `Drain`): the
engine took 10 s and 454 MB, the Python checker 83 s and 141 MB. 31 days and 10,000 rounds are not tested at this size.
