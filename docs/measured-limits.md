# How large can a run be?

These sizes were really run and passed the independent check. A larger size may work too, but nobody has measured it here.
A larger run is not a more realistic one: the workloads are still generated.

**Computer:** AMD Ryzen 5 7535HS (6 cores, 12 threads), 13.3 GiB of memory, Windows 11, Java 21.0.13. Only the engine ran, at low
priority with a Java heap of 512 MiB (4,096 MiB in one run, see below), while somebody else used the computer. So the times are rough. Memory is the peak of the
whole process, as Windows reports it.

Every row is one run, only the largest static one was started twice. Its first try stopped with an error after 23 minutes, because Windows refused
to replace a file. Probably another program had it open. Lattora runs on Linux and macOS, where this does not happen, and on
Windows in WSL. Windows itself was only used here to measure.

## Static runs (`stress`)

Methods: `HO`, `GA`, `FirstFit` and `BestFit`. The engine came from version 2.2.0, and it used two workers. So with one
replication `HO` and `GA` ran at the same time. Only the run with ten replications of 10,000 VMs was different: version 2.5.1, eight
workers and a Java heap of 4,096 MiB.

| VMs / hosts | Population, iterations, replications | Engine | Memory | Files | Check |
| --- | --- | ---: | ---: | ---: | ---: |
| 500 / 100 | 30, 40, 5 | 22 s | 278 MiB | 6 MiB | 2 s |
| 2,000 / 400 | 50, 100, 10 | 31 min | 613 MiB | 53 MiB | 10 s |
| 10,000 / 2,000 | 30, 10, 1 | 6 min | 634 MiB | 8 MiB | 2 s |
| 10,000 / 2,000 | 30, 10, 10 | 36 min | 4,071 MiB | 78 MiB | 9 s |
| 10,000 / 2,000 | 100, 10, 1 | 21 min | 611 MiB | 8 MiB | 2 s |
| 10,000 / 2,000 | 100, 200, 1 | 7 h 46 min | 612 MiB | 24 MiB | 4 s |
| 20,000 / 4,000 | 30, 10, 1 | 29 min | 619 MiB | 15 MiB | 3 s |

### Start with a small search

Nearly all of the time is the search of `HO`. A long search did not pay here:

| 10,000 VMs, the same workload | Evaluations | Time of the search | Predicted power | Against `FirstFit` |
| --- | ---: | ---: | ---: | ---: |
| `FirstFit` | 1 | 0.2 s | 283,997 W | |
| `HO`, small search | 930 | 6 min | 239,221 W | -15.8 % |
| `HO`, large search | 60,100 | 7 h 45 min | 239,215 W | -15.8 % |
| `GA`, small search | 930 | 9 s | 496,694 W | +74.9 % |
| `GA`, large search | 60,100 | 13 min | 473,771 W | +66.8 % |

With 20,000 VMs the small search of `HO` took 29 minutes and gave 15.7 % less power than `FirstFit`. In the runs with 500 and 2,000 VMs `HO` came within 0.5 % of its final value in the first 5 % of its evaluations. It was better than
`FirstFit` after 49 to 104 evaluations, and `GA` never was. These are facts about one kind of workload. They do not show which
method is better in general, and not how far a result is from the best possible one. The stress profile makes no such claim.

### Ten workloads with 10,000 VMs

Each of the ten replications drew other VMs. Every search was the small one, with 930 evaluations.

| Predicted power against `FirstFit` | Smallest | Mean | Largest |
| --- | ---: | ---: | ---: |
| `HO` | -15.77 % | -15.70 % | -15.63 % |
| `GA` | +74.3 % | +74.8 % | +75.3 % |
| `BestFit` | the same | the same | the same |

So the workload above was no exception. But all ten are the same kind of generated workload. Replication 0 is the one from
above, and it gave exactly the same values as before.

This command draws the same workloads and does the same searches (master seed 123456):

```sh
lattora run --profile stress --preset large --population 30 --iterations 10 --replications 10 \
  --seed 123456 --workers 8 --heap-mib 4096 --time-limit 2h
```

It needs about 5 GiB of free memory. A single replication (`--replications 1`) worked with two workers and a
heap of 512 MiB.

**Eight workers are not eight times faster.** One search of `HO` took 24.5 to 26.5 minutes with eight at the same time, but 6 minutes
with two workers. The last two searches took 8 minutes each. All ten replications took 36 minutes together.

## Dynamic runs

One replication, 32-core hosts as in the example `day-hosts-off`, engine of version 2.5.1.

| Simulated time | VMs / hosts | Planners | Engine | Memory | Files | Check |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| 31 days, 10,000 rounds | 4,960 / 12 | `None`, `Drain` | 2 s | 242 MiB | 2 MiB | 7 s |
| 31 days, 10,000 rounds | 4,960 / 12 | all six, population 10, 10 iterations | 24 s | 266 MiB | 6 MiB | 68 s |
| 1 day | 20,000 / 200 | `None`, `Drain`, `RuleStartHO` with population 30, 40 iterations | 17 s | 275 MiB | 5 MiB | 64 s |
| 1 day | 100,000 / 1,000 | `None`, `Drain` | 5 s | 289 MiB | 17 MiB | 30 s |

Large searches are not repeated in full by default: the check says how many rounds it repeated, and `--replay` removes this limit.

**Cost of memory cleaning and watching:** the second and the last of these runs were repeated with the installed app on a Linux laptop with 12 threads. Java
stopped for 0.10 s of 17 s and for 0.05 s of 1.6 s to clean its memory. The longest stop was 5 ms. The whole commands took 44 s and
16 s, and most of that was the independent check.

## What happens at a limit

Each case was tried with the installed app and a stress run, with version 2.15.1 on Linux. For a full disk we filled a small one, once while the engine
worked and once during the check. We killed Java on a disk with enough room and on one that was nearly full. None of these runs counts as a success, `validate` refuses all of them,
and their files and logs stay for a look at the cause.

| What happened | Exit code | What Lattora says |
| --- | ---: | --- |
| The `--time-limit` was reached | 124 | `TIME_LIMIT` |
| `lattora cancel` | 130 | `CANCELLED` |
| Java needed more than its heap | 3 | `ENGINE_FAILED`, use a larger `--heap-mib` |
| The disk became full, while the engine or the check worked | 1 | `DISK_LOW` |
| Something killed Java, for example the system because memory ran out | 137 | `ENGINE_FAILED` |
| A result file could not be written for another reason | 1 | `ENGINE_FAILED`, with the error of the system |

These are the exit codes of `lattora run`. `lattora wait` returns 1 if Java needed more than its heap, because its own 3
means that the run still works.

## Not measured

More VMs than in these tables, 31 days with more than 12 hosts, and macOS or ARM at these
sizes. These runs are never part of CI.
