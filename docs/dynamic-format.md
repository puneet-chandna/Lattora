# Dynamic runs: configuration, files and exact rules

This is the contract between the Java engine and the independent Python checker for the
[dynamic model](dynamic-model.md). Where the model leaves a detail open, this file decides it.
All quantities are whole numbers. Every division below says how it rounds. Products may exceed
64 bits, so use exact arithmetic where a limit does not rule that out.

## 1. Configuration

A strict JSON document, read like `scenario` documents: duplicate or unknown keys, non-integers
and trailing content are errors, and so is a byte order mark. `1e5` and `100000.0` are whole numbers.
Engine and checker must accept and reject the same documents. Messages need not be equal, but must name the field.

| Key | Required | Rule |
| --- | --- | --- |
| `config_version` | yes | 1 |
| `name` | yes | `[a-z][a-z0-9._-]{0,63}` |
| `master_seed` | yes | signed 64-bit integer |
| `replications` | yes | 1..1000; must be 1 with `trace` |
| `horizon_ms` | yes | 1..2678400000 (31 days) |
| `unused_hosts` | yes | `off` or `idle` |
| `arrival_rule` | yes | `FirstFit`, `BestFit` or `Greedy` |
| `max_wait_ms` | yes | 0..2678400000 |
| `replanners` | yes | non-empty list without duplicates from `None`, `Drain`, `HO`, `GA`, `RandomSearch`, `RuleStartHO`; must contain `None`; recorded in that order |
| `replan_every_ms` | iff `replanners` has more than `None` | 1000..86400000, and at most 10000 rounds: `(horizon_ms - 1) / replan_every_ms`, rounded down |
| `max_moves_per_round` | iff the same | 1..1000 |
| `move_price_j_per_gib` | iff the same | 0..1000000000 |
| `migration_slowdown_percent` | optional, only with the same; default 10 | 0..90 |
| `optimizer` | iff `replanners` has `HO`, `GA`, `RandomSearch` or `RuleStartHO` | `{"population": N, "iterations": T}`, below |
| `hosts` | yes | 1..16 classes, at most 1000 hosts in total, IDs in file order from 0 |
| `trace` or `generate` | exactly one | below |

"iff" means the key is an error when its condition does not hold. A known key set to `null` counts as
missing; an unknown key is always an error.

**Host class:** `count` 1..1000, `pes`, `mips_per_pe`, `ram_mib`, `bw_mbps`, `storage_mib` (each at least 1
and at most 2147483647; `pes * mips_per_pe` at most 1000000), `idle_w` 1..10000, `max_w` `idle_w`..10000,
`migration_mib_per_s` 1..1000000. With `unused_hosts: off` also `boot_ms` 0..86400000 and `boot_w`
0..10000, both required. With `idle` these two are errors.

**`optimizer`:** `population` N is an even number of at least 2 and `iterations` T is at least 1, as in `scenario` documents.
A search spends `N + 3 * N * T` evaluations per round. Replications, times the number of search planners, times the largest
possible number of rounds, times `N + 3 * N * T` must not exceed 2147483647. `N + 3 * N * T` must not exceed it either, even
if the run has no round.

**`trace`:** `{"file": "vms.csv"}`, relative to the configuration file's folder. The name must not be empty. Absolute paths and `..` are allowed.
`lattora run` checks the configuration and the trace and gives the engine copies of both, in `input/` of the run folder. A trace with an
absolute path cannot be moved, because the request stays byte for byte the same: the engine reads that file, and the run fails if it is not the one that was checked.
A file that cannot be read is an I/O error (exit code 1), not a configuration error (exit code 2).

**`generate`:** `vms` 1..100000, and `gap_ms`, `run_ms`, `pes`, `mips_per_pe`, `ram_mib`, `bw_mbps`, `storage_mib`.
Each of these seven is either a non-empty list of at most 4096 values in any order, or `{"min": a, "max": b}`
with `a <= b`. `gap_ms` allows 0..2678400000, `run_ms` 1..2678400000, the others 1..2147483647.

## 2. Trace

UTF-8, LF line ends, final LF, exactly this header, then 1..100000 rows:

```csv
vm_id,arrival_ms,run_ms,pes,mips_per_pe,ram_mib,bw_mbps,storage_mib
```

Values match `0|[1-9][0-9]*`. `vm_id` counts from 0. `arrival_ms` never decreases and is below `horizon_ms`.
The other limits are those of `generate`. Every VM must fit at least one empty host. Anything else
is a configuration error that names the row (the header is row 1, the first VM row 2) and the field.

**Fit:** the VM's `mips_per_pe` is at most the host's, and `pes`, `pes * mips_per_pe`, `ram_mib`, `bw_mbps` and
`storage_mib` are each at most what is free on the host.

