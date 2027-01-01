# Two weeks with real VMs: what `recorded-cloud` is, and what it is not

```sh
lattora run --profile dynamic --preset recorded-cloud
```

This example replays 8,853 VMs that really ran in a cloud, for 14 days, on 180 servers. It answers two questions:

1. How many servers do these VMs use while they come and go?
2. What saves power: switching off empty servers, or also moving running VMs?

**The VMs are real. The servers are not.** They are all alike, and how much CPU the VMs used is not known. So the
answers hold for this simulation. They are no promise for your data center.

## Where the VMs come from

Microsoft published the [Azure Trace for Packing 2020](https://github.com/Azure/AzurePublicDataset/blob/master/AzureTracesForPacking2020.md): 14 days of requests for VMs in one zone.
It is licensed under [CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/). Microsoft has nothing to do with Lattora.
Please cite the paper if you use these VMs:

> Ori Hadary et al. "[Protean: VM Allocation Service at Scale](https://www.usenix.org/conference/osdi20/presentation/hadary)", OSDI 2020.

| In the whole trace | |
| --- | --- |
| VMs | 5,559,800. 860,365 of them were there at the start |
| At the same time | 807,000 to 886,000 |
| Life of a new VM | half under 34 minutes, 92 % under a day |
| VMs that were there at the start | 62 % were still there after 90 days |

So there are two worlds: a large stock that stays for months, and a stream of short VMs that hardly fills anything.

**What we changed.** The list in Lattora is a small part of the trace, made by [one program](../scripts/recorded_cloud_sample.py). Anybody can make it again from the download:

- It takes one VM of 600, by its number in the trace, so always the same ones.
- The trace gives sizes as parts of a server, for 35 kinds of servers. We take kind 12. It fits about 96 % of the VMs; the others are left out.
- A server has 1,000 parts of CPU here. So a VM with 25 cores on a screen of Lattora reserves 2.5 % of a server. Sizes are rounded up. The memory (256 GiB), the network and the disk of a server are round numbers of ours.
- A VM that was there before the first day arrives at the start, with the time that it still had.
- 33 VMs end within an hour of the last moment. They run past it here. Otherwise one of them could end in time in one case and not in the other, and the two could not be compared.

## Where the power comes from

One server was measured with a benchmark: a Dell Inc. PowerEdge R740 of 2017 with two Intel Xeon Platinum 8180.

| Load | idle | 10 % | 20 % | 30 % | 40 % | 50 % | 60 % | 70 % | 80 % | 90 % | 100 % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Watts | 52.3 | 129 | 147 | 170 | 195 | 224 | 255 | 292 | 344 | 408 | 457 |

Source: [the SPECpower_ssj®2008 result of Dell Inc.](https://www.spec.org/power_ssj2008/results/res2017q3/power_ssj2008-20170829-00780.html), published on 13 September 2017, read on 1 January 2027. SPECpower_ssj®2008 result of this server: **11,790 overall ssj_ops/watt.**

Copyright © 2007-2017 Standard Performance Evaluation Corporation (SPEC). The numbers are copied by permission of SPEC, under the conditions of its [copyright notice](https://www.spec.org/spec/copyright.html),
and we follow its [rules for fair use](https://www.spec.org/products/fairuse/). They are not under the MIT license; [their file](../scripts/measured-server.json) has the full notice.
SPEC® and the benchmark name SPECpower_ssj® are registered trademarks of SPEC. See www.spec.org/power_ssj2008/. **What Lattora calculates from these numbers is no SPEC result.**

## What is assumed

| Assumption | Why, and how to change it |
| --- | --- |
| VMs use **10 %** of the CPU that they reserve, all the time | The trace does not say it. In [another trace of Azure](https://github.com/Azure/AzurePublicDataset/blob/master/AzurePublicDatasetV2.md) from 2019 we calculated a mean of about 10 %, weighted with cores and time. It has other VMs and gives cores only in steps, so this is rough |
| A server at 10 % CPU use needs the power that was measured at 10 % load | Load means work in the benchmark, which is not quite the same as CPU use |
| All servers are alike | Real zones have many kinds |
| 180 servers | A tenth more than the 164 that these VMs used at the same time. This number decides [most of the saving by switching off](#most-of-the-saving-is-servers-that-nobody-needed). `--set hosts.0.count=200` |
| A server boots in 3 minutes with 129 W. A move copies 1,000 MiB per second | Not in any source. `hosts.0.boot_ms`, `hosts.0.boot_w`, `hosts.0.migration_mib_per_s` |

**Another CPU use:** `max_w` is the power of a server whose CPU is all reserved. With 10 % CPU use this is the power at 10 % load, 129 W and not 457 W. For 30 %, take the number from the table above (SPECpower_ssj®2008, 11,790 overall ssj_ops/watt):

```sh
lattora run --profile dynamic --preset recorded-cloud --set hosts.0.max_w=170
```

With a power that is not in the table, the answer does not name a CPU use.

**Left out:** all other rules of a cloud for where a VM may run, room that is kept free for failures, groups of VMs that start together (a sample of single VMs breaks them up), VMs that are stopped
to make room, CPU use that changes, network and cooling.

## How the answer is made

The terminal, the app, `lattora report`, `compare`, `results show` and JSON (the field `recorded_cloud`) give the same answer:

- **Servers used:** the most servers that were in use at the same time without moves, 164. This is not the smallest number that is possible. Other rules for the first place of a VM used 165 (`Greedy`) and 166 (`FirstFit`).
  Without letting VMs wait, nobody can do it with fewer than 163: at the peak, the VMs reserve the CPU of 162.9 servers.
- **Saved by moving:** the run without moves against the one with moves. Both are simulated.
- **Saved by switching off:** the run without moves against the same run with all servers on. That second run is not simulated. Lattora calculates its energy from the first one, and every place says so ("calculated from this run").
  The servers are all alike, so the same work needs the same energy on each of them. Only the idle power of the servers that were off comes in, and the boots go out.
  A VM that waited for a boot and still ran at the end would have done a little more work. The energy for that comes in too.
- **How full:** the part of the CPU that is reserved on the servers in use, without moves, as a mean of each day. The report shows all days.

We compared the calculated energy with real second runs, 16 times: with the VMs of this example, with 164 to 400 servers, with 10 and 100 % CPU use, with servers that boot for 90 minutes, and with thousands of short VMs.
It was the same each time, except for the rounding.
There is no number if VMs found no server, if waiting for a boot kept a VM from ending in time, or if a record is missing. The answer then says why.

### Most of the saving is servers that nobody needed

The run has 180 servers, and without moves 16 of them never got a VM. Leaving these off is no art, but it makes 4.0 of the 5.5 %. The more servers you start with, the more switching off "saves", with the same VMs on the same servers:

| Servers in the run | 164 | **180** | 200 | 400 |
| --- | ---: | ---: | ---: | ---: |
| Never used | 0 | **16** | 36 | 236 |
| Saved by switching off empty servers (calculated) | 1.5 % | **5.5 %** | 10.0 % | 39.0 % |
| Of this, by the servers that were never used | 0 | **4.0** | 8.6 | 38.1 |
| Saved by moving VMs as well | 2.2 % | **2.2 %** | 2.2 % | 2.2 % |

So always name the number of servers with this saving. Only the 1.5 % come from servers that were in use and became empty. The saving by moving VMs does not depend on the spare servers.

## Is the small part good enough?

We chose the limits below after first trials, and did not change them after that. The trials do not count as a passed check, and they showed already that the servers are too full.
So the results below come from new runs, and "other samples" are ten samples of one VM in 600 that nobody had looked at before.
[This program](../scripts/recorded_cloud_checks.py) does every check again, and [this file](recorded-cloud/checks.json) has all numbers.

| Check | Limit | Result | |
| --- | --- | --- | --- |
| What the VMs of the other samples reserve, in servers, against the whole trace | 10 % | at most 6.7 % off in the mean, 5.9 % at the peak | passed |
| Saving by moving VMs: the same in all samples? | above 0, and within 2 points | 1.1 to 2.4 % with `BestFit`, the rule of the example | passed |
| Order of the rules in week 1, tested on week 2 | the same | the same in all four samples | passed |
| How full are the servers? | at most 95 % on each day | 95 to 99 % on the first five days. Then 89 to 96 %, and in one sample up to 97 % | **failed** |

**What the failed check means.** Our servers are fuller than real ones. The [paper](https://www.usenix.org/system/files/osdi20-hadary.pdf) of Microsoft names 85 to 90 % "on a key utilization metric" for its real zones, and 83.5 to 89.1 % of the cores in
simulations. Ours start with 98 %, because all VMs of the first moment are placed at once, and because Lattora does not know the other rules of a cloud. **So a real data center needs more servers for such VMs.**

**What else the checks show:**

| | The list in Lattora | Ten other samples |
| --- | ---: | ---: |
| Most servers in use at the same time | 164 | 160 to 172 |
| Saved by switching off empty servers, if a tenth is spare | 5.5 % | 5.0 to 6.3 % |
| Saved by moving VMs as well (`Drain`) | 2.2 % | 1.1 to 2.4 % |

This is with `BestFit`. With `FirstFit`, `Drain` saved 2.1 % on the list in Lattora and 0.8 to 2.2 % on the others.

- **The placement rule hardly matters.** Without moves `FirstFit` and `BestFit` were at most 1.1 % apart, and each was better in some samples. With `Drain`, `BestFit` was better in all of them, by 0.1 to 0.6 %.
- **Moving saves less in a single week:** 1.4 to 1.5 % in week 1, and 0.4 to 0.6 % in week 2, with a plan every hour.
- **A search was not better than the simple rule.** In the eight runs of a single week `HO` saved between -0.2 and 0.1 %, so nothing. `RuleStartHO` starts from `Drain` and saved the same as `Drain`.
  Over the two weeks of the example `HO` saved 0.5 % with 64 moves, or 0.8 % with 132 moves if a plan may have 100 of them. `Drain` saved 2.3 % in the same runs, and not 2.2 % as in the answer,
  because there a plan is made every hour and not every 15 minutes. A plan counts what a move saves until the next plan, so then more moves are worth it (1,541 and not 611). The searches were small (population 10, 10 iterations, a plan every hour):

  ```sh
  lattora run --profile dynamic --preset recorded-cloud --set 'replanners=["None","Drain","HO"]' --set 'optimizer={"population":10,"iterations":10}' --set replan_every_ms=3600000
  ```

- **The CPU use changes the saving.** The more CPU the VMs use, the less the empty part of a server costs. So less can be saved:

| CPU use of the VMs | 10 % | 30 % | 50 % | 100 % |
| --- | ---: | ---: | ---: | ---: |
| Saved by switching off empty servers | 5.5 % | 4.2 % | 3.3 % | 1.6 % |
| Saved by moving VMs as well | 2.2 % | 1.7 % | 1.3 % | 0.6 % |

## What you may say

- "In this simulation with real VMs, moving VMs saved 2 %."
- "With 180 servers, switching off the empty ones saved 5.5 %. Most of that is 16 servers that were never used."
- Not: "Moving VMs saves 2 % in a data center." Your VMs are others, your servers are others, and you have rules that Lattora does not know.

Use it to see which of two ideas is worth a closer look. Then repeat it with [your own VMs](../EXPERIMENTS.md#use-your-own-vms).
