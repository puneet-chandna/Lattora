# Your own servers and VMs

Describe your servers and VMs in one file, and Lattora compares placement rules on them. This guide starts with a small
example. After it comes the reference: [every key](#configuration-document), [the algorithms](#algorithms-and-controls), how
[power is counted](#objectives-and-normalization) and [what a run keeps](#recorded-request-resolution-and-hashes).

In a scenario every VM starts at once and stays where it is. For VMs that come, go and move, see
[dynamic workloads](EXPERIMENTS.md#dynamic-workloads).

## A first scenario

Two old servers need 210 W without work and 380 W at full load. Four newer ones of the same size need 80 W and 190 W. Where
should these eight VMs go? Save this as `scenario.json`:

```json
{
  "config_version": 1,
  "name": "my-scenario",
  "master_seed": 123456,
  "replications": 1,
  "algorithms": ["HO", "GA", "FirstFit", "BestFit"],
  "optimizer": {"population": 10, "iterations": 4},
  "hosts": [
    {"count": 2, "pes": 16, "mips_per_pe": 3000, "ram_mib": 65536, "bw_mbps": 10000, "storage_mib": 2000000, "idle_w": 210, "max_w": 380},
    {"count": 4, "pes": 16, "mips_per_pe": 3000, "ram_mib": 65536, "bw_mbps": 10000, "storage_mib": 2000000, "idle_w": 80, "max_w": 190}
  ],
  "vms": [
    {"label": "db", "pes": 8, "mips_per_pe": 3000, "ram_mib": 32768, "bw_mbps": 1000, "storage_mib": 400000, "length_seconds": 600},
    {"label": "web", "count": 4, "pes": 2, "mips_per_pe": 3000, "ram_mib": 8192, "bw_mbps": 500, "storage_mib": 40000, "length_seconds": 600},
    {"label": "cache", "count": 2, "pes": 2, "mips_per_pe": 3000, "ram_mib": 16384, "bw_mbps": 1000, "storage_mib": 20000, "length_seconds": 600},
    {"label": "build", "pes": 6, "mips_per_pe": 3000, "ram_mib": 16384, "bw_mbps": 500, "storage_mib": 100000, "length_seconds": 600}
  ],
  "workload": {"utilization": 1.0, "release_seconds": 0.0}
}
```

- `pes` are cores, and `mips_per_pe` is the speed of one core. If you do not know it and your cores are similar, write the
  same number everywhere, such as 1000.
- `idle_w` and `max_w` are the power of a server without work and at full load. Read them from the management page of the
  server or a power meter, or use its data sheet. The result is only as good as these two numbers.
- `length_seconds` says how long a VM works, from 1 to 1440. It does not change the predicted power.

The program calls a server a *host*. Now run it and look at the best placement:

```sh
lattora run --profile scenario --config scenario.json
lattora placement latest
```

```text
Predicted power 338.8 W, highest CPU use 87.5 %
...
2 of 6 hosts in use, 4 empty (switched off)
...
HOST  KIND     CORES  MEMORY       NETWORK     DISK            POWER W
2     hosts.1  14/16  57344/65536  3000/10000  240000/2000000  176.2
      web-1, web-3, web-4, cache-2, build
3     hosts.1  12/16  57344/65536  2500/10000  460000/2000000  162.5
      db, web-2, cache-1
```

The best placement of this run uses two of the newer servers and leaves the other four off. `FirstFit` uses the two old
servers, because they come first in the list, and needs 696.2 W (`lattora placement latest --algorithm FirstFit`).

Several placements can need the same power. So the [first page](README.md#an-example-old-servers-and-new-ones) shows
another one for these VMs, also with 338.8 W: its run has another name, and the name changes the random numbers.

You do not have to write the file by hand. [`lattora config new`](EXPERIMENTS.md#experiments-without-a-json-file) makes it from
options, and [`lattora inventory`](#your-own-vms-and-hosts) from two CSV files.

## More ways to run

A preset is a scenario that ships with the app, see [all presets](#bundled-presets):

```sh
lattora run --profile scenario --preset known-answer-tight
lattora run --profile scenario --preset known-answer-tradeoff
lattora run --profile scenario --preset heterogeneous-hosts --dry-run
lattora validate latest
lattora compare latest
lattora run --profile scenario --config scenario.json --output-dir ./my-results
```

`latest` means the newest run in the usual results folder. For a run in a folder of your own, such as the last one here, give
`validate` and `compare` the folder that the run prints at its end.

`--dry-run` shows the plan without running it. `--preset NAME` writes the named bundled configuration and `--config FILE` a
copy of the checked file to `scenario-request.json` in the folder of the run. The engine reads only that, so
the retained `config/requested.json` is always the exact request document the engine resolves,
and a later change of your file cannot reach the run.

## What the results mean

A result is about the servers and VMs in your file, and about nothing else. The power is calculated from your numbers, not
measured on a machine. With another list of VMs, another rule can come first. So try several lists before you choose a rule.

In the exact terms of the project, configured campaigns are descriptive: they measure placements, the selected objective's
predicted components and simulated observed outcomes on the configured instance. They do
not change, extend or re-interpret the [frozen research profiles](EXPERIMENTS.md#frozen-profiles);
they record their own protocol identity (`static_scenario_v3`, `scenario_schema_version=3`,
`objective_version=1`). Only runs with [CPU overcommit](#cpu-overcommit-hosts-that-promised-more-cores-than-they-have) or with less than full CPU use have `scenario_schema_version=4`, and with [`placement.cpu_overload`](#an-overloaded-host-in-your-own-placement) it is 5.

## Configuration document

UTF-8 JSON, one object, no trailing content. Every key is required unless marked
optional; unknown and duplicate keys are rejected.

```json
{
  "config_version": 1,
  "name": "my-scenario",
  "master_seed": 123456,
  "replications": 2,
  "algorithms": ["HO", "GA", "FirstFit", "BestFit"],
  "objective": {"kind": "power"},
  "optimizer": {"population": 10, "iterations": 4},
  "hosts": [
    {"count": 4, "pes": 32, "mips_per_pe": 1500, "ram_mib": 65536, "bw_mbps": 20000, "storage_mib": 2000000, "idle_w": 220, "max_w": 380}
  ],
  "vms": {
    "count": 48,
    "pes": [1, 2],
    "mips_per_pe": [1000, 1400],
    "ram_mib": [1024, 2048, 4096],
    "bw_mbps": [1000],
    "storage_mib": [10000]
  },
  "workload": {"length_seconds": {"min": 30, "max": 120}, "utilization": 1.0, "release_seconds": 0.0}
}
```

| Key | Unit | Required | Limits |
| --- | --- | --- | --- |
| `config_version` | – | yes | the integer `1` |
| `name` | – | yes | `[a-z][a-z0-9._-]{0,63}`; also the scenario identity in every recorded row |
| `master_seed` | – | yes | signed 64-bit integer |
| `replications` | – | yes | 1..10000; each replication has its own draws |
| `algorithms` | – | optional | non-empty, no duplicates, from the [algorithms](#algorithms-and-controls) or `Given`; default `HO`,`GA`,`FirstFit`,`BestFit`; always recorded in canonical order |
| `placement.file` | – | iff `algorithms` has `Given` | CSV file with [your own placement](#compare-where-your-vms-run-now), relative to the folder of the configuration |
| `placement.cpu_overload` | – | optional | how many times its CPU the VMs of your own placement may need from one host: 1..4 with at most 2 decimals, `1` if left out. Only for `Given`, see [an overloaded host](#an-overloaded-host-in-your-own-placement) |
| `objective` | – | optional | `{"kind":"power"}` (default), `{"kind":"utilization"}` or `{"kind":"weighted","weights":{"power":0.4,"utilization":0.6}}`; see [objectives](#objectives-and-normalization) |
| `objective.weights.power`, `objective.weights.utilization` | – | iff `objective.kind` is `weighted` | finite numbers from 0.0 to 1.0 whose exact decimal sum is 1.0; `sla` weights are rejected |
| `unused_hosts` | – | optional | `off` (default) or `idle`; whether a host without a VM draws its idle power, see [unused hosts](#unused-hosts) |
| `optimizer.population` | candidates | iff a search algorithm is configured | even integer ≥ 2 |
| `optimizer.iterations` | iterations | iff a search algorithm is configured | integer ≥ 1; `population + 3*population*iterations` ≤ 2147483647 |
| `hosts` | array of classes | yes | at most 16 classes, 1..100000 hosts in total, emitted in file order with sequential ids |
| `hosts[i].count` | hosts | yes | 1..100000 |
| `hosts[i].pes` | PEs | yes | at least 1; the total `count * pes` over all classes must not exceed 4000000; `pes * mips_per_pe` must fit a signed 64-bit integer |
| `hosts[i].mips_per_pe` | MIPS per PE | yes | 1..2147483647 |
| `hosts[i].ram_mib` | MiB | yes | 1..2147483647 |
| `hosts[i].bw_mbps` | Mb/s | yes | 1..2147483647 |
| `hosts[i].storage_mib` | MiB | yes | 1..2147483647 |
| `hosts[i].idle_w` | W | yes | 1..2147483647; the simulator refuses less than 1 W |
| `hosts[i].max_w` | W | yes | `idle_w`..2147483647; the total `count * max_w` over all classes is the power normalizer |
| `hosts[i].names` | – | optional | your own name for each host of the class, as many as `count`: letters, digits, spaces and `. _ : / -`, at most 253, each name once. Either all hosts have a name or none. Recorded in the resolved document, used by [your own placement](#compare-where-your-vms-run-now) and [`lattora placement`](#which-vm-goes-on-which-host), never by an algorithm |
| `overcommit.cpu` | – | optional | how many CPU cores a host may promise for each core it has: 1..16 with at most 2 decimals, `1` if left out; above 4 there is a warning. See [CPU overcommit](#cpu-overcommit-hosts-that-promised-more-cores-than-they-have) |
| `vms.count` | VMs | yes | 1..100000; `vms.count * total host count` ≤ 2147483647 |
| `vms.pes` | PEs | yes | non-empty non-decreasing positive list (duplicates are weights) or `{"min":a,"max":b}`, at most 4096 values |
| `vms.mips_per_pe` | MIPS per PE | yes | same shape; every value must be a multiple of 8 |
| `vms.ram_mib`, `vms.bw_mbps`, `vms.storage_mib` | MiB, Mb/s, MiB | yes | same shape |
| `vms` as an array | – | instead of `vms.*` above | the VMs themselves, 1..100000 in total; see [your own VMs and hosts](#your-own-vms-and-hosts) |
| `workload.length_seconds` | seconds | yes, unless `vms` is an array | non-empty non-decreasing integer list or `{"min":a,"max":b}` from 1 to 1440, at most 4096 values |
| `workload.utilization` | – | yes | 0.01..1 with at most 2 decimals: the part of its CPU that every VM uses all the time. The speed that a core uses is rounded up to a multiple of 8 |
| `workload.release_seconds` | seconds | yes | `0.0` exactly |

A declared `vms.<field>` maximum larger than every host class value for that field is
rejected, because such a demand could never be admitted. Every rejection is one
JSON-path-addressed sentence (for example `unknown field: hosts[0].bogus`,
`duplicate field: name`, `vms.ram_mib value 16384 exceeds every host class ram_mib (8192)`)
produced before any simulation starts, and every one of those rule sentences is
byte-identical in the Java engine and the independent Python model for the same input.
Raw parse failures are engine-specific: both report them as `invalid JSON: <engine detail>`
with no run directory created. A missing or unreadable file is an I/O error
(`IO_ERROR`, exit 1); invalid content is a configuration error (`CONFIG_ERROR`, exit 2).
Neither creates a run directory.

### Your own VMs and hosts

`vms` can be an array instead of an object. Each entry is one VM, or `count` equal VMs, and
is used exactly as written. The bundled [`known-answer-inventory`](#bundled-presets) preset
is a complete example.

| Key | Unit | Required | Limits |
| --- | --- | --- | --- |
| `vms[i].count` | VMs | optional | 1..100000, default 1 |
| `vms[i].label` | – | optional | your own name for the entry, `[A-Za-z0-9][A-Za-z0-9 ._:/-]{0,63}`; recorded in the resolved document and shown by [`lattora placement`](#which-vm-goes-on-which-host), never used by an algorithm |
| `vms[i].pes`, `ram_mib`, `bw_mbps`, `storage_mib` | PEs, MiB, Mb/s, MiB | yes | one integer, 1..2147483647, that at least one host class offers |
| `vms[i].mips_per_pe` | MIPS per PE | yes | as above, and a multiple of 8 |
| `vms[i].length_seconds` | seconds | yes | 1..1440 |

`workload.length_seconds` must be left out, because every VM has its own. VM ids follow the
order of the list, and an entry with `count` n takes n ids in a row. `FirstFit` and `BestFit`
place VMs in that order, so the order matters.

A list draws nothing at random. **Every replication is therefore the same workload**, with the
same `scenario_sha256`; only the random start of `HO`, `GA`, `RandomSearch` and `RandomRepair`
changes. More replications show how much a search varies on your inventory. They are not more
evidence about other inventories, and rules such as `FirstFit` give the same answer each time.

`lattora inventory` turns two CSV files into such a configuration:

```sh
lattora inventory --vms vms.csv --hosts hosts.csv --output scenario.json
lattora run --profile scenario --config scenario.json
```

```text
vms.csv
label,count,pes,mips_per_pe,ram_mib,bw_mbps,storage_mib,length_seconds
db,,2,3000,8192,1000,100000,120
web,2,1,2000,4096,500,20000,60

hosts.csv
count,pes,mips_per_pe,ram_mib,bw_mbps,storage_mib,idle_w,max_w
1,4,2000,16384,10000,1000000,100,200
1,2,3000,8192,10000,1000000,50,110
```

* The first row names the columns, in any order. `count` and `label` may be left out or empty;
  all other columns are needed and unknown columns are rejected. `hosts.csv` can also have the column `name`, see below.
* Cells are whole numbers in the units above, without unit names or thousands separators.
* A bad cell stops the command before anything is written, for example
  `vms.csv row 2, ram_mib: value 99999 exceeds every host class ram_mib (16384)`. Row 1 is the
  header, so row numbers match a spreadsheet.
* Equal hosts on neighbouring rows become one class. At most 16 classes are supported, so sort
  the hosts first if there are more groups than that, or give them names. Hosts of the same model that differ a little are
  other classes: give them the same numbers, the smallest of each size and typical watts.
* With the column `name`, every row is one host with your own name for it, and equal hosts become one class in any order.
* The result uses `HO`, `GA`, `FirstFit` and `BestFit`, one replication, N10/T4 and seed
  123456. Change them with `--set`, such as `--set replications=5`, or edit the file: it is an
  ordinary configuration. An existing file is only replaced with `--replace`.
* `--output -` writes the configuration to stdout, for `lattora run --profile scenario --config -`.

Without CSV files, [`lattora config new`](EXPERIMENTS.md#experiments-without-a-json-file) makes the
same kind of configuration from options. `lattora config schema scenario` lists every key with its limits.

The model is still static: every VM starts at once and runs for its
`length_seconds`, at full speed or at the part of it in `workload.utilization`. MIPS and watts are the values you supply; Lattora does not measure your
servers.

### Compare where your VMs run now

You can give Lattora the placement that you have today, or any other one that you made. It is scored, simulated and checked like
the algorithms, under the name `Given`. The answer says how many hosts and how much power it needs, and if a better one was found.

**No host may have given out more than it has.** Add up the virtual cores, the memory, the network and the disk of the VMs on
each host. If one of these sums is more than the host has, Lattora refuses the placement. Many real clusters give out more virtual cores
than they have. For those, add two numbers: see [CPU overcommit](#cpu-overcommit-hosts-that-promised-more-cores-than-they-have).

You need three CSV files. Most tools that manage VMs can export the first and the last one:

| File | One row for each | What to put in it |
| --- | --- | --- |
| `hosts.csv` | host | Its name (`name`), cores, speed of a core, memory, network, disk, and the power when idle and at full load |
| `vms.csv` | VM | Its name (`label`), cores, speed of a core, memory, network, disk, and how long it runs in the simulation |
| `now.csv` | VM | Its name (`vm`) and the name of its host (`host`) |

Three values need an explanation:

* **Speed of a core** (`mips_per_pe`): use MHz, so 2.5 GHz is `2500`. For a VM it must be a multiple of 8 and at most the speed of its host.
  If VMs have no limit of their own, use the speed of your slowest host for all of them,
  rounded down to a multiple of 8.
* **Memory and disk** (`ram_mib`, `storage_mib`) are in MiB. 64 GiB is `65536`.
* **`length_seconds`**: how long a VM runs in the simulation. Use the same number for all, for example 600. It does not change the watts.

The names in `now.csv` must be the names in the other two files, also in upper and lower case. You do not need to sort the rows:
Lattora puts equal hosts into groups by itself.

**At most 16 groups of equal hosts are possible.** Hosts of the same model often differ a little, for example by a few MiB of memory, and
are then in different groups. If you get a message about too many groups, give all hosts of the same model the same numbers:

* **Sizes** (cores, speed, memory, network, disk): the smallest value of the model. So no host gets more than it has.
* **Watts** (`idle_w`, `max_w`): a typical value of the model. The smallest one would make the watts of the answer too low.
* **A host that is almost full:** its VMs may not fit any more with the smaller sizes. Leave the real numbers for that host, so it becomes a
  group of its own.

**The names of your VMs and hosts are stored** in the configuration and in every run. If you want to share a run and nobody should see
them, use other names in all three files from the start. You cannot change them in a finished run.

This example works as it is. Copy all of it into a terminal:

```sh
cat > hosts.csv <<'END'
name,pes,mips_per_pe,ram_mib,bw_mbps,storage_mib,idle_w,max_w
esx01,16,2500,65536,10000,2000000,150,350
esx02,16,2500,65536,10000,2000000,150,350
esx03,16,2500,65536,10000,2000000,150,350
esx04,16,2500,65536,10000,2000000,150,350
END
cat > vms.csv <<'END'
label,pes,mips_per_pe,ram_mib,bw_mbps,storage_mib,length_seconds
db,8,2400,32768,1000,200000,600
web-1,2,2400,4096,500,50000,600
web-2,2,2400,4096,500,50000,600
web-3,2,2400,4096,500,50000,600
web-4,2,2400,4096,500,50000,600
batch-1,4,2400,8192,500,100000,600
batch-2,4,2400,8192,500,100000,600
END
cat > now.csv <<'END'
vm,host
db,esx01
web-1,esx02
web-2,esx02
web-3,esx03
web-4,esx03
batch-1,esx04
batch-2,esx04
END
lattora inventory --vms vms.csv --hosts hosts.csv --placement now.csv --output mine.json
lattora run --profile scenario --config mine.json
lattora compare latest
```

The run ends with this answer:

```text
Your placement (Given) uses 4 hosts and 888.0 W. The best one that was found, by HO, uses 2 hosts and 588.0 W, which saves
33.8 % of the power. GA, FirstFit and BestFit found equally good ones. It is not proven that this is the best possible one.
The watts are calculated with every VM at full CPU load and empty hosts switched off. Moving the VMs and keeping a host free
for a failure are not part of this answer.
```

`lattora compare` looks for a proof, and finds one here:

```text
Your placement (Given) uses 4 hosts and 888.0 W. The best possible one uses 2 hosts and 588.0 W, which saves 33.8 % of the
power. This is proven. The watts are calculated with every VM at full CPU load and empty hosts switched off. Moving the VMs
and keeping a host free for a failure are not part of this answer.
```

**What the answer means**

* **Best found:** the best one of the algorithms in this run. There may be an even better one.
* **Best possible, proven:** no placement of these VMs on these hosts is better. A proof is only possible for small cases, see
  [proven optimums](#comparing-algorithms-with-proven-optimums). Without one, `lattora compare` also says that nothing is proven.
* **The watts are calculated, not measured.** They come from the numbers that you gave for your hosts, with every VM at full CPU load
  all the time. Real VMs usually need less.
* **Empty hosts decide most of the saving.** By default a host without a VM is off and needs no power. If your empty hosts stay on, add
  `--set unused_hosts=idle` to `lattora inventory`. In the example nothing is saved then, because each empty host still needs 150 W.
* **The best placement can fill a host completely.** It keeps nothing free for the VMs of a host that fails, for maintenance or for growth.
  The work and the risk of moving the VMs are not part of the answer either.
* **Equally good** means the same value of the objective. With another objective than power, such a placement can use other hosts and watts.
* Better means a lower [objective](#objectives-and-normalization). That is power, unless you choose another one.

To see which VM goes on which host, by their names, use `lattora placement latest` for the best placement and
`lattora placement latest --algorithm Given` for yours.
`lattora report latest --baseline Given` compares every algorithm with yours.

**The file `now.csv`**

* The first row names the columns, in any order. It needs `vm` or `vm_id`, and `host`.
* Every VM needs exactly one row. An entry `web` with `count` 3 has the names `web-1`, `web-2` and `web-3`. If two VMs have the same
  name, use `vm_id`: the first VM in `vms.csv` is 0.
* `host_class`, `pes`, `mips_per_pe`, `ram_mib`, `bw_mbps` and `storage_mib` may be there too, and must then be right. So the file of
  `lattora placement RUN --output FILE.csv` works as it is. Remove all other columns.
* `host_id` is not needed beside `host`. If it is there, it must be the number of the host in the configuration, as in that file. This is often
  not its place in `hosts.csv`, because Lattora puts equal hosts together. So `host_id` alone is refused if your hosts have names.
* **Without names of hosts,** use `host_id` instead of `host`. It is the number of the host: the first one in `hosts.csv` is 0, and a row with
  `count` 4 is four hosts.
  All numbers change if you sort `hosts.csv` again, and a wrong number that exists gives no message. So look at a few hosts with
  `lattora placement latest --algorithm Given` before you trust the answer. With names you do not need this.
* The file is UTF-8 text with commas, at most 32 MiB. Quotes around a whole cell are fine.
* A mistake stops the command before anything runs, and the message names the row:
  `placement row 7: host esx9 is not in the list of hosts; the first is esx01, the last esx04`.
* **Your placement must fit.** If the VMs on a host need more than it has, the message names the host, what they need and what is
  there: `the VMs on host esx01 (hosts.0) need 40 CPU cores (pes), but the host has 16`. Only for CPU cores you can
  [allow more](#cpu-overcommit-hosts-that-promised-more-cores-than-they-have), and the message says how much more you need.
  If the VMs really use more CPU than the host has, you can let Lattora [calculate the overload](#an-overloaded-host-in-your-own-placement).

In a configuration, the same is `"placement": {"file": "now.csv"}` together with `"Given"` in `algorithms`. The path is relative to the
folder of the configuration. `lattora config new scenario` has the option `--placement` too. `Given` needs the same VMs in every
replication, so list your VMs, or set `replications` to 1. The run keeps a copy of your file and its hash, and the
check compares every VM of the result with that copy. The command that repeats a run gives this copy to `lattora run --placement FILE.csv`,
which reads the placement from there and not from the path in the configuration. The saved configuration still has the old path then:
what really ran is always `config/placement.csv` in the folder of the run.

### CPU overcommit: hosts that promised more cores than they have

A host with 16 cores can run VMs that have 24 cores together, because VMs rarely use all of their CPU at the same time. This is called
CPU overcommit, here 1.5:1. Lattora refuses it unless you allow it with two numbers:

```sh
lattora inventory --vms vms.csv --hosts hosts.csv --placement now.csv --set overcommit.cpu=1.5 --set workload.utilization=0.4 --output mine.json
lattora run --profile scenario --config mine.json
lattora compare latest
```

`lattora config new scenario` and `lattora run` take the same `--set`. In a configuration it is `"overcommit": {"cpu": 1.5}` and
`"workload": {"utilization": 0.4, "release_seconds": 0.0}`. Both numbers are for all hosts and all VMs.
In the [app](docs/app.md), `e` on a scenario changes them.

**Which numbers fit your servers**

* **`overcommit.cpu`** is the most that you allow on one host. To see what you have today, add up the virtual cores of the VMs on a host and
  divide by its real cores. Do not count hyper-threads as cores. OpenStack calls this limit `cpu_allocation_ratio`, but it
  [counts every hyper-thread as a CPU](https://docs.openstack.org/nova/latest/admin/cpu-topologies.html). With two threads for each core, multiply it by 2:
  a `cpu_allocation_ratio` of 4 is `overcommit.cpu` 8.
  If your own placement needs more than you allow, the message says how much, and also what a higher ratio cannot solve. Keep the ratio of your most crowded host, or the limit
  that your company uses. From 1 to 16 is possible. Above 4 you get a warning.
* **`workload.utilization`** is the part of their CPU that your VMs really use. Your monitoring has it: used MHz of all VMs divided by
  (virtual cores x MHz of a core). **Take the busiest hour of a week, not the average.** With 0.4, a VM with 4 cores of
  2400 MIPS uses 3840 of its 9600 MIPS.
* If you do not know the use, do not guess a small number. Measure it first, or stay without overcommit.

**What stays a hard limit**

* The CPU that the VMs of a host really use (cores x `mips_per_pe` x `workload.utilization`) never exceeds what the host has.
  More than that is an overload, not overcommit. No algorithm may do it. For your own placement you can let Lattora [calculate it](#an-overloaded-host-in-your-own-placement).
* The speed that a core uses is rounded up to the next multiple of 8 MIPS, because the simulated times must stay exact. So the calculated use is
  never too low, and too high by less than 8 MIPS for each core. A placement that fits a host only to the last few MIPS can therefore be refused,
  and a proven optimum is the best one for these rounded numbers.
* With `workload.utilization` 1 every VM uses all of its CPU. Then `overcommit.cpu` helps only VMs whose cores are slower than those of the
  host, and there is a warning.
* Memory, network and disk are never overcommitted.
* A VM never has more cores than its host, and never faster ones.
* A part of a core is never promised: 7 cores at 1.5 are 10, not 10.5.

**What it does to the results**

Four hosts with 16 cores each, and 12 VMs with 64 cores together. `esx01` has given out 22 of its 16 cores today. Copy these files into a
terminal, and then run the three commands above:

```sh
cat > hosts.csv <<'END'
name,pes,mips_per_pe,ram_mib,bw_mbps,storage_mib,idle_w,max_w
esx01,16,2400,131072,10000,2000000,150,350
esx02,16,2400,131072,10000,2000000,150,350
esx03,16,2400,131072,10000,2000000,150,350
esx04,16,2400,131072,10000,2000000,150,350
END
cat > vms.csv <<'END'
label,count,pes,mips_per_pe,ram_mib,bw_mbps,storage_mib,length_seconds
db,2,8,2400,32768,1000,200000,600
web,6,4,2400,8192,500,50000,600
batch,4,6,2400,8192,500,100000,600
END
cat > now.csv <<'END'
vm,host
db-1,esx01
web-1,esx01
web-2,esx01
batch-1,esx01
db-2,esx02
web-3,esx02
web-4,esx02
batch-2,esx03
batch-3,esx03
web-5,esx03
web-6,esx04
batch-4,esx04
END
```

`lattora compare` then says:

```text
Your placement (Given) uses 4 hosts and 920.0 W. The best possible one uses 3 hosts and 770.0 W, which saves 16.3 % of the
power. This is proven. The watts are calculated with every VM at the given 40 % CPU load and empty hosts switched off. Moving the VMs
and keeping a host free for a failure are not part of this answer.
```

`lattora placement` shows both sides for every host, what it promised and what the VMs use:

```text
HOST   KIND     CORES          CPU USE  MEMORY        NETWORK     DISK            POWER W
esx01  hosts.0  24/16 (150 %)  60 %     81920/131072  3000/10000  500000/2000000  270.0
      db-1, db-2, web-1, web-5
esx02  hosts.0  22/16 (138 %)  55 %     40960/131072  2500/10000  300000/2000000  260.0
      web-2, web-3, web-4, web-6, batch-1
esx03  hosts.0  18/16 (112 %)  45 %     24576/131072  1500/10000  300000/2000000  240.0
      batch-2, batch-3, batch-4
```

**What Lattora does not know.** All VMs use the same part of their CPU all the time. In reality some are busy while others sleep, and the busy
moments can come together. Then VMs wait for a core. **Lattora does not simulate this waiting, the busy moments or the cost of switching
between VMs.** Zero SLA violations in a result with overcommit do not mean that your VMs stay as fast. So a higher ratio nearly always looks better
here than it is: it needs fewer hosts, and the price is not shown. Use the results to compare placements at a ratio that already works for you,
not to find out which ratio is safe.

**For all algorithms and checks it means the same.** `FirstFit`, `BestFit` and the searches fill hosts up to `overcommit.cpu`. The power, the utilization objective
and the energy use the CPU that the VMs really use. `BestFit` measures the free cores against the promised ones. The proven optimum of `lattora compare`,
the repeated searches and the independent check use the same two numbers. Runs without them have the same files, numbers and hashes as before 2.12.0.

The simulator gives every VM the speed that it uses, on `VmSchedulerTimeShared` hosts. A dynamic experiment refuses `overcommit`.
The key is only recorded when it is above 1. A run with overcommit, or with less than full CPU use, has `scenario_schema_version` 4 instead of 3.
Older versions than 2.12.0 refuse to show or check it, because they would call its CPU use full.

### An overloaded host in your own placement

If the VMs of a host really need more CPU than it has, the host is overloaded: together they get less than they need. Lattora refuses such a placement
unless you allow it with one more number. Then it calculates which hosts are too full and by how much, and shows what the best placement
*without* overload needs. With the files of the example above:

```sh
lattora inventory --vms vms.csv --hosts hosts.csv --placement now.csv --set overcommit.cpu=1.5 --set workload.utilization=0.8 --set placement.cpu_overload=1.1 --output busy.json
lattora run --profile scenario --config busy.json
```

`inventory` lists the overloaded hosts already before any run, the worst first, and the run ends with this answer:

```text
Your placement (Given) overloads 1 of 4 hosts: the VMs on esx01 need 110 % of its CPU. They get 90 % of what they
need, and work that runs all the time takes up to 1.1 times as long, if all of them slow down equally. The watts and
energy of this placement are not calculated, because an overloaded host would look cheaper than it is. The best
placement without overload that was found, by HO, uses 4 hosts and 1,240.0 W. GA, FirstFit and BestFit found equally
good ones. It is not proven that this is the best possible one. The watts are calculated with every VM at the given 80
% CPU load and empty hosts switched off. Moving the VMs and keeping a host free for a failure are not part of this
answer.
```

**What the numbers mean**

* **110 %** is what the VMs of the host need, compared with what it has. It is rounded up, so 100.1 % is shown as 101 %.
* **A host at its limit only through the rounding.** In a run, the speed that a core uses is rounded up to a multiple of 8 MIPS. With many small VMs, this alone can
  put a host above 100 % that really fits. Such a host is never called overloaded: the answer says that it is at its limit only through the rounding, and
  what its VMs really need, for example 99.75 %. Lattora still cannot simulate the placement, so you need the key for it too. The percentages here are
  without this rounding, and the limit of the key is with it, so it can be a little higher.
* **"They get 90 %"** and **"1.1 times as long"** are true only if all VMs of the host slow down equally. Real systems use shares and priorities, so
  some VMs lose more and others nothing.
* **Services do not finish later.** A web server or a database runs all the time. On an overloaded host its users wait. "Takes longer" is only
  the whole truth for work that has an end.
* The use is the same for all VMs all the time, as in every scenario. A host that needs 90 % on average can still be overloaded at some moments.

**Why there are no watts for such a placement.** One host at 130 % needs less power than two hosts that have enough CPU, because it does the work
more slowly or not at all. That would look like a saving, and it is none. So an overloaded placement has no watts, no energy and no objective, no table or
chart shows watts or energy for it, and `lattora report --baseline Given` is refused. `lattora compare` proves the best placement without overload.

**The rules**

* `placement.cpu_overload` is from 1 to 4. With 1, or without it, nothing changes. If no host is overloaded, your placement is simulated and compared as always.
* It is only for `Given`. No algorithm ever overloads a host.
* The other limits stay: `overcommit.cpu` for the promised cores, memory, network, disk, and no VM with more or faster cores than its host.
* If something is not allowed, the message names the smallest numbers that are, for all hosts together.
* If all hosts together have too little CPU, no placement without overload can exist. `inventory` says so, and `lattora run` stops with the code `INFEASIBLE` before
  anything runs. Both list your overloaded hosts, and with `--json` all of them are in `overloaded_hosts`. If only the
  rounding is too much for all hosts together, the run stops in the same way, and the message says that and what the VMs really need.

`lattora placement RUN --algorithm Given` shows the overloaded hosts first, the worst at the top, and then the others with their `CPU USE`, at most 30 hosts together. In the evidence, the case has the status `OVERLOADED`, `run.json` counts it
in `overloaded_cases`, and `analysis/overloaded_hosts.csv` has the needed and the available MIPS of each such host, and the need without the rounding in hundredths of a MIPS. The check calculates them
again from your file. A run with this key has `scenario_schema_version` 5, and versions before 2.14.0 refuse to show or check it.

### Draw order and seed identity

Hosts and listed VMs are emitted verbatim and consume no randomness. Each sampled VM `i`
draws, from the `scenario` stream derived from `(master_seed, "scenario", name, replication)`:
`pes`, `mips_per_pe`, `ram_mib`, `bw_mbps`, `storage_mib`, each as
`values[nextInt(values.size())]`. From the independent `workload` stream it draws
`length_seconds`, and its cloudlet length is `mips_per_pe * workload.utilization * length_seconds` MI, with the used speed rounded up to a multiple of 8. The
`optimizer` seed additionally includes the algorithm name, so all algorithms of one
replication share identical inputs and differ only in search randomness.

Two identities with the same `master_seed` never collide across the frozen, stress and
configured phases, and paired reproductions of the same document are byte-identical
apart from `run_id` and measured wall-clock columns.

### Units and numerical constraints

* `length_seconds` is the cloudlet's simulated service time: the length is
  `mips_per_pe * length_seconds` MI and a VM executes one cloudlet at `mips_per_pe` (both times `workload.utilization`), so an
  isolated reference takes exactly that many seconds (the frozen `cloudlet.duration.seconds`
  relation). The evidence column is `horizon_s`.
* `vms.mips_per_pe` values must be multiples of 8. The simulator advances events in
  exactly representable 0.125 s intervals and truncates processed MI; values that are not
  multiples of 8 lose progress per event, so measured isolated references would no longer
  equal the declared workload length. The frozen protocol's own `1000/2000/3000` MIPS
  values satisfy this. The engine additionally refuses to build a specification whose
  measured reference differs from the declared length.
* Host power is linear from `idle_w` to `max_w` over the host's **own** total MIPS
  (`pes * mips_per_pe`), so heterogeneous host classes are physically consistent. The
  frozen profiles stay byte-identical because their single class is 16 x 3000 = 48000 MIPS.
* `hosts[i].mips_per_pe` only gates VM admission (`vms.mips_per_pe` may not exceed the
  host's); the cloudlet's execution rate is the VM's own per-PE MIPS.

## Algorithms and controls

Nine algorithms and [your own placement](#compare-where-your-vms-run-now) run through the same engine, evidence and validation path. `HO`, `GA`,
`FirstFit` and `BestFit` are the default; add the others by name in `algorithms`.

| Name | How it places | VM order | Repair when the wanted host is full | Evaluations per case |
| --- | --- | --- | --- | --- |
| `HO` | Hippopotamus Optimization population search | VM id | cheapest feasible host | `N + 3NT` |
| `GA` | genetic algorithm population search | VM id | cheapest feasible host | `N + 3NT` |
| `FirstFit` | first host that fits | VM id | none | 1 |
| `BestFit` | host with the least mean residual capacity | VM id | none | 1 |
| `Greedy` | host that adds the least objective cost | VM id | none | 1 |
| `GreedyDecreasing` | as `Greedy` | total MIPS, then RAM, largest first; VM id on ties | none | 1 |
| `RandomSearch` | independent random candidates, best kept | VM id | cheapest feasible host | `N + 3NT` |
| `RandomRepair` | independent random candidates, best kept | VM id | random feasible host | `N + 3NT` |
| `RuleStartHO` | `HO` started from the four simple rules, without repeated requests | VM id | cheapest feasible host | `N + 3NT` |
| `Given` | your own placement, read from a file | – | none: it must fit | 1 |

`N` is `optimizer.population` and `T` is `optimizer.iterations`. A search candidate names a
wanted host for every VM, starting from uniform random draws (`RuleStartHO` also starts from the rules); repair picks another host only
where the wanted one is full. Equal hosts are resolved to
the lowest id. Every run records these definitions and its budgets in
`run.json` under `algorithm_definitions`, so a result says what was actually compared.

The pairs isolate one difference at a time:

* `RuleStartHO` against `HO`: same equations and budget, different start and no repeats.
* `HO` or `GA` against `RandomSearch`: same budget and repair, but no learning between
  candidates. What remains is the value of the search itself.
* `RandomSearch` against `RandomRepair`: same budget and candidate distribution (each has its
  own optimizer seed), different repair.
* `Greedy` against `GreedyDecreasing`: same rule, different VM order.

### RuleStartHO

`RuleStartHO` is `HO` with two changes that are not in the paper:

1. **Start.** The first four members are the placements of `FirstFit`, `BestFit`, `Greedy` and
   `GreedyDecreasing`. A rule that places nothing, or repeats an earlier rule's placement, leaves a random
   member. Each start member costs one evaluation. With `N = 2` only the first two rules are used.
2. **No repeats.** A later proposal that wants exactly the hosts a current member wants gets one random
   VM redrawn, up to three times, before repair.

Everything else, including the budget, is `HO`. With `N` of at least 4 its result is never worse than any of the
four rules under the chosen objective.

### What the HO search adds

Measured on synthetic workloads only; method, seeds, every change tried and all results are in the
[study](docs/ho-improvement.md).

* **`RuleStartHO` against `HO`:** 2.6% better at N10/T4 (95% interval 2.1% to 3.0%) and 0.8% better at N20/T20 (0.5%
  to 1.0%), over 360 held-out workloads in six families.
* **At N10/T4 most of that gain comes from the start, not from the HO equations.** Where HO is weak, the rules supply the answer:
  `GreedyDecreasing`, with one evaluation, beat HO in 54 of 60 weighted workloads on mixed hosts at N10/T4, and in all
  60 on identical hosts at both budgets. On identical hosts `RuleStartHO` then hardly improved on the best rule.
* **GA with the same start is close.** `RuleStartHO` was 3% better on average, but nearly all of that comes from one
  family (mixed hosts, power objective, 16% to 19%). Without it the difference is 0.5% at N10/T4 and nothing at N20/T20.
  GA was better on tight RAM at N20/T20, by 0.5%, and it needed 29% to 84% of the time.
* **`HO` against `GA`:** HO was 14% better at N10/T4 and 9% at N20/T20. With the power objective most of this is repair, not learning: the
  defence step sends most genes to the first or last host, those fill up, and the repair packs the rest.
* **The default split of the tries is not good for GA.** With 1,220 tries on three kinds of mixed hosts, GA needed 2.0% to 18.5% less power with population 4 than
  with 20. HO's lead over GA in the six families was 9.4% with the defaults and 7.3% with the best setting of both. You can [test this for your own hosts](#find-the-best-method-and-setting).

### Cases without a placement

An algorithm can fail to place every VM, whether or not a placement exists. That case is recorded
with `status = NO_PLACEMENT`, `error_code = ALGORITHM_NO_FEASIBLE_PLACEMENT`, empty outcome
columns and no simulation, and the campaign continues. `no_placement_cases` in `run.json`
and `no_placement` in `analysis/summary.csv` count them, and means cover placed cases only.
The validator re-derives each constructive rule, so a recorded failure of `FirstFit`,
`BestFit`, `Greedy` or `GreedyDecreasing` is checked and not merely believed. The frozen
profiles still stop on such a case.

## Find the best method and setting

Which of `HO`, `GA` and `RuleStartHO` is best for VMs and hosts like yours, does another population help, or is a simple rule enough? A `tuning` run answers that:

```sh
lattora run --profile tuning --preset heterogeneous-hosts --set replications=30 \
  --set 'algorithms=["HO","GA","RuleStartHO"]' --set optimizer.population=20 --set optimizer.iterations=20
```

It takes about a minute and ends with an answer in words:

```text
Use HO with population 20 and 20 iterations, the default.
On 30 workloads that the choice had not seen, neither HO with population 38 and 10 iterations nor RuleStartHO
with population 10 and 40 iterations nor the best simple rule FirstFit was reliably better.

How sure is that?
  A small gain can stay hidden with 30 workloads, but nothing that was compared is a reason to change.

To use it
  lattora run --profile scenario --preset heterogeneous-hosts --set replications=30 --set 'algorithms=["HO"]' --set optimizer.population=20 --set optimizer.iterations=20

Settings, chosen on the first workloads and tested on the others
  HO           population 38 with 10 iterations looked best of its populations in the choice, but in the test
      it is not reliably better or worse than its default
  GA           population 4 with 101 iterations needs 9.2 % less power than its default (3.2 to 14.8 %)
  RuleStartHO  population 10 with 40 iterations looked best of its populations in the choice, but in the test
      it is not reliably better or worse than its default

Methods
  Of the tuned algorithms HO, GA and RuleStartHO, RuleStartHO with population 10 and 40 iterations was the
  best in the choice. On the other workloads it is not reliably better or worse than HO with its default; it
  needs 8.5 % less power than the best simple rule FirstFit (8.4 to 8.6 %). HO with its default needs 8.3 %
  less power than the best simple rule FirstFit (7.3 to 8.5 %).

What it cost
  762,120 tries in 87 s: 544,080 for the choice and 218,040 for the test.
  The numbers in brackets say where the real difference most likely is. This holds for workloads like these. A
  setting that was not tried can be better.
```

**What it does.** A setting that looks best on some workloads is often only lucky there. So Lattora works with two separate sets of workloads. It
chooses on the first set, writes the choice down, and tests only that choice on the second set. The second number is the one to believe.

* The configuration is an ordinary scenario, from `--preset` or `--config`. `optimizer` is the *default*: the setting that you would use without tuning.
  Lattora recommends something else only if it was reliably better in the test than what it replaces, or if it placed more workloads. Then the answer also says how much
  power that costs or saves.
* `replications` is the number of workloads for the choice, and again for the test. At least 10 are needed. 30 is a good number: a real gain of 12% was found in
  all of 200 samples of 30 workloads, but only in 72 of 200 samples of 10.
* `HO`, `GA` and `RuleStartHO` are tuned, if they are in `algorithms`. The simple rules always take part. `RandomSearch` and `RandomRepair` take part if you name them, but have
  nothing to tune. The first algorithm in the [order of Lattora](#algorithms-and-controls), usually `HO`, is the one that the others have to beat.
* Every population gets the same number of tries as the default, so a smaller one gets more iterations. Lattora tries about five populations around the default.
  `--populations 4,10,20` chooses them. One that cannot use at least 90% of the tries is refused, with the nearest that can.
* The VMs must be [ranges](#configuration-document), not a list of your own VMs: from one list there is only one workload, and no second one to test on. `Given`
  is refused for the same reason.

**Before the start**, `--dry-run` shows the number of runs, cases and tries, the minutes and the disk, also in one sentence (`summary`). The time is only a rough guess. A big one needs
`--yes` with `lattora start`. This takes a second or two for every size, because only a small part of the workloads is drawn for it. If there are many, the run draws them all first. That can take minutes,
and it can be stopped. All this is fixed before the first run and kept in `plan.json`: the two sets, the settings and the rules of the choice, the test and the recommendation.

**What is compared.** The default, the tuned algorithm that was best in the choice, the chosen setting of the first algorithm and the best simple rule are each compared with each other. The chosen
settings of the other algorithms are only compared with their own defaults, and `RandomSearch` and `RandomRepair` with nothing. If one of these two had
a better mean in the test, the answer says so. If no other population looked better in the choice, none is tested, and the answer says that too.

**Every test needs new workloads.** If a tuning run in the same results folder has tested on the same workloads before, for example with other `--populations`, the answer and the report
say that the test is not new. Use another `--set master_seed=NUMBER` for a new test.

**Runs that cannot be checked.** Lattora believes only runs that `lattora results show` accepts. An earlier run cannot be checked if it was changed or moved, if it comes from another version, if it was
lost during its test, or if it was deleted but an earlier run of the same experiment names it. Nobody knows what such a run has tested. So the answer names it, says that it is not known if the test is new,
and is no longer called very sure. A run that was moved, lost or made by another version is only named if its workloads are the same, as far as its record can still be read.

If such a run has ended and you know that it has not tested on these workloads, move its folder out of the results folder. Otherwise use a new seed. A damaged run is named by every later run in this folder,
with every seed, because nobody can read which one it used. With a seed that you have never used before, you know that it has not tested on these workloads. If you do not know that and move it away all
the same, the next answer can say "Very sure" although it is not known if its test is new.

**Two runs at the same time.** A run looks for others twice: at its start and directly before its test. A run that still works on the same workloads with another plan or engine is named as not checked, because
it has tested on them or will do so soon. If two such runs work at the same time, the one that starts later always names the other. The first one names the later one only if that has started
before the test of the first one. A run of the same experiment is not named while it works.

`--dry-run` looks for one second, and a run for ten seconds each time. A run for which there was no time counts as not checked. So with about a hundred earlier runs on the same workloads, `--dry-run` can name
more of them than the run itself.

**The same experiment twice**, with the same plan and the same engine, is no second test: it makes the same choice and the same test. The numbers stay as good as they were, but two such runs prove no more
than one. So the answer names the earlier run and says that this one adds no new evidence. Every warning that can still be checked stays. If the engine has changed since then, for example because you have
changed an algorithm, it is another experiment on the same workloads, and its test is not new. From a source checkout, the engine is only known after the build, so `--dry-run` says both.

**Afterwards** `lattora report RUN` has every setting and every comparison, with the [rules of all reports](EXPERIMENTS.md#turn-a-run-into-a-report). They are corrected together, because more
comparisons find more by chance. `lattora validate RUN --replay` repeats every search. The checker makes the plan, the choice, the test with its intervals and the recommendation again with its own code.
Each part, such as `tuning/N10T40` for population 10 and 40 iterations, is an ordinary scenario run that `validate`, `compare` and `report` take too.

**What it cannot say**

* That nothing better exists. It has tried a few populations with one number of tries. More tries often help more than another population.
* That the test was new. Lattora looks only in the results folder of the run, and only until the test starts, and writes what it finds as `tested_before`, `same_experiment_as` and `not_checked` into `runner.json`.
  The checker demands that these entries are there, but cannot prove them: somebody can have moved other runs away, or tested somewhere else.
* That the times are right. Everything else in `runner.json` that a command shows is compared with the other files of the run. The times stand only there. A hash of the whole
  record (`record_sha256`) shows if a value was changed later, but whoever makes a new hash can change them.
* Anything about other hosts or VMs. The answer holds for workloads that are drawn like these.
* That two methods are equal. "Not reliably better" means that the test found no proof.
* That nobody has tried other seeds before. Lattora warns if another tuning run in the same folder has tested on the same workloads. Then take a new
  seed, such as `--set master_seed=2`. Do not repeat a run with new seeds until something wins.

A run that ends early, for example by a time limit, has no answer.

## Which VM goes on which host

`lattora placement RUN` shows one case of a finished scenario run: every host that is in use with
its VMs, its reserved cores, memory, network and disk, and its predicted power. It also says how many hosts
are in use and which are empty. It reads the recorded files, searches nothing and writes nothing.

```sh
lattora placement latest
lattora placement RUN --algorithm FirstFit --replication 0
lattora placement RUN --output placement.csv
```

* **Which case:** without options it is the one with the best value of the objective, and the first one in the order of the run if several
  have the same value up to rounding (the last digits can differ). The answer names the others. The same value does not mean the same placement.
* **Best of the run is not the best possible.** `lattora compare RUN` shows if a better placement is possible, where it can
  [prove the optimum](#comparing-algorithms-with-proven-optimums).
* **Several replications:** listed VMs are the same in each replication, so all cases are compared. Drawn VMs
  are others each time, so there is no best replication. Then you see replication 0, or the one of `--replication`.
* **Names:** a VM has its `label`. An entry `web` with `count` 3 gives `web-1`, `web-2` and `web-3`, in the order of the VM
  ids. A VM without a label is `vm-ID`, such as `vm-0`. If a name occurs twice, the id is added: `web (id 4)`.
* **Hosts:** a host has its name from the configuration, or else its number from 0. **Kind of host:** `hosts.0` is the first entry of `hosts` in the configuration, as in `--set hosts.0.count=8`.
* **Big runs:** at most 30 hosts with together 200 VMs are shown, and the answer says so. `--output FILE.csv` writes
  one row for each VM: `vm_id`, `vm`, `host_id`, `host` if the hosts have names, `host_class` and what the VM needs. This file can be used as `--placement` for the same VMs and hosts. An existing file is only replaced with `--replace`,
  and a file inside a run never.
* An algorithm that placed nothing gives the error `NO_PLACEMENT`. It names the replications and the algorithms that have a placement.

`lattora results show RUN` has the hosts in use for each algorithm, as a range if the replications differ.
**This is what a placement uses, not the smallest number that is possible.** The objective is power or CPU use, not the number of hosts,
and with `unused_hosts` `idle` an empty host saves nothing.

Only scenario runs have this command. In a dynamic run VMs move over time; there `most_hosts_in_use`
in `lattora results show RUN --json` is the most hosts in use at once.

## Comparing algorithms with proven optimums

`lattora compare DIRECTORY` validates one completed scenario run, then writes a new
`compare-*` directory in the results library (or `--output-dir`) and leaves the run
untouched:

| File | Content |
| --- | --- |
| `report.md` | findings, algorithm and pair tables, limits; also printed |
| `references.csv` | per replication: `PROVEN`, `UNKNOWN` or `INFEASIBLE`, the proof method, the optimum and explored states |
| `cases.csv` | per case: score, gap, evaluations until the best score, feasible candidates, time |
| `algorithms.csv`, `pairs.csv` | totals per algorithm; better, equal, worse and unplaced counts per pair on identical workloads |
| `comparison.json` | source run id and manifest hash, state limit, algorithm definitions, file hashes |

The optimum comes from an exact branch and bound in `scripts/placement_reference.py`, which
uses integer arithmetic and no engine result. Instances with at most 100,000 possible
assignments are also checked by plain enumeration. The search stops after `--state-limit`
states (default 20000) and then reports `UNKNOWN`; instances above 20,000 host-VM pairs are
`UNKNOWN` without an attempt. **A gap is reported only against a proven optimum.** The
report also says when a simple rule was never beaten.

Counts are descriptive for the configured workloads. They are not a significance test, and
the recorded time includes writing the evaluation trace.

## Objectives and normalization

The objective is part of the configuration, is versioned in the resolved document and the
effective map, and is recorded on every case and summary row. All components are
dimensionless and minimized; `objective_version = 1` fixes the definitions below.

| Choice | Search ranks a placement by | Weight vector |
| --- | --- | --- |
| `power` (default) | predicted steady watts | `(1, 0)` |
| `utilization` | largest reserved MIPS fraction on any host | `(0, 1)` |
| `weighted` | `w_power * normalized_power + w_utilization * peak_utilization` | declared, exact sum 1.0 |
| `sla` | rejected as unsupported | – |

For a placement, `reserved_h` is the sum of the reserved MIPS of every VM on host `h` (with a `workload.utilization` below 1,
the MIPS that it uses) and
`f_h = reserved_h / (pes_h * mips_per_pe_h)`. By default only hosts with `reserved_h > 0`
contribute their idle power:

```text
predicted_power_w = sum over used hosts [ idle_w_h + (max_w_h - idle_w_h) * f_h ]
normalized_power  = predicted_power_w / sum over all hosts (max_w_h)
peak_utilization  = max over all hosts f_h
objective_score   = w_power * normalized_power + w_utilization * peak_utilization
```

`predicted_power_w` is steady reserved power, never simulated energy. The power
normalizer is the sum of every host's `max_w`, so the predicted power is in `(0, 1]` and
a placement that concentrates load on a small host can score worse than one that spreads
it over a large host. Search compares `objective_score`, then predicted power, then genes,
then candidate creation order. `FirstFit` and `BestFit` remain
objective-agnostic planners but are scored under the configured objective; the two greedy
rules minimize the cost they add under it.

### Unused hosts

By default a host without a VM is switched off and draws nothing. That is only fair if you
really switch empty servers off. `"unused_hosts": "idle"` keeps every host on for the whole run:

* `predicted_power_w`, and with it the objective, adds `idle_w` for every host without a VM.
  The normalizer stays the sum of all `max_w`.
* `observed_energy_j` adds `idle_w * horizon_s` for the same hosts. CloudSim switches unused
  hosts off, so Lattora adds this part after the simulation, over the same horizon.
* `Greedy`, `GreedyDecreasing` and the repair of `HO`, `GA` and `RandomSearch` no longer count
  idle power as the price of using an empty host.
* The validator and the proven optimum in `lattora compare` use the same setting.

The setting is recorded in `config/resolved.json`, in `effective.properties` as
`power.unused_hosts` and in the scenario text as `power_policy`, so the same VMs and hosts have
a different `scenario_sha256` under each setting.

The two hosts of `known-answer-tradeoff` (10-20 W and 100-200 W, 30 s) show both settings for
the same placements:

| Placement | `off` | `idle` |
| --- | --- | --- |
| `[0,0]`, the small host is full | 20 W, 600 J | 20 + 100 = 120 W, 600 + 100*30 = 3600 J |
| `[1,1]`, the large host is one third full | 133.33 W, 4000 J | 133.33 + 10 = 143.33 W, 4000 + 10*30 = 4300 J |

What depends on this setting:

* **Savings from packing VMs onto fewer hosts exist only with `off`.** With `idle` the idle power
  is the same for every placement, and only the extra power per MIPS of each host counts.
* If all hosts are equal, `idle` gives every placement the same power. The `power` objective then
  cannot rank placements, and every algorithm that places all VMs ties.
* Watts, joules and gaps in percent under one setting must not be compared with the other.
* Feasibility, utilization and SLA results, and what `FirstFit`, `BestFit` and `RandomRepair`
  try, do not change.

Neither setting includes the time or energy to boot or shut down a server.

SLA optimization is recognized in the schema but rejected before execution with
`objective.kind sla is unsupported: constant full utilization predicts zero SLA violations
for every feasible placement; use power, utilization or weighted until a contention model
is supported`. The constant-full-utilization model has no contention or queueing term, so
an SLA objective would not change any placement. `objective.weights.sla` is rejected for
the same reason. This is an explicit limitation, not a fabricated variation.

Predicted and observed quantities are separate evidence columns. `predicted_*` and
`normalized_*` are computed from the plan before simulation; `observed_utilization`,
`observed_energy_j`, `observed_energy_kwh`, `observed_sla_*` and the completion counters
come from the CloudSim run, plus the idle energy of [unused hosts](#unused-hosts) if they stay
on. `observed_utilization` is the integrated busy MIPS-seconds
over total MIPS-seconds across the horizon; it is not the reserved peak used by the
objective. `simulations` counts executed cases and `search_simulations` counts simulation
re-executions inside search (always 0: search evaluates placements, it does not simulate
candidates).

## Supported simulator models

This is the model without [CPU overcommit](#cpu-overcommit-hosts-that-promised-more-cores-than-they-have) and with full CPU use.

* `VmSchedulerSpaceShared` and `CloudletSchedulerSpaceShared`, one cloudlet per VM, same
  PE count as its VM, full constant CPU/RAM/bandwidth utilization, no file-transfer delay.
* Static reservation admission in five dimensions: PEs, MIPS, RAM, bandwidth, storage.
  A VM is admitted only where the cumulative reservation fits and its per-PE MIPS does not
  exceed the host's.
* No migrations, no overcommit, one simultaneous release at the first event time
  (`release_s = 0.125`), censor at ten times the longest reference, SLA threshold 1.10.
* CPU use is constant: every VM uses all of its CPU, or the part in `workload.utilization`, from start to end.

> Only constant full utilization (1.0), one cloudlet per VM, VmSchedulerSpaceShared, CloudletSchedulerSpaceShared, no migrations, no overcommit, a single simultaneous release and a linear idle-to-max power curve over the host's own total MIPS are simulated. PE, MIPS, RAM, bandwidth and storage limits are static reservation admission checks; they are not simulated network or storage contention.

With `overcommit.cpu` above 1 or `workload.utilization` below 1, `model_limits` in `run.json` has this text instead:

> Every VM uses the same constant part of its CPU (workload.utilization) all the time, rounded up to a multiple of 8 MIPS for each core. A host may promise up to overcommit.cpu times its cores to VMs (VmSchedulerTimeShared), but they never need more CPU than it has. Short peaks, waiting for a core and the cost of switching between VMs are not simulated, so real VMs may be slower. Only one cloudlet per VM, CloudletSchedulerSpaceShared, no migrations, a single simultaneous release and a linear idle-to-max power curve over the host's own total MIPS are simulated. PE, MIPS, RAM, bandwidth and storage limits are static reservation admission checks; they are not simulated network or storage contention.

## Feasibility classes

Every replication is classified before its cases run, from regenerated inputs
(`feasibility` in `run.json`), and the same classification is recomputed by the
independent validator:

| Class | Meaning | Effect |
| --- | --- | --- |
| `CONSTRUCTIBLE` | A fixed witness rule placed every VM, so a placement exists. | The replication runs. The rule is recorded in `feasibility[].witness`. |
| `UNPROVED` | The summed demand fits, but no witness rule placed every VM. A placement may or may not exist. | The replication runs. `feasibility[].reason` says where round robin failed, and every algorithm that finds nothing is recorded as `NO_PLACEMENT`. |
| `INFEASIBLE_PROVED` | A necessary condition already fails: total VM demand exceeds total host capacity in `pes` (as many as the hosts may promise), `mips` (what the VMs use), `ram_mib`, `bw_mbps`, `storage_mib` order, or a VM's per-PE MIPS exceeds the largest host class value. | The run stops before simulating that replication with `SCENARIO_INFEASIBLE` and the proof sentence. |

Only a proof stops a replication. The witness rules are tried in this order and the first
one that places every VM is recorded. They use the same admission checks as the planners
and never influence an algorithm.

| `witness` | Rule |
| --- | --- |
| `round_robin` | VM `i` on host `i mod hostCount` |
| `first_fit` | VMs and hosts in id order, first host that fits |
| `first_fit_decreasing_pes`, `_mips`, `_ram_mib`, `_bw_mbps`, `_storage_mib` | largest VM first in that dimension, slowest hosts first, so fast hosts stay free for the VMs that need them |

A completed run can therefore contain no placement at all. `no_placement_cases` in
`run.json`, the runner's last line, the app and `lattora compare` all say so.
`lattora compare` can also prove that a small `UNPROVED` workload has no placement.

## Bundled presets

`known-answer-feasible`, `known-answer-tight`, `known-answer-tradeoff`,
`known-answer-infeasible` and `known-answer-inventory` are minimal known-answer instances (`master_seed` 123456, one
replication, N10/T4).

```json
{
  "config_version": 1,
  "name": "known-answer-feasible",
  "master_seed": 123456,
  "replications": 1,
  "algorithms": ["HO", "GA", "FirstFit", "BestFit"],
  "optimizer": {"population": 10, "iterations": 4},
  "hosts": [{"count": 2, "pes": 8, "mips_per_pe": 3000, "ram_mib": 16384, "bw_mbps": 4000, "storage_mib": 40000, "idle_w": 100, "max_w": 200}],
  "vms": {"count": 2, "pes": [1], "mips_per_pe": [3000], "ram_mib": [2048], "bw_mbps": [1000], "storage_mib": [10000]},
  "workload": {"length_seconds": {"min": 30, "max": 30}, "utilization": 1.0, "release_seconds": 0.0}
}
```

```json
{
  "config_version": 1,
  "name": "known-answer-tight",
  "master_seed": 123456,
  "replications": 1,
  "algorithms": ["HO", "GA", "FirstFit", "BestFit"],
  "optimizer": {"population": 10, "iterations": 4},
  "hosts": [{"count": 2, "pes": 2, "mips_per_pe": 3000, "ram_mib": 8192, "bw_mbps": 2000, "storage_mib": 20000, "idle_w": 100, "max_w": 200}],
  "vms": {"count": 2, "pes": [2], "mips_per_pe": [3000], "ram_mib": [8192], "bw_mbps": [2000], "storage_mib": [20000]},
  "workload": {"length_seconds": {"min": 60, "max": 60}, "utilization": 1.0, "release_seconds": 0.0}
}
```

```json
{
  "config_version": 1,
  "name": "known-answer-infeasible",
  "master_seed": 123456,
  "replications": 1,
  "algorithms": ["HO", "GA", "FirstFit", "BestFit"],
  "optimizer": {"population": 10, "iterations": 4},
  "hosts": [{"count": 1, "pes": 4, "mips_per_pe": 3000, "ram_mib": 4096, "bw_mbps": 1000, "storage_mib": 10000, "idle_w": 100, "max_w": 200}],
  "vms": {"count": 2, "pes": [1], "mips_per_pe": [3000], "ram_mib": [4096], "bw_mbps": [1000], "storage_mib": [10000]},
  "workload": {"length_seconds": {"min": 60, "max": 60}, "utilization": 1.0, "release_seconds": 0.0}
}
```

`known-answer-tradeoff` is the hand-checkable power/utilization conflict. Host 0 is a
small, cheap 2-PE host (`10 -> 20 W`); host 1 is a large, expensive 6-PE host
(`100 -> 200 W`). Two 1-PE/3000-MIPS VMs run for 30 s. Putting both on host 0 minimizes
predicted power (`20 W`) but reserves 100% of its MIPS; putting both on host 1 raises
predicted power to `133.33 W` but reserves only one third. FirstFit and BestFit are not
configured so the comparison stays within the two search planners.

```json
{
  "config_version": 1,
  "name": "known-answer-tradeoff",
  "master_seed": 123456,
  "replications": 1,
  "algorithms": ["HO", "GA"],
  "optimizer": {"population": 10, "iterations": 4},
  "objective": {"kind": "power"},
  "hosts": [
    {"count": 1, "pes": 2, "mips_per_pe": 3000, "ram_mib": 8192, "bw_mbps": 2000, "storage_mib": 20000, "idle_w": 10, "max_w": 20},
    {"count": 1, "pes": 6, "mips_per_pe": 3000, "ram_mib": 8192, "bw_mbps": 2000, "storage_mib": 20000, "idle_w": 100, "max_w": 200}
  ],
  "vms": {"count": 2, "pes": [1], "mips_per_pe": [3000], "ram_mib": [2048], "bw_mbps": [1000], "storage_mib": [10000]},
  "workload": {"length_seconds": {"min": 30, "max": 30}, "utilization": 1.0, "release_seconds": 0.0}
}
```

Changing only `objective` on that document selects a different placement. The power
normalizer is `20 + 200 = 220 W`, so both variants below are independently reconstructable
from the components (`observed_utilization` is `0.25` in every row):

| Objective | Placement (`host_id` per VM) | `predicted_power_w` | `peak` | `normalized_power` | `objective_score` | `observed_energy_j` |
| --- | --- | --- | --- | --- | --- | --- |
| `power` | `[0, 0]` | `20.0` | `1.0` | `0.090909...` | `0.090909...` | `600.0` |
| `utilization` | `[1, 1]` | `133.333...` | `0.333333...` | `0.606060...` | `0.333333...` | `4000.0` |
| `weighted` `power=0.4, utilization=0.6` | `[1, 1]` | `133.333...` | `0.333333...` | `0.606060...` | `0.442424...` | `4000.0` |
| `weighted` `power=0.7, utilization=0.3` | `[0, 0]` | `20.0` | `1.0` | `0.090909...` | `0.363636...` | `600.0` |

The weighted rows are `w_power * normalized_power + w_utilization * peak`; for
`0.4/0.6`, `[1,1]` scores `0.4*0.606060 + 0.6*0.333333 = 0.442424`, below `[0,0]`'s
`0.636364`. For `0.7/0.3`, the ordering reverses. No objective is "better" in the
scientific sense: the table is a descriptive tradeoff, and all observed outcomes remain
recorded next to the predictions.

```json
{
  "config_version": 1,
  "name": "known-answer-inventory",
  "master_seed": 123456,
  "replications": 1,
  "algorithms": ["HO", "GA", "FirstFit", "BestFit"],
  "optimizer": {"population": 10, "iterations": 4},
  "hosts": [
    {"count": 1, "pes": 4, "mips_per_pe": 2000, "ram_mib": 16384, "bw_mbps": 10000, "storage_mib": 1000000, "idle_w": 100, "max_w": 200},
    {"count": 1, "pes": 2, "mips_per_pe": 3000, "ram_mib": 8192, "bw_mbps": 10000, "storage_mib": 1000000, "idle_w": 50, "max_w": 110}
  ],
  "vms": [
    {"label": "db", "pes": 2, "mips_per_pe": 3000, "ram_mib": 8192, "bw_mbps": 1000, "storage_mib": 100000, "length_seconds": 120},
    {"count": 2, "label": "web", "pes": 1, "mips_per_pe": 2000, "ram_mib": 4096, "bw_mbps": 500, "storage_mib": 20000, "length_seconds": 60}
  ],
  "workload": {"utilization": 1.0, "release_seconds": 0.0}
}
```

`heterogeneous-hosts` varies three host classes and two demand levels over two
replications; `resource-pressure` fills one class to 90% of its RAM.

```json
{
  "config_version": 1,
  "name": "heterogeneous-hosts",
  "master_seed": 123456,
  "replications": 2,
  "algorithms": ["HO", "GA", "FirstFit", "BestFit"],
  "optimizer": {"population": 10, "iterations": 4},
  "hosts": [
    {"count": 4, "pes": 32, "mips_per_pe": 1500, "ram_mib": 65536, "bw_mbps": 20000, "storage_mib": 2000000, "idle_w": 220, "max_w": 380},
    {"count": 8, "pes": 16, "mips_per_pe": 3000, "ram_mib": 32768, "bw_mbps": 10000, "storage_mib": 1000000, "idle_w": 175, "max_w": 250},
    {"count": 6, "pes": 8, "mips_per_pe": 2000, "ram_mib": 16384, "bw_mbps": 4000, "storage_mib": 250000, "idle_w": 90, "max_w": 140}
  ],
  "vms": {"count": 48, "pes": [1, 2], "mips_per_pe": [1000, 1400], "ram_mib": [1024, 2048, 4096], "bw_mbps": [1000], "storage_mib": [10000]},
  "workload": {"length_seconds": {"min": 30, "max": 120}, "utilization": 1.0, "release_seconds": 0.0}
}
```

```json
{
  "config_version": 1,
  "name": "resource-pressure",
  "master_seed": 123456,
  "replications": 1,
  "algorithms": ["HO", "GA", "FirstFit", "BestFit"],
  "optimizer": {"population": 10, "iterations": 4},
  "hosts": [{"count": 10, "pes": 16, "mips_per_pe": 3000, "ram_mib": 32768, "bw_mbps": 10000, "storage_mib": 1000000, "idle_w": 175, "max_w": 250}],
  "vms": {"count": 36, "pes": [2], "mips_per_pe": [2000], "ram_mib": [8192], "bw_mbps": [1000], "storage_mib": [20000]},
  "workload": {"length_seconds": {"min": 60, "max": 120}, "utilization": 1.0, "release_seconds": 0.0}
}
```

`order-sensitive` and `provable-optimum` run all nine algorithms and are meant for
`lattora compare`. In `order-sensitive`, VMs arrive as 4, 4, 6 and 6 GiB on two 10 GiB
hosts. Taken in id order the two small VMs share a host and one large VM no longer fits,
so `FirstFit`, `BestFit` and `Greedy` end as `NO_PLACEMENT`; largest first fits exactly.

```json
{
  "config_version": 1,
  "name": "order-sensitive",
  "master_seed": 31,
  "replications": 1,
  "algorithms": ["HO", "GA", "FirstFit", "BestFit", "Greedy", "GreedyDecreasing", "RandomSearch", "RandomRepair", "RuleStartHO"],
  "optimizer": {"population": 10, "iterations": 4},
  "hosts": [{"count": 2, "pes": 8, "mips_per_pe": 3000, "ram_mib": 10240, "bw_mbps": 4000, "storage_mib": 40000, "idle_w": 100, "max_w": 200}],
  "vms": {"count": 4, "pes": [1], "mips_per_pe": [2000], "ram_mib": [4096, 6144], "bw_mbps": [1000], "storage_mib": [10000]},
  "workload": {"length_seconds": {"min": 30, "max": 30}, "utilization": 1.0, "release_seconds": 0.0}
}
```

`provable-optimum` keeps every replication at four hosts and eight VMs, so each of its ten
optimums is proven and also enumerated over all 65,536 assignments.

```json
{
  "config_version": 1,
  "name": "provable-optimum",
  "master_seed": 123456,
  "replications": 10,
  "algorithms": ["HO", "GA", "FirstFit", "BestFit", "Greedy", "GreedyDecreasing", "RandomSearch", "RandomRepair", "RuleStartHO"],
  "optimizer": {"population": 10, "iterations": 4},
  "hosts": [
    {"count": 2, "pes": 16, "mips_per_pe": 3000, "ram_mib": 32768, "bw_mbps": 10000, "storage_mib": 1000000, "idle_w": 175, "max_w": 250},
    {"count": 2, "pes": 8, "mips_per_pe": 3000, "ram_mib": 16384, "bw_mbps": 10000, "storage_mib": 1000000, "idle_w": 70, "max_w": 160}
  ],
  "vms": {"count": 8, "pes": [1, 2, 4], "mips_per_pe": [1000, 2000, 3000], "ram_mib": [2048, 4096, 8192], "bw_mbps": [1000], "storage_mib": [10000]},
  "workload": {"length_seconds": {"min": 30, "max": 120}, "utilization": 1.0, "release_seconds": 0.0}
}
```

## Known answers

Values below are reproduced by the pinned seed 123456 and are pinned again by the Java
and Python test suites. `predicted_power_w` is the final placement's steady reserved-power
estimate under the row's objective, `observed_energy_j` the integrated simulated energy of
the same case, and `peak`/`normalized_power` feed the objective score. Under the default
power objective the score equals `normalized_power`.

| Preset | Class | Cases | Expected values |
| --- | --- | --- | --- |
| `known-answer-feasible` | `CONSTRUCTIBLE` | 4 | every algorithm: `predicted_power_w = 125.0`, `predicted_reserved_peak_utilization = 0.125`, `normalized_power = 0.3125`, `objective_score = 0.3125`, `observed_energy_j = 3750.0`, `observed_utilization = 0.125`, `horizon_s = 30.0`, `release_s = 0.125`, `sla_rate = 0.0`; splitting the two VMs across hosts would cost 225.0 W, so 125.0 W is the optimum |
| `known-answer-tight` | `CONSTRUCTIBLE` | 4 | every algorithm: `predicted_power_w = 400.0`, `predicted_reserved_peak_utilization = 1.0`, `normalized_power = 1.0`, `objective_score = 1.0`, `observed_energy_j = 24000.0`, `observed_utilization = 1.0`, `horizon_s = 60.0`; each VM exactly saturates one host in all five dimensions, and every plan uses both hosts once |
| `known-answer-tradeoff` | `CONSTRUCTIBLE` | 2 (HO, GA) | power selects `[0,0]`; utilization selects `[1,1]`; see the hand-checkable table above for both weighted variants |
| `known-answer-infeasible` | `INFEASIBLE_PROVED` | 1 attempted, 3 unattempted | run `FAILED`, `error.code = SCENARIO_INFEASIBLE`, reason `replication 0 total ram_mib demand 8192 exceeds total host ram_mib capacity 4096`, no `analysis/` |
| `known-answer-inventory` | `CONSTRUCTIBLE` by `first_fit` | 4 | the only placement is `[1,0,0]`: just host 1 is fast enough for the database, which then uses all its RAM. Host 0 is half loaded, `100 + 100*0.5 = 150` W, and host 1 is full, 110 W: `predicted_power_w = 260.0`, `objective_score = 260/310`. The web VMs stop after 60 s: `observed_energy_j = 100*120 + 50*60 + 110*120 = 28200.0`, `horizon_s = 120.0` |
| `heterogeneous-hosts` | `CONSTRUCTIBLE` (both replications) | 8 | 18 hosts in 3 classes, 48 VMs, `horizon_s` 119-120, `sla_rate = 0.0`, distinct per-algorithm objective scores under the default power objective |
| `resource-pressure` | `CONSTRUCTIBLE` | 4 | 10 hosts, 36 VMs, `predicted_power_w = 1800.0`, `predicted_reserved_peak_utilization = 0.333333...`, `normalized_power = 0.72`, `horizon_s = 120.0`, 4 VMs per used host and 90% of total RAM reserved |
| `order-sensitive` | `CONSTRUCTIBLE` | 9 | `FirstFit`, `BestFit`, `Greedy`: `NO_PLACEMENT`; every other algorithm reaches the proven optimum, one 4 GiB and one 6 GiB VM per host |
| `provable-optimum` | `CONSTRUCTIBLE` (all ten) | 90 | all ten optimums `PROVEN`; no constructive rule reaches one, `RuleStartHO` reaches 6, GA 5 and HO 1 at N10/T4 |

## Recorded request, resolution and hashes

A run directory `scenario-<uuid>` contains:

| Path | Content |
| --- | --- |
| `config/requested.json` | byte copy of the document the engine was given |
| `config/placement.csv` | byte copy of your own placement, only with `Given` |
| `config/resolved.json` | canonical resolved document: defaults applied, ranges expanded, lists ascending, algorithms in canonical order, `optimizer` only when a search algorithm is configured |
| `effective.properties` | sorted `key=value` lines of the flat effective configuration, including `config.sha256` (SHA-256 of the requested bytes) |
| `raw/cases.csv`, `raw/placements.csv`, `raw/evaluations.csv` | the case matrix, final placements and (for search algorithms only) scalar optimizer traces |
| `scenarios/replication-<r>.json` | regenerated inputs, reference seconds, censor, canonical text and `scenario_sha256` for that replication |
| `analysis/summary.csv` | per-algorithm means over placed cases, with the count of cases without a placement |
| `analysis/overloaded_hosts.csv` | the MIPS that the VMs of each overloaded host need and that it has, only if `Given` [overloads a host](#an-overloaded-host-in-your-own-placement) |
| `run.json`, `progress.json` | manifest with provenance, `resolved_config`, `effective_config`, `feasibility`, counters and hash-bound `files`; atomic progress snapshot |

`run.json` records `protocol=static_scenario_v3`, `scenario_schema_version` 3 (4 with CPU overcommit or less than full use, 5 with `placement.cpu_overload`),
`config_name`, `config_sha256`, `algorithm_definitions`, `expected_cases`, `expected_evaluations`, case counters,
`model_limits`, `evidence_limit` and `allocation_timing`. `files` lists every hash-bound
artifact; the run is reproducible from `config/requested.json` alone, or together with
`config/placement.csv` if it has `Given`.

Validation (`lattora validate`, `scripts/scenario_validator.py`) re-derives the resolved
document, the effective map, each replication's specification and hash, the feasibility
classes, placements, the constructive rules, `Given` against `config/placement.csv`, objective version/weights, every predicted component and normalization,
the observed energy/SLA/horizon/counters, scalar trace order and the eligible-best chain,
and compares them with the recorded bytes and hashes. It prints
`VALID static_scenario scenario_schema_version=3; ` (or `4` or `5`) followed by the replay status below, or
`INVALID: ...`.

### Replaying the searches

A trace alone cannot prove that a search produced it: a losing candidate could be altered
consistently and rehashed. Validation therefore also runs every `HO`, `GA`, `RandomSearch`,
`RandomRepair` and `RuleStartHO` search again in Python, from the recorded `optimizer_seed` and the
regenerated inputs. Every trace row and the final placement, or the lack of one, must match
exactly, with no tolerance. The replay is `scripts/search_replay.py`; it uses no engine code
or Java.

The first output line says what happened:

| Status | Meaning |
| --- | --- |
| `REPLAYED` | every search was repeated and matches exactly |
| `CHECKED, NOT REPLAYED` | the run is above the size limit; only the consistency checks ran |
| `CHECKED, NOT FULLY REPLAYED` | some searches could not be decided; the line names them, and all others match |
| `CHECKED` | the run contains no search |

`lattora validate`, `lattora run` and `lattora compare` record or show the same status. The
recorded `evidence_limit` describes the trace alone, so it stays true for a replayed run.

**Size limit.** A run is replayed by default up to 50,000,000 steps, where one step is
roughly one host check:

```text
steps = search cases * (N + 3NT) * (VMs + 4) * (hosts + 30)
```

All presets are below the limit. The formula is an upper estimate. On a 12-thread Linux
laptop with Python 3.14 a step took at most 0.11 microseconds, so a run at the limit takes
about 5 seconds or less. Four searches with N30/T40 on 48 VMs and 18 hosts (36 million steps)
took 2.3 seconds, against 0.8 seconds for the checks alone. Memory stayed at 34 MiB, because
rows are streamed. The replay counts towards `--time-limit` in `lattora run`. To replay a
larger run, ask for it:

```sh
lattora validate DIRECTORY --replay
```

**Floating point.** Java's random numbers, placements and scores are the same on every
platform, so any difference in them is a real one. `HO` and `RuleStartHO` also use `Math.pow`, `Math.sin`,
`Math.cos` and `Math.exp`, and Java lets their last bit differ between platforms. This does
happen: among 23 million genes, 203 differed from Python's with the JDK's fast math code and
7,062 with its portable code, always within the range described next. The replay
therefore keeps, for each affected gene, the full range of values a conforming Java may
hold (4 units in the last place per function, where Java allows 1). A gene only selects a
host, so its last bit almost never matters. If the whole range gives the same host and the
same order, the result is certain and must match. If not, the replay stops that search and
reports it as not replayed. It never guesses in either direction. In 1.6 million
evaluations compared with the engine this never happened; the widest range was 6e-13.