**Generation.** Seeds are `Seeds.derive(master_seed, "dynamic", name, replication, component)` with components
`sizes` and `timing` and replications counted from 0, each feeding one `java.util.Random`. For each VM in ID order:

1. from `timing`: `gap_ms`, then `run_ms`;
2. from `sizes`: `pes`, `mips_per_pe`, `ram_mib`, `bw_mbps`, `storage_mib`.

A list draws `list[nextInt(length)]`. A range draws `min + nextInt(max - min + 1)`; a wider span than
2147483647 values is an error. One draw is made even if only one value is possible. `arrival_ms` is the sum of
all gaps so far, including the VM's own. The generated file must pass the same checks as a supplied one,
and every replication is checked before the run starts. So a long list of gaps can make a configuration invalid.

All re-planners of a replication use the same trace bytes.

## 3. State

- **Host:** `OFF`, `BOOTING` or `ON`. All start `OFF` with `unused_hosts: off`, and `ON` with `idle`.
- **VM:** waiting, booting (placed on a host that is not on yet), running, finished, rejected.
- **Remaining work** starts at `100 * run_ms`. A running VM loses 100 per ms, or `100 - migration_slowdown_percent`
  while it moves. It finishes at the first whole ms at which nothing remains. The value never goes below 0.
- **Reserved:** a placed VM holds all five resources on its host. During a move it holds them on both hosts.
- **Busy CPU** of an `ON` host, in percent-MIPS: `100 * MIPS` for each VM that runs there, including one that is moving
  away, plus `migration_slowdown_percent * MIPS` for a VM that is moving in.

## 4. One instant

Instants are: every finish, move end, boot end, arrival, `arrival_ms + max_wait_ms` of a waiting VM, every
`k * replan_every_ms` with `k >= 1` below the horizon (unless the re-planner is `None`), and the horizon.
First add up energy and work since the last instant. Then run these steps once. Something that becomes due
during the steps for this same instant, such as the end of a boot with `boot_ms` 0, is handled where the table says.

| Step | Rule |
| --- | --- |
| 1 Finish | By VM ID. Free the reservations on both hosts. An active move becomes `ABORTED`, a planned one `DROPPED` |
| 2 Moves end | By VM ID. The VM runs on the target, the source is freed, the move is `DONE`. **At the horizon, stop here** |
| 3 Boots end | By host ID. The host is `ON`; its VMs start |
| 4 Arrive | By VM ID, onto the waiting list |
| 5 Place | Every waiting VM in ID order (which is arrival order). See section 5. A VM placed on an `ON` host starts now. An `OFF` host starts booting, which counts as one boot; with `boot_ms` 0 it is `ON` at once and the VM starts now |
| 6 Give up | By VM ID: waiting VMs with `now >= arrival_ms + max_wait_ms` are `REJECTED` |
| 7 Re-plan | If due. All moves of the last plan that have not started become `DROPPED`, in plan order. Then plan (section 6) |
| 8 Start moves | Go once through the planned moves in plan order. Skip one if its source or target takes part in an active move; it stays planned. Otherwise, if the target is `ON` and the VM fits, start it; if not (full, off or booting again), it is `REJECTED`. A later move may overtake one that waits |
| 9 Switch off | With `unused_hosts: off`: every `ON` host with nothing reserved becomes `OFF` |

A move takes `ceil(1000 * ram_mib / min(source, target migration_mib_per_s))` ms. A started move blocks both hosts for
other moves at once, in the same pass of step 8.

**At the horizon,** after step 2: active moves become `CUT`, then planned ones `DROPPED`, each in plan order (round,
then order). VMs that are waiting, booting or running are `UNFINISHED`.

## 5. Arrival rules

Candidates are all hosts, in any state, where the VM fits. Ties go to the lower host ID. Compare fractions
exactly, not as floating point.

| Rule | Choose the lowest |
| --- | --- |
| `FirstFit` | host ID |
| `BestFit` | `free MIPS after placing / total MIPS` |
| `Greedy` | `(max_w - idle_w) * VM MIPS / total MIPS`, plus `idle_w` if the host is `OFF` |

## 6. Re-planners

### Score

The score of a set of planned moves, in mJ, with `T = replan_every_ms`:

- For each host take the MIPS reserved once all active and planned moves are done. If it is 0, the host adds 0 with
  `unused_hosts: off` and `idle_w * T` with `idle`. Otherwise it adds
  `idle_w * T + floor((max_w - idle_w) * T * reserved MIPS / total MIPS)`. Booting hosts count as on.
- Add `floor(1000 * move_price_j_per_gib * M / 1024)`, where `M` is the summed `ram_mib` of the planned moves.

"Move nothing" is always scored first and counts as one evaluation. A plan is used only if its score is strictly lower.
Otherwise the round plans no moves and `score_plan_mj` equals `score_stay_mj`. Scores are compared exactly.

### `Drain`

