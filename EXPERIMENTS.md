# Running and interpreting experiments

Pick the part that fits your question. You need only one of them to start:

| You want to | Read |
| --- | --- |
| Compare placement rules on your own servers and VMs, without writing a file | [Experiments without a JSON file](#experiments-without-a-json-file) |
| Find out which algorithm and which setting is best for VMs like yours | [Find the best method and setting](SCENARIOS.md#find-the-best-method-and-setting) |
| See if moving VMs during the day saves energy | [Dynamic workloads](#dynamic-workloads) |
| Turn a finished run into charts, tables and data | [Turn a run into a report](#turn-a-run-into-a-report) |
| Leave a long run in the background | [Long runs](#long-runs-in-the-background) |
| Let an AI agent run the experiments | [Use an AI agent](#use-an-ai-agent) |
| Repeat the fixed experiments of this project | [Frozen profiles](#frozen-profiles) |
| Try a size of your own, up to thousands of VMs | [Static Stress](#static-stress) |
| Understand the numbers and files of a run | [What is measured](#what-is-measured) and [retained outputs](#retained-outputs) |

The commands in this guide use the installed `lattora` app on Linux and native
Apple Silicon macOS. Start with `lattora run --help`, or open `lattora` and choose an
experiment in the [app](docs/app.md). Source contributors can use the same profile flags
with `./lattora.sh`; see the [development guide](DEVELOPMENT.md).

## Frozen profiles

| Profile | Scenarios (VMs/hosts) | Replications | HO N/T | Cases |
| --- | --- | --- | --- | --- |
| smoke | Micro 10/3 | 1 | 10/4 | 4 |
| explore | Micro 10/3, Small 50/10 | 5 | 20/20 | 40 |
| research | Micro 10/3, Small 50/10, Medium 100/20 | 30 | 30/40 | 360 main + 90 OAT |

All four algorithms run in every main replication. Research additionally runs
HO on Small with nine distinct one-at-a-time (OAT) N/T settings and ten paired
sensitivity replications. The shared (30,40) setting is counted once. These
settings and the **100-VM ceiling** are fixed; larger frozen scenarios, GPU and Pareto optimization are future work. CPU overcommit exists only in [scenarios](SCENARIOS.md#cpu-overcommit-hosts-that-promised-more-cores-than-they-have).
VMs that arrive over time and can move have their own profile, see [dynamic workloads](#dynamic-workloads).

```sh
lattora run --profile smoke
lattora run --profile explore
lattora run --profile research --workers 2 --heap-mib 1024
```

## Static Stress

Stress lets you choose size, population, iterations, replications and seed.
It measures a static campaign descriptively and does not change the frozen
Research protocol. A small bounded example is:

```sh
lattora run --profile stress --vms 100 --hosts 20 --population 10 --iterations 4 --replications 1 --time-limit 5m
```

Stress runs the selected full campaign only. Short calibration campaigns use
N10/T10/R1 at up to 100 VMs, 500 VMs and the selected size first. For Large,
these are 100/20, 500/100 and 10000/2000 VMs/hosts, followed by the full Large
campaign. It does not run the full intermediate presets. Calibrations run
serially so their resource measurements remain comparable.

[Measured sizes and times](docs/measured-limits.md) go up to 20,000 VMs in static and 100,000 VMs in
dynamic runs. Start with a small search: in one test with 10,000 VMs, 10 iterations took `HO` 6 minutes and gave
practically the same predicted power as a search of almost 8 hours. Over ten such workloads the small search of `HO`
gave 15.6 to 15.8 % less predicted power than `FirstFit`.

## Configured static scenarios

The `scenario` profile runs a static campaign over a versioned JSON document instead of
frozen dimensions: host classes with their own power curves, VM demand distributions,
workload lengths, algorithms, replications, seeds, optimizer effort and the placement
objective.

```sh
lattora run --profile scenario --preset known-answer-tight
lattora run --profile scenario --preset known-answer-tradeoff
lattora run --profile scenario --config scenario.json --output-dir "./my results"
lattora run --profile scenario --preset heterogeneous-hosts --dry-run
lattora run --profile scenario --preset provable-optimum
lattora placement latest
lattora compare "/path/to/retained/scenario-<uuid>"
```

Nine presets ship with the app: five minimal known-answer instances
(`known-answer-feasible`, `known-answer-tight`, `known-answer-tradeoff`,
`known-answer-infeasible`, `known-answer-inventory`), two families (`heterogeneous-hosts`,
`resource-pressure`) and two comparison sets that run all nine algorithms
(`order-sensitive`, `provable-optimum`). They state what a configuration can express and what the engine
answers with. The tradeoff preset is the hand-checkable case where changing only the
objective changes the selected placement.

| Preset | Class | Expected values |
| --- | --- | --- |
| `known-answer-feasible` | `CONSTRUCTIBLE` | every algorithm `predicted_power_w = 125.0`, `observed_energy_j = 3750.0` |
| `known-answer-tight` | `CONSTRUCTIBLE` | every algorithm `predicted_power_w = 400.0`, `observed_energy_j = 24000.0` |
| `known-answer-tradeoff` | `CONSTRUCTIBLE` | power selects `[0,0]` at 20 W; utilization selects `[1,1]` at 133.33 W |
| `known-answer-infeasible` | `INFEASIBLE_PROVED` | `SCENARIO_INFEASIBLE`: `ram_mib` demand 8192 exceeds capacity 4096 |
| `known-answer-inventory` | `CONSTRUCTIBLE` | listed VMs with one possible placement `[1,0,0]`: 260 W, 28200 J |
| `heterogeneous-hosts` | `CONSTRUCTIBLE` | 18 hosts in 3 classes, 48 VMs, 2 replications |
| `resource-pressure` | `CONSTRUCTIBLE` | 10 hosts, 36 VMs, `predicted_power_w = 1800.0` |
| `order-sensitive` | `CONSTRUCTIBLE` | `FirstFit`, `BestFit` and `Greedy` find no placement; largest first does |
| `provable-optimum` | `CONSTRUCTIBLE` | 10 small workloads whose best placement is proven |

To use your own servers and VMs, list them in the configuration or convert two CSV files with
`lattora inventory --vms vms.csv --hosts hosts.csv --output scenario.json`; see
[your own VMs and hosts](SCENARIOS.md#your-own-vms-and-hosts).

Hosts without a VM count as switched off. If yours stay on, add `"unused_hosts": "idle"`: the
saving from packing VMs onto fewer servers then disappears, see
[unused hosts](SCENARIOS.md#unused-hosts).

`lattora placement RUN` shows [which VM goes on which host](SCENARIOS.md#which-vm-goes-on-which-host), how full each host is
and how many hosts are in use.

`lattora compare` shows how far each algorithm is from the best possible placement, but only
where that optimum is proven; otherwise it says unknown. It also pairs the algorithms on
identical workloads, with evaluation counts, time, ties and failed placements. The
extra algorithms are controls: a greedy rule in two VM orders, and random search with the
same budget and two repair rules. A simple rule may come out ahead, and the report says so.

Each replication is classified before it runs: `CONSTRUCTIBLE` (a fixed rule placed every
VM), `UNPROVED` (the summed demand fits but no fixed rule placed every VM; the algorithms
still run, and one that finds nothing is recorded as `NO_PLACEMENT`) or
`INFEASIBLE_PROVED` (a necessary condition already fails and the run stops before
simulating it). Malformed documents, unknown and duplicate keys, unsupported utilization
or release values, impossible demand ranges, unrepresentable per-PE MIPS and unsupported
or malformed objectives are rejected before any simulation starts, with exit code 2 and
no run directory.

[SCENARIOS.md](SCENARIOS.md) documents the schema, units, limits, draw order, seed
identity, presets, feasibility classes, supported simulator models and the recorded
request/resolution/hash layout. Configured campaigns are descriptive: they do not change
the frozen Research protocol or its claims.

## Dynamic workloads

In all other profiles the VMs start together and never move. The `dynamic` profile asks another question:
**VMs come and go. How much energy does moving running VMs save, and what does it cost in delay?**

VMs arrive over time, run a fixed amount of work and leave. A simple rule places each new VM. A *re-planner* may then
move running VMs at fixed intervals: `None` never moves anything, `Drain` tries to empty the least used hosts, and `HO`,
`GA` and `RandomSearch` search for a good set of moves. `RuleStartHO` is an `HO` that starts from the plan of `Drain`.
All re-planners get the same VMs. [The model](docs/dynamic-model.md) explains the ideas and limits, and
[the format](docs/dynamic-format.md) has every key, file and rule.

### Start with a preset

```sh
lattora run --profile dynamic --preset day-hosts-off
```

| Preset | Question | Result with the shipped seed (3 replications) |
| --- | --- | --- |
| `day-hosts-off` | Does moving VMs save energy over a day if empty hosts switch off? | `Drain` uses 1.9 to 3.9 % less energy than `None`, with 219 moves and 93 boots instead of 22 |
| `day-planners` | Does a search find better moves than the simple rule? | Not clearly: over the same three days `RuleStartHO` saves 2.84 % and `Drain` 2.78 %, which is about equal. In total the others save less: `RandomSearch` 2.48 %, `GA` 1.85 % and `HO` 1.56 % |
| `day-hosts-idle` | And if empty hosts stay on? | No difference: with equal hosts there is nothing to save, so `Drain` plans no move |
| `slow-moves` | Can moving cost more than it saves? | Yes: with short VMs and a slow link, `Drain` uses 3.2 to 6.1 % more energy |
| `recorded-cloud` | How many servers do real VMs from a cloud use in two weeks, and what saves power? | Up to 164 servers at the same time. Switching off empty ones saves 5.5 % against leaving all 180 on, mostly because 16 are never used. `Drain` saves another 2.2 %, with 611 moves. See [below](#real-vms-from-a-cloud) |

The three day presets have the same 12 servers and the same 160 VMs per replication. Each preset takes a few seconds
(`day-planners` and `recorded-cloud` up to half a minute), plus the build in a source checkout. Add `--dry-run` to see the cases, VMs, hosts and planning rounds without running.

### Real VMs from a cloud

```sh
lattora run --profile dynamic --preset recorded-cloud
```

This example replays 8,853 VMs that really ran in a zone of Azure, for 14 days, on 180 servers that are all alike. It takes about half a minute.
The VMs come from a trace that Microsoft has published, and the power of a server from one measured server. But **the data does not say how much CPU these VMs used, so 10 % is assumed.**
The power is from a SPECpower_ssj®2008 result with 11,790 overall ssj_ops/watt, [see there](docs/recorded-cloud.md#where-the-power-comes-from).

- For another CPU use, give the power that the server needs then, from [this table](docs/recorded-cloud.md#where-the-power-comes-from). For 30 %: `--set hosts.0.max_w=170`.
- How much switching off saves depends on how many servers you start with: [1.5 % with 164, 39 % with 400](docs/recorded-cloud.md#most-of-the-saving-is-servers-that-nobody-needed). For another number: `--set hosts.0.count=200`.
- To change more, make your own file: `lattora config new dynamic --preset recorded-cloud --output cloud.json`. The list of VMs is put next to it.
- The sizes are parts of a server, so a VM with 25 of the 1,000 "cores" reserves 2.5 % of a server.

**The result is no promise for your data center.** Its servers are fuller than real ones, so a real data center needs more of them.
[What is real, what is assumed, and how we checked it](docs/recorded-cloud.md) says more.

### Use your own VMs

Make a folder with two files. `vms.csv` lists the VMs, sorted by arrival, with whole numbers only. `run_ms` is the time
a VM needs at full speed:

```csv
vm_id,arrival_ms,run_ms,pes,mips_per_pe,ram_mib,bw_mbps,storage_mib
0,0,40000,3,1000,1024,100,1000
1,0,200000,1,1000,2048,100,1000
2,0,200000,2,1000,4096,100,1000
```

`dynamic.json` describes the hosts and rules. The trace path is relative to this file, not to where you run the command:

```json
{
  "config_version": 1,
  "name": "my-workload",
  "master_seed": 1,
  "replications": 1,
  "horizon_ms": 220000,
  "unused_hosts": "off",
  "arrival_rule": "FirstFit",
  "max_wait_ms": 60000,
  "replanners": ["None", "Drain"],
  "replan_every_ms": 60000,
  "max_moves_per_round": 10,
  "move_price_j_per_gib": 0,
  "hosts": [
    {"count": 2, "pes": 4, "mips_per_pe": 1000, "ram_mib": 8192, "bw_mbps": 1000, "storage_mib": 10000,
     "idle_w": 100, "max_w": 200, "migration_mib_per_s": 128, "boot_ms": 0, "boot_w": 0}
  ],
  "trace": {"file": "vms.csv"}
}
```

```sh
lattora run --profile dynamic --config my-folder/dynamic.json
```

A wrong value or a VM that fits no host stops the command before anything runs, and the message names the row and field.
One command writes the same file from options, with a trace path that is right for its folder. See
[Experiments without a JSON file](#experiments-without-a-json-file):

```sh
lattora config new dynamic --name my-workload --trace my-folder/vms.csv --output my-folder/dynamic.json \
  --host count=2,pes=4,mips_per_pe=1000,ram_mib=8192,bw_mbps=1000,storage_mib=10000,idle_w=100,max_w=200,migration_mib_per_s=128,boot_ms=0,boot_w=0 \
  --set master_seed=1 --set horizon_ms=220000 --set arrival_rule=FirstFit --set max_wait_ms=60000 --set replan_every_ms=60000 \
  --set max_moves_per_round=10 --set move_price_j_per_gib=0
```

At the end of the run you see:

```text
Results
Re-planner  Energy kJ  Finished  Rejected  Unfinished  SLA violations  Moves done  Boots
None            58.00         3         0           0           0.0 %           0      2
Drain           45.84         3         0           0           0.0 %           1      2

Replication 0, Drain against None: 12.16 kJ (20.97 %) less energy (same outcome for every VM).
These numbers hold for these traces, hosts and settings only.
```

After 60 seconds VM 0 is done, and `Drain` moves VM 1 to the other host so that host 0 can switch off.
[Case 3 of the model](docs/dynamic-model.md#case-3-a-move-that-pays-off) works out the same energies by hand.

### Let Lattora draw the VMs

Replace the `trace` line with `generate`. Each value is a list to draw from, or a smallest and largest value.
You can then also raise `replications`, and each replication gets its own VMs:

```json
"generate": {
  "vms": 12,
  "gap_ms": {"min": 0, "max": 18000},
  "run_ms": {"min": 20000, "max": 120000},
  "pes": [1, 1, 2],
  "mips_per_pe": [1000],
  "ram_mib": [1024, 2048],
  "bw_mbps": [100],
  "storage_mib": [1000]
}
```

`gap_ms` is the time between two arrivals. The draw depends on `name` and `master_seed`, so keep both to compare two
settings on the same VMs. All arrivals must be before `horizon_ms`. The drawn trace is kept in the run, in the same
format as your own file. A value that is in a list twice is drawn twice as often.

With 3 replications this gives a different answer each time: the same energy, 4.68 % less and 3.27 % more. One trace is
not enough to judge a re-planner.

### Compare the search planners

Add the names to `replanners`, and an `optimizer` with the size of each search:

```json
"replanners": ["None", "Drain", "HO", "GA", "RandomSearch", "RuleStartHO"],
"optimizer": {"population": 30, "iterations": 40},
```

Every planning round is a new search with `population + 3 * population * iterations` evaluations, here 3630. All four
searches get the same number. They see only the VMs that run now, not later arrivals, so the best plan for one round can
still be a bad plan for the day. More evaluations therefore do not always save more energy.

`RuleStartHO` takes the plan of `Drain` as its first candidate, so in each round its plan is at least as good as that of
`Drain` in the same state. The few evaluations that `Drain` needs for that plan, at most one per server plus one, are not counted. Over a
whole day the better plan per round is no promise. In [our study](docs/dynamic-planners.md) with six invented settings and 60 days each,
`RuleStartHO` clearly beat `HO` in five settings and was about equal to `Drain` in all six. So the simple rule is a good first choice, and
`HO` should start from it.

The checker repeats the searches of small runs. In larger runs it repeats some rounds and checks for the others that every
move was allowed and that the plan was better than moving nothing. The result line gives both counts. To repeat every
round, run `lattora validate DIRECTORY --replay`. For `day-planners` this takes two to three minutes.

### Read the result

- **Energy** covers the whole time up to `horizon_ms`. The table sums all replications.
- **A saving is given only if every VM ended the same way** (finished, rejected or unfinished) under both re-planners in
  that replication. Otherwise the text says that the work differs, because refusing or not finishing work also saves energy.
  VMs that still ran at the end may have got further in one case; the text then says how much less or more work was done.
- **SLA violations** is a range. A VM that is still running at the end and not late yet is undecided, so the true value
  lies between the two numbers. A VM is late if it took more than 1.10 times `run_ms` since its arrival.
- **`unused_hosts`** has no default because it can decide the result: `off` hosts need `boot_ms` and `boot_w`, and `idle`
  hosts stay on.
- **`move_price_j_per_gib`** makes the planner more careful. It is never added to the measured energy. With 2000 instead
  of 0, `Drain` no longer moves anything in `slow-moves`, and the extra energy is gone.

A result holds for its traces, hosts and settings only. It does not show that one re-planner is better in general.

The run directory has `summary.txt` with the result as text, `runner.json`, the logs, and all rows for every VM, host, planning
round and move under `production/artifacts/`. The independent checker repeats every case after each run;
`lattora validate DIRECTORY` does it again later. A run counts only if its status is `complete` and its validation is
`PASS`. Cancelled, timed out and failed runs keep their files and return a non-zero exit code. Dynamic cases run one
after another, so `--workers` is refused; `--time-limit` and `--heap-mib` work as usual. The terminal
app can also start the ready examples and your own file, and it shows the results.

## Turn a run into a report

```sh
lattora report latest
lattora report RUN --baseline BestFit --output "./my report"
```

`RUN` is a finished `scenario`, `tuning` or `dynamic` experiment: its folder, its name or `latest`. In a source checkout, `python3 scripts/run_report.py` does
the same with the folder of a run. The command checks the run with its independent validator, reads it, and writes a new
folder next to it, `<experiment>-report`:

- `report.html`: the report with charts, in one file. Open it in a browser. It needs no network.
- `report.md`: the same facts as plain text.
- `tables/`: one CSV file for every table and chart, with all digits.
- `evidence.json`: the main facts, each with the file, row and column of its numbers.
- `manifest.json`: hashes of all input and output files, the versions and all settings.

The run itself is never changed, and an existing folder is replaced only with `--overwrite`. The same run and settings
give the same files. An incomplete or invalid run gives an explanation and no report. Smoke, Explore, Research and
Stress runs are refused, because they already have their own fixed analysis.

**How to read the comparisons.** Scenario runs compare each algorithm with a baseline: the first of `FirstFit`,
`BestFit`, `Greedy` and `GreedyDecreasing` in the run, unless you choose one with `--baseline`. Dynamic runs compare each
re-planner with `None`. Tuning runs compare what can be recommended with each other, by rules that were fixed before the start. The result is `LOWER`, `HIGHER` or `NO_CLAIM`. A claim needs at least 10 independent workloads,
an interval that does not include zero, a sign test that agrees, and a mean difference of at least 1 %. Each generated
workload counts. If all replications have the same workload, as with your own fixed list of VMs, they count as one.
`NO_CLAIM` does not mean that two methods are equal.

In dynamic runs there is no energy comparison unless every VM ended the same way under both in every replication; otherwise the
report shows energy and work side by side. There is also no claim about energy if the work done differs by more than 0.1 % on
average, because VMs that still ran at the end had then got further under one of the two. The presets for dynamic runs have only
3 replications, so they always end in `NO_CLAIM`.

The report uses no language model. If you give `evidence.json` to one, its text is an interpretation and not evidence:
compare each number and conclusion with the file.

## Experiments without a JSON file

`--set PATH=VALUE` changes one value of a preset or a file for this run. Repeat it for more changes. `hosts.0.count` is the
number of hosts of the first kind, and `null` removes a key:

```sh
lattora run --profile dynamic --preset day-hosts-off --set hosts.0.count=12 --set replications=5
```

The changed configuration is checked like a file, and the run keeps it. So `lattora results show` still gives the command that
repeats exactly this experiment. The file itself does not change. A wrong path stops the command and names the keys that exist.
The value is JSON, or else text. Quote a list for your shell: `--set 'algorithms=["GA", "HO"]'`.

`lattora config new` makes a configuration from your own servers and VMs. One pipe does the whole experiment:

```sh
lattora config new scenario --name web --output - \
  --host count=2,pes=16,mips_per_pe=3000,ram_mib=65536,bw_mbps=10000,storage_mib=1000000,idle_w=100,max_w=250 \
  --vm label=db,pes=4,mips_per_pe=3000,ram_mib=16384,bw_mbps=1000,storage_mib=200000,length_seconds=600 \
  --vm label=web,count=8,pes=2,mips_per_pe=2000,ram_mib=4096,bw_mbps=500,storage_mib=20000,length_seconds=600 |
  lattora run --profile scenario --config -
```

- Repeat `--host` and `--vm` for each kind. Sizes are whole numbers, and `count` is 1 if you leave it out.
- With `--output FILE` you get a file that you can keep and change. An existing file needs `--replace`.
- Values that you do not give come from `--preset NAME`, or are defaults. The command names these defaults.
- If keys are missing, the command names all of them at once.
- `lattora config schema scenario` and `lattora config schema dynamic` list every key with its unit, limits and meaning.
- `--config -` reads the configuration from stdin, for `run` and `start`. A relative trace path then starts at the current folder.

Lists of VMs and hosts in CSV files become a scenario with [`lattora inventory`](SCENARIOS.md#your-own-vms-and-hosts).
Both commands take `--placement FILE.csv` to [compare where your VMs run now](SCENARIOS.md#compare-where-your-vms-run-now) with the algorithms.

## Configuration and paths

Use `--output-dir DIRECTORY` to choose a parent for unique retained runs, or
leave it unset to use the [central results library](README.md#reference).
Explicit output and configuration paths are resolved from the invocation
directory. Preview a profile without running it with `--dry-run`; add `--plain`
for plain lines. Inspect all available options with `lattora run --help`.

The installed app also works in a sandbox that cannot write to your home folder,
such as the one of an AI agent. The results library is read-only there, so add
`--output-dir ./lattora-results` to `run`, `validate` and `compare`. Without it
they stop before any work and print the exact command to use.

Frozen profiles accept a UTF-8 Java properties overlay with these keys only:

```properties
master.seed=123456
log.level=INFO
```

```sh
lattora run --profile explore --config experiment.properties --output-dir "./my results"
```

`master.seed` is a signed 64-bit decimal; `log.level` is `INFO` or `DEBUG`.
Unknown or duplicate keys (including escaped equivalents), malformed UTF-8 and
invalid values are rejected. Scenario and optimizer settings remain frozen;
`output.dir` is not a configuration key. Stress uses `--seed` and its own
explicit flags instead of `--config`.

## Long runs in the background

`lattora start` takes the options of `lattora run` and answers as soon as the run works.
The run goes on after the command, the terminal and an SSH session have ended. So does a run that you start in the app.

`lattora run` is for a run that you watch: it belongs to its terminal. If you close that terminal, the run stops as
`interrupted` with exit code 129, and its partial files stay.

```sh
lattora start --profile stress --preset medium
lattora status
lattora wait RUN
lattora logs RUN
lattora cancel RUN
```

`RUN` is the folder name, its last part or a path; all but `cancel` also know `latest`.

- `start` makes the checks of `run --json` first, so a big run also needs `--yes`. If it is stopped before
  it has answered, the run stops too.
- Every run keeps a copy of its configuration and list of VMs and uses only that, so you can change your files at
  once. Only a `trace` with an absolute path is read from its own place: a change before the engine
  has read it makes the run fail.
- `wait` shows the result and returns the exit code of the run (1 if that is 3). After 100 seconds, or
  `--timeout SECONDS`, it returns **3**: the run still works. A script can ask again:
  `until lattora wait RUN; do [ $? -eq 3 ] || break; done`
- `logs` shows the log of the step that failed or works now. `--part` chooses `console`,
  `engine`, `validation` or `build`, and `--lines N` shows more.
- `cancel` stops a run as Ctrl+C does and keeps its partial files. It waits up to 15 seconds
  and returns 3 if the run has not ended by then. It works for every run of this version on the
  same computer, also for one that the app has started. A run that has already ended is not changed.
- If the runner itself was killed, its Java process can go on alone. `wait` and `cancel` then
  say `RUN_LOST` and name the process. Lattora never ends that process by itself.
- If the disk becomes full, the run ends with `DISK_LOW`. To write that down, each run keeps a little room in its folder
  while it works: 256 KiB, and more if it has many named hosts or parts. If even that is not enough, the run is `RUN_LOST`.

A sandbox can end all processes of a command when the command ends. Use `lattora run` there.

## Use an AI agent

Agents such as Claude Code and Codex can plan, run and read experiments. Ask for
what you want, for example "Use lattora: does moving VMs save energy if empty
hosts switch off?". The agent reads `lattora agent`, a short guide of the
installed version.

`run`, `start`, `wait`, `logs`, `cancel`, `results`, `status`, `explain`, `presets`, `config`, `inventory`,
`validate`, `placement`, `compare`, `report` and `doctor` accept `--json`. They print one JSON object on stdout and messages on
stderr. The JSON format is **beta**: fields may still change. It is plain ASCII: a byte
of a path that is not UTF-8 is an escape from `\udc80` to `\udcff`, which `os.fsencode`
in Python turns back into the byte. A command that is stopped in its first half second,
before it has started, prints nothing.

```sh
lattora run --profile dynamic --preset day-hosts-off --dry-run --json
lattora run --profile dynamic --preset day-hosts-off --json
lattora results show latest --json
```

- An error has a fixed `error.code`, such as `MEMORY_LOW`, and a `fix`. `lattora explain CODE` says what it means.
- With `--json`, a big run (Research, 10,000 or more VMs, much disk, or long tuning) stops with
  `CONFIRMATION_NEEDED` until `--yes` is added. The agent must ask you first.
  `lattora run` without `--json` starts at once, as before.
- The plan of `run --dry-run --json` has `estimate`: the seconds of finished runs of the same experiment on this computer.
  Without such a run it is `null`.
- `lattora compare RUN` also compares the planners of a dynamic run with the case without moves.
- In a scenario result, `hosts_in_use` is the fewest and the most hosts with a VM over the replications of each algorithm.
  `lattora placement RUN` shows which VM is on which host.
- In a dynamic result, `most_hosts_in_use` is the most hosts that were in use at the same time, for each planner. A host is in use
  while a VM is on it or moves to it.
- Each result has `claims`: what may be said about it, and what not. An energy
  saving is given only where the text output gives one.
- A run whose program was killed is shown as `lost`. If its Java process still works, the message
  names it and says how to end it.

Installing or updating Lattora also adds a small [skill file](DISTRIBUTION.md#the-skill-for-ai-agents),
so that the agents know when to use it.

## Workers and memory

`--workers auto` (default) runs independent cases concurrently within CPU and
shared heap limits: at most one worker per 512 MiB, capped at 32. Use
`--workers 1` for serial execution, or request a count with `--workers 4`.
Seeds, paired workloads and canonical output order are unchanged; individual
CloudSim event loops remain sequential. The heap cap is shared across workers.
The limit bounds concurrency; it does not guarantee that any size fits in RAM.
Research keeps at most one pending case per worker because it retains full
traces. Stress can queue up to four cases per worker (128 maximum), retaining
scalar evidence in temporary disk spools so faster cases can advance to the
next replication while a slower optimizer runs. Scientific rows are still
published in their canonical order.

The runners enforce their own deadlines and process-group cancellation, so
macOS does not need Linux's `timeout` command. macOS memory checks use
`sysctl hw.memsize` and `vm_stat`'s actual page size, counting free, inactive
and speculative pages. Wired memory, compressed pages and swap are excluded;
the existing minimum 3 GiB usable-memory check and heap-plus-1-GiB headroom
still apply. These are launch checks, not a memory reservation or a guarantee
that a large stress campaign fits. Native RSS samples report a sampled peak;
brief peaks between samples may be missed. Linux retains its `/proc` metrics
and every visible cgroup-v2 ancestor limit.

## Independent validation

Every experiment runs its independent validator. To repeat the check, use the
exact campaign or run directory printed by the app:

```sh
lattora validate "/path/to/retained/campaign" --plain
```

The validator checks manifest/file hashes, raw matrices, canonical inputs,
placements, objective budgets, metrics and independent analysis. The executable
contract is the [frozen configuration](src/main/resources/protocol.properties)
and [`RunConfig.effective()`](src/main/java/org/puneet/cloudsimplus/hiippo/runtime/RunConfig.java),
checked by the [output validator](scripts/statistics_validator.py).

A timeout or interruption leaves incomplete evidence; never combine fragments.
Stable releases require all 450 Research cases on each distribution target from
the exact versioned archive, valid independent analyses and two reviewer approvals.
Smoke or Explore checks alone do not establish full Research acceptance.
Installed runs retain release verification and record local tests as `NOT_RUN`;
they do not claim to have run the source test suite on the user's machine.

## What is measured

The optimizer minimizes estimated steady host power in **watts**. The simulation
separately integrates actual event-time power into **joules** and **kWh**;
used hosts remain on through the final workload horizon. SLA violations count
failed/censored cloudlets or slowdown strictly above 1.10 against independently
simulated isolated references, divided by all requested cloudlets.

Strict reservation, constant utilization and one cloudlet per VM can make SLA
identically zero and horizon placement-invariant. The conservative paired
wild-bootstrap/BCa/Holm analysis reports **NO_CLAIM** when required inference is
degenerate; descriptive energy differences do not override that gate. Results
are conditional on this synthetic simulator model, not production evidence.

HO implements all three paper phases with a declared Gaussian Mantegna Levy
adaptation. Its full objective-call budget is **N + 3NT**, including predators:
130/1220/3630 for the three main profiles. GA receives the same budget. The
[search implementation](src/main/java/org/puneet/cloudsimplus/hiippo/placement/Search.java)
and independent [optimizer oracle](scripts/optimizer_oracle.py) specify and check
the equations, draw order and deterministic repair. The frozen configuration
and output validator define the practical margins and inference gates.

## Retained outputs

Each unique directory contains `run.json`, sorted `effective.properties`,
`raw/main_results.csv`, `raw/placements.csv`, `raw/optimizer_trace.csv` and
`logs/run.log`. Explore adds descriptive analysis; research adds sensitivity
rows, paired primary comparisons, runtime summaries and an analysis report.
Only a validated `COMPLETE` manifest is eligible evidence. `RUNNING` and `FAILED`
directories remain for diagnosis. Logs rotate at 10 MiB with three retained
archives, including DEBUG. Existing local logs/results are never cleaned by the app.

The [app](docs/app.md) shows a completed run as a picture with the comparison of its algorithms.
`e` opens the details: all numbers with their units, what the second program checked, what the
run can and cannot tell, its files and its command. For Research they say in how many comparisons a difference can be claimed.
`m` there shows everything that was recorded.

[Quickstart](README.md#a-first-result-in-a-minute) · [Development](DEVELOPMENT.md) · [Distribution](DISTRIBUTION.md)
