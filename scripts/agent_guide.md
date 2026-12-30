# Lattora for AI agents

Lattora simulates VM placement: which VM goes on which host, and what that costs in energy. A second program checks every result. It never touches real servers.

Add `--json` to a command to get one JSON object on stdout; progress goes to stderr. The format is beta: ignore fields you do not know. Check `ok` first, then read `warnings`. On an error, read `error.code` and `error.fix`. `next` has ready commands.

## Usual order

1. `lattora presets --json`: ready examples; add NAME to see one in full.
2. `lattora run --profile PROFILE --preset NAME --dry-run --json`: checks the input, shows the size and runs nothing. `estimate`: seconds of equal earlier runs, if any. `--set hosts.0.count=8` changes one value; repeat it for more. `--config FILE` takes your own file, `-` is stdin. `stress` has neither: use `--vms 300`.
3. The same without `--dry-run`: runs, checks and returns the result.
4. `lattora compare RUN --json` (scenario: distance to the proven optimum; dynamic: against no moves) or `lattora report RUN --json` (both: HTML report, tables and charts).

RUN is a folder name, its last part, `latest` or a path. Prefer the path in `run.directory`: others may start runs too.

## Profiles

| Profile | Use |
| --- | --- |
| `scenario` | One fixed set of VMs and hosts. |
| `dynamic` | VMs arrive, finish and move. Does moving save energy? |
| `stress` | Many drawn VMs, to test speed and size. Start with `--iterations 10`: for 10,000 VMs a long search took hours and gained almost nothing. |
| `smoke`, `explore` | Quick fixed tests of the installation |
| `research` | The fixed study with 450 cases. Ask first. |

## Your own hosts and VMs

```sh
lattora config new scenario --name web --host count=2,pes=16,mips_per_pe=3000,ram_mib=65536,bw_mbps=9000,storage_mib=500000,idle_w=100,max_w=250 --vm count=9,pes=2,mips_per_pe=2000,ram_mib=4096,bw_mbps=100,storage_mib=9000,length_seconds=600 --output - | lattora run --profile scenario --config - --json
```

- `lattora config schema scenario --json` (or `dynamic`): every key with unit, limits and meaning.
- `lattora config new ... --output FILE --json` writes a file. `not_given`: the values that nobody chose. Tell the user.
- `lattora inventory --vms vms.csv --hosts hosts.csv --output FILE --json`: a scenario from two CSV files.

A dynamic experiment needs a CSV file with this header, sorted by arrival, and three more keys per host:

```sh
cat > vms.csv <<'END'
vm_id,arrival_ms,run_ms,pes,mips_per_pe,ram_mib,bw_mbps,storage_mib
0,0,3600000,4,2500,8192,1000,9000
1,600000,7200000,2,2500,4096,1000,9000
END
lattora config new dynamic --trace vms.csv --host count=3,pes=16,mips_per_pe=2500,ram_mib=65536,bw_mbps=9000,storage_mib=500000,idle_w=100,max_w=250,migration_mib_per_s=1000,boot_ms=120000,boot_w=150 --set horizon_ms=86400000 --output - | lattora run --profile dynamic --config - --json
```

`--set KEY=null` removes a key that is not allowed, such as `hosts.0.boot_ms` and `hosts.0.boot_w` with `unused_hosts=idle`, or `replan_every_ms` with `replanners=["None"]`.

`most_hosts_in_use` in a dynamic result: the most hosts in use at once. If empty hosts switch off, more hosts often change nothing.

In a scenario, `mips_per_pe` of a VM is a multiple of 8 and `length_seconds` at most 1440 (24 minutes). Longer: `dynamic`.

## Other commands

- `lattora results --json`: the newest ten runs (`--limit 1000`: more). `lattora results show RUN --json`: numbers, files and `repeat`, the command for the same experiment.
- `lattora status --json`: what works now, and what ended last.
- `lattora explain RUN --json`: why a run failed. `lattora explain CODE`: what an error code means.
- `lattora logs RUN --json`: the last log lines (`--lines 100`: more).
- `lattora validate RUN --json`: checks a run again.
- `lattora doctor --json`: checks the installation, Java and memory.
- `lattora agent --json`: all commands, algorithms and codes.

## Long and big runs

- `--time-limit 30m` stops a scenario, dynamic or stress run after that time.
- In a sandbox, use `run --json` in the background tool of your agent, because the sandbox can end a started run. The first line of stderr with `started` names the run.
- Outside a sandbox, `lattora start --profile PROFILE --json` takes the options of `run`, answers at once and outlives your session.
- `lattora wait RUN --json` returns the result and exit code of the run. **Exit code 3: it still works**, so wait again. It looks for 100 seconds, or `--timeout SECONDS`.
- `lattora cancel RUN --json` stops a run. Stop only your own. After `CANCELLED`, ask before you start it again.
- Start one run at a time: each needs about 3 GiB. After `MEMORY_LOW`, `wait` for other runs, or ask the user to close programs.
- `CONFIRMATION_NEEDED` means the run is big (research, 10,000 or more VMs, or much disk). Tell the user the numbers, and add `--yes` only after they agree.

## Sandbox

Commands that write need a folder that you may write: add `--output-dir ./lattora-results` (for `report`: `--output ./NAME`). `DATA_FOLDER_READ_ONLY` gives you the exact command. `results`, `status` and `explain` also search `./lattora-results`.

## Ask the user

A list of VMs almost never has everything. Do not guess in silence:

- CPU speed in MIPS per core. If unknown, use one value everywhere and say so.
- Idle and maximum power of each kind of host. It decides the energy.
- Do the VMs come and go (`dynamic`), or is it one fixed set (`scenario`)? How long do they run?
- Do empty hosts switch off (`unused_hosts`)? This can turn a saving into nothing.

Sizes are in MiB, not GB, and bandwidth in Mbit/s.

Also ask before `lattora update`, `lattora rollback` and `lattora uninstall`. Never delete results.

## What you may say

Each result has `claims` with `say` and `do_not_say`. Follow them.

- Everything is simulated. Never claim savings for a real datacenter.
- Use numbers only if `validation` is `PASS`.
- The result of a run is descriptive, except for `research`: do not say "significant" or "better in general". Give the statistical decisions of a `lattora report` only in its own words.
- `saving_kj: null` means that the VMs ended differently: there is no saving to report. With `UNEQUAL_PROGRESS` in `cautions`, name the saving only together with `work_done_difference_percent`, in `overall` with `work_done_mean_absolute_difference_percent`.
- `overall` can cover only some replications. With `PARTLY_EQUAL_WORK`, say "in N of M replications" (`replications_with_same_outcome` of `replications`).
- `without_placement` above 0: the algorithm found no placement for that many workloads. Do not compare its mean energy with that of an algorithm that placed others.
- A diagnostic run (see `warnings`) used `--skip-build` or changed source. Say so.
- A gap or optimum that is `null` is unknown.
- `replay: partial` or `none` means that the rows were checked, but not every search was repeated.

## A note for AGENTS.md or CLAUDE.md, if the user wants it

```markdown
## Lattora
Use the `lattora` command for VM placement experiments. Run `lattora agent` first.
Results are simulated. Follow `claims` in the output.
```