The plan starts empty; score it (one evaluation). Sort the hosts once, at the start of the round, by
`reserved MIPS / total MIPS` (reservations held now, so an active move counts on both hosts), then ID. For each host in that order:

1. Skip it unless it is `ON`, has at least one VM that runs there and is not moving, has no active move coming in,
   and has received no VM in this plan.
2. For each such VM in ID order, the possible targets are other `ON` hosts that this plan has not emptied (also one with nothing reserved, which
   switches off only in step 9), where the VM fits
   on top of everything reserved now and every move planned so far, including this step. Planned moves free nothing
   on their source. Choose the lowest `(max_w - idle_w) / total MIPS`, then the lower ID.
3. If a VM has no target, or the plan would exceed `max_moves_per_round`, forget this step. No evaluation is counted.
4. Otherwise score the plan with this step (one evaluation). Keep the step only if the score is strictly lower
   than the current one. The host then counts as emptied and its targets as having received a VM.

Moves are planned in the order they were chosen.

### `HO`, `GA`, `RandomSearch` and `RuleStartHO`

**Dimensions.** One gene per VM that runs on an `ON` host and is not moving, in VM ID order. The hosts to choose from are all
`K` hosts that are `ON`, in ID order. If there is no such VM or `K` is below 2, no search runs and only "move nothing" is scored.

**Search.** The same algorithms, draws and order as in static runs (`Search.java`, repeated by `scripts/search_replay.py`), with
these differences:

- The seed is `Seeds.derive(master_seed, "dynamic", name, replication, "optimizer", "<re-planner>:<round>")`, for example
  `HO:3`, with rounds counted from 1. Each round starts a new search. Nothing is carried over.
- A candidate becomes a plan by the rule below instead of a complete placement. A candidate with only finite genes is always feasible.
- Its objective and its power are both the plan's score, converted to the nearest 64-bit floating-point number.

**From genes to moves.** The plan starts empty. For each VM in ID order, with gene `g` after limiting it to 0..1:

1. `g < 0.5`: the VM stays.
2. Otherwise its target is the host at position `min(K - 1, floor((g - 0.5) * 2 * K))`, calculated in floating point from left to right.
3. It stays if the target is its own host, if the plan already has `max_moves_per_round` moves, or if it does not fit on
   the target on top of everything reserved now and every move planned so far. Planned moves free nothing on their source.
4. Otherwise the move is added.

**Result.** The best candidate of the search, as static runs choose it, gives the plan if its exact score is strictly lower than
that of "move nothing". Its moves are planned in VM ID order. The round has `1 + N + 3 * N * T` evaluations.

