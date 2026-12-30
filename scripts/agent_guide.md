# Lattora for AI agents

Lattora simulates VM placement: which VM goes on which host, and what that costs in energy. A second program checks every result. It never touches real servers.

Add `--json` to a command to get one JSON object on stdout; progress goes to stderr. The format is beta: ignore fields you do not know. Check `ok` first, then read `warnings`. On an error, read `error.code` and `error.fix`. `next` has ready commands.

## Usual order

1. `lattora presets --json`: ready examples. `lattora presets NAME --json` also shows the full configuration: copy its `config` to a file and change it. `stress` has no `--config`: give options such as `--vms 300` with or without a preset.
2. `lattora run --profile PROFILE --preset NAME --dry-run --json`: checks the input and shows the size. It runs nothing. Use `--config FILE` in place of `--preset NAME` for your own file.
3. The same command without `--dry-run`: runs, checks and returns the result.
4. `lattora compare RUN --json` (scenario runs: distance to the proven optimum) or `lattora report RUN --json` (scenario and dynamic runs: HTML report, tables and charts).

RUN is a folder name, its last part, `latest` or a path. Prefer the path from `run.directory`: another agent may also start runs.

## Profiles

| Profile | Use |
| --- | --- |
| `scenario` | One fixed set of VMs and hosts. Your own data goes here. |
| `dynamic` | VMs that arrive, finish and move. Does moving VMs save energy? |
| `stress` | Many drawn VMs, for speed and size: `--vms`, `--hosts` |
| `smoke`, `explore` | Quick fixed tests of the installation |
| `research` | The fixed study with 450 cases and statistical decisions. Ask first. |

To use VM and host lists in CSV files: `lattora inventory --help`. It writes a scenario file.

In a scenario, `mips_per_pe` must be a multiple of 8 and `length_seconds` at most 1440. So a scenario covers at most 24 minutes, not a day. Use `dynamic` for longer times.

## Other commands

- `lattora results --json`: the newest ten runs; `total` counts all, and `--limit 1000` shows more. `lattora results show RUN --json`: numbers, files and `repeat`, the command for the same experiment (`null`: its input is gone).
- `lattora status --json`: what works now, and the last run that ended.
- `lattora explain RUN --json`: why a run failed, with log lines. `lattora explain CODE`: what an error code means.
- `lattora logs RUN --json`: the last log lines. `--lines 100` shows more.
- `lattora validate RUN --json`: checks a finished run again.
- `lattora doctor --json`: checks the installation, Java and free memory.
- `lattora agent --json`: all commands, algorithms and error codes.

## Long and big runs

- Most presets take seconds. `--time-limit 30m` stops a scenario, dynamic or stress run after that time.
- In a sandbox, use `run --json` in the background tool of your agent, because the sandbox can end a started run. A line at the start of stderr names the run.
- Outside a sandbox, or if the run must outlive your session: `lattora start --profile PROFILE --json` takes the options of `run` and answers at once.
- `lattora wait RUN --json` returns the result and exit code of the run. **Exit code 3: it still works**, so wait again. It looks for 100 seconds, or `--timeout SECONDS`.
- `lattora cancel RUN --json` stops a run. Stop only your own. After `CANCELLED`, ask before you start it again.
- Start one run at a time: each needs about 3 GiB of memory. After `MEMORY_LOW`, `wait` for other runs, or ask the user to close programs.
- `CONFIRMATION_NEEDED` means the run is big (research, 10,000 or more VMs, or much disk). Tell the user the numbers, and add `--yes` only after they agree.

## Sandbox

Reading commands work in a read-only sandbox. Others need a folder that you may write: add `--output-dir ./lattora-results` (for `report`: `--output ./NAME`). `DATA_FOLDER_READ_ONLY` gives you the exact command. `results`, `status` and `explain` also search `./lattora-results`.

## Ask the user

A list of VMs almost never has everything. Do not guess in silence:

- CPU speed in MIPS per core. If nobody knows it, use one value everywhere and say so.
- Idle and maximum power of each kind of host. This decides the energy result.
- Do the VMs come and go (`dynamic`), or is it one fixed set (`scenario`)? How long do they run?
- Do empty hosts switch off (`unused_hosts`)? This can turn a saving into nothing.

Sizes are in MiB, bandwidth in Mbit/s. Convert GB yourself.

Also ask before `lattora update`, `lattora rollback` and `lattora uninstall`. Never delete results.

## What you may say

Each result has `claims` with `say` and `do_not_say`. Follow them.

- Everything is simulated. Never claim savings for a real datacenter.
- Use numbers only if `validation` is `PASS`.
- The result of a run is descriptive, except for `research`: do not say "significant" or "better in general". A report of `lattora report` does make limited statistical decisions. Cite them only as the report words them.
- `saving_kj: null` means that the VMs did not end the same way, so there is no saving to report. With `UNEQUAL_PROGRESS` in `cautions`, name the saving only together with `work_done_difference_percent`, in `overall` with `work_done_mean_absolute_difference_percent`.
- `overall` can cover only some replications. With `PARTLY_EQUAL_WORK`, say "in N of M replications" (`replications_with_same_outcome` of `replications`).
- `without_placement` above 0 means that an algorithm found no placement for that many workloads. Do not compare its mean energy with the mean of an algorithm that placed others: they are means over different workloads.
- A diagnostic run (see `warnings`) was made with `--skip-build` or changed source. Say so with its numbers.
- A gap or optimum that is `null` is unknown.
- `replay: partial` or `none` means that the rows were checked, but not every search was repeated.

## For AGENTS.md or CLAUDE.md

If the user wants a note in the project:

```markdown
## Lattora
Use the `lattora` command for VM placement experiments. Run `lattora agent` first.
Results are simulated. Follow `claims` in the output.
```