**`RuleStartHO`** is `HO` with two changes, as in [static runs](../SCENARIOS.md#rulestartho), but with `Drain` as its only rule:

- **Start.** Work out the plan of `Drain` for this round, by its own rules and from the same state. If it has moves, it is the first
  member of the start population, in place of a random one, and draws no numbers. Its gene is `0.25` for a VM that stays, and
  `0.5 + (p + 0.5) / (2 * K)` for a VM that moves to the host at position `p` of the `K` hosts, counted from 0. These genes give back exactly
  the moves of `Drain`: planned moves free nothing, so the moves also fit in VM ID order. If `Drain` plans no move, the first
  member is random as in `HO`. The first member costs one evaluation like any other. The plans that `Drain` scored on its way
  are not counted in `evaluations`.
- **No repeats.** The choice of a gene is "stay", or the position from steps 1 and 2 above, before step 3 looks at whether the move is possible.
  A later candidate with the same choice for every VM as a current member gets one VM's gene redrawn, up to three times,
  with the same draws as in static runs.

So its plan is never worse than that of `Drain` in the same round. This is exact: a plan that is used scores less than "move nothing", which is at
most 8.64e14 mJ (1000 hosts, 10,000 W, one day), and 64-bit floating-point numbers hold every whole number up to 2^53.
This says nothing about the whole run, because the two planners soon see different states.

**Repeating a search.** `HO` uses `pow`, `sin`, `cos` and `exp`, whose last bit Java leaves open, so the checker cannot always
repeat a round with certainty. Repeating very large searches would also take too long. For such rounds it takes the recorded plan
and checks that every move is allowed by the rules above, that the plan has the recorded score, and that this is strictly lower than
"move nothing". For `RuleStartHO` it also checks that the score is not worse than that of `Drain`, as said above. It reports how many rounds it repeated and how many it only checked.

## 7. Results

| Count | Rule |
| --- | --- |
| Violation, finished VM | `100 * (finish - arrival_ms) > 110 * run_ms` |
| Violation, rejected VM | always |
| Violation, unfinished VM | `100 * (horizon_ms - arrival_ms) > 110 * run_ms`; otherwise it is undecided |
| Host idle energy | `idle_w * ms ON` |
| Host CPU energy | `floor((max_w - idle_w) * busy percent-MIPS-ms / (100 * total MIPS))` |
| Host boot energy | `boot_w * ms BOOTING` |

Energies are in mJ (1 W for 1 ms). Run totals are sums of the host values.

## 8. Files

A run is `dynamic-<uuid>/` in the output directory. CSV files use LF and the exact headers below. Empty means
"does not apply". Rows are ordered by replication, then re-planner in canonical order, then as stated.
They are written while the run proceeds, so memory does not grow with time.

| File | Rows |
| --- | --- |
| `config/requested.json` | The request, byte for byte |
| `config/resolved.json` | The same document with defaults filled in, `null` keys left out and `replanners` in canonical order; compared as JSON |
| `traces/replication-<r>.csv` | The exact trace bytes |
| `raw/cases.csv` | One per case |
| `raw/hosts.csv` | One per host, by ID |
| `raw/vms.csv` | One per VM, by ID |
| `raw/rounds.csv` | One per planning round, by time |
| `raw/moves.csv` | One per planned move, in the order the results are decided (section 4) |
| `timing/decisions.csv` | One per planning round: real time, never part of the results |
| `run.json`, `progress.json` | As for `scenario` runs |

```text
cases:     replication,replanner,trace_sha256,rounds,evaluations,moves_planned,moves_done,moves_rejected,moves_aborted,moves_dropped,moves_cut,ram_moved_mib,boots,finished,rejected,unfinished,violations,undecided,energy_idle_mj,energy_cpu_mj,energy_boot_mj,energy_mj,work_done_mips_ms,work_total_mips_ms
hosts:     replication,replanner,host_id,on_ms,booting_ms,busy_percent_mips_ms,boots,energy_idle_mj,energy_cpu_mj,energy_boot_mj
vms:       replication,replanner,vm_id,status,first_host,last_host,placed_ms,start_ms,end_ms,moves_done,remaining_percent_ms,sla
rounds:    replication,replanner,round,time_ms,evaluations,score_stay_mj,score_plan_mj,moves_planned
moves:     replication,replanner,round,plan_order,vm_id,source,target,planned_ms,start_ms,end_ms,result
decisions: replication,replanner,round,wall_ns
```

- `status` is `FINISHED`, `REJECTED` or `UNFINISHED`; `sla` is `OK`, `VIOLATION` or `UNDECIDED`.
- `end_ms` of a VM is its finish or rejection time, empty when unfinished. For a move it is the time its
  result was decided; `start_ms` is empty if it never started.
- `first_host` is the host that placed the VM, even if it never started. `last_host` is where it ran or waited for
  the boot last; after an `ABORTED` or `CUT` move that is the source. Both are empty if it was never placed.
- `remaining_percent_ms` and `moves_done` are always given: `100 * run_ms` and 0 for a VM that never started.
- `round` and `plan_order` count from 1. `ram_moved_mib` sums `DONE` moves only.
- `work_total_mips_ms` is the sum of `MIPS * run_ms` over all VMs. `work_done_mips_ms` is
  `floor(sum of MIPS * (100 * run_ms - remaining) / 100)`. 1000 MIPS-ms are 1 MI. Both can exceed 64 bits in the largest allowed runs.

`run.json` has `experiment_kind` `dynamic`, `dynamic_schema_version` 1, `protocol` `dynamic_v1`, `run_id`, `config_name`,
`config_sha256`, `master_seed`, `resolved_config`, `state`, `error`, `started_at`, `finished_at`, `expected_cases`, `completed_cases`,
`model_limits`, `evidence_limit`, `source_version`, `artifact_sha256`, `git_revision`, `git_dirty`, `java_version`,
`cloudsim_version`, `os`, `arch`, `max_heap_bytes`, `execution_workers`, and `files`: the SHA-256 of every file
except `run.json` and `progress.json`. `state` is `RUNNING`, `FAILED`, or `COMPLETE`, which it becomes only when every
case is finished and flushed.

`progress.json` has `experiment_kind`, `dynamic_schema_version`, `run_id`, `state`, `error`, `expected_cases`,
`completed_cases` and `current_case`, which is `null` in a complete run.

## 9. Running and checking

```sh
java -jar <Lattora JAR> --profile dynamic --config my-config.json --output-dir results/dynamic
python3 scripts/dynamic_validator.py results/dynamic/dynamic-<uuid>
python3 scripts/dynamic_validator.py results/dynamic/dynamic-<uuid> --replay   # repeat every search round, slow
```

The checker draws generated traces again, repeats every case (see [section 6](#6-re-planners) for the searches) with its own simulation, compares every row, and adds
up energy, work, capacity and SLA counts a second way. It prints `VALID dynamic ...`, or `INVALID: ...` with exit code 1.
It cannot check a supplied trace against your original file, only against the copy in the run.
