<!-- In rules with two conditions, write prefers-color-scheme:dark without a space. GitHub's script for themes looks for the
     space, and it would drop the other condition for readers who chose a theme. -->
<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme:dark)" srcset="media/banner-still-dark.svg">
    <source media="(prefers-reduced-motion: reduce)" srcset="media/banner-still-light.svg">
    <source media="(prefers-color-scheme: dark)" srcset="media/banner-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="media/banner-light.svg">
    <img src="media/banner-light.svg" alt="Lattora. Blocks of different sizes are VMs. They pack into four servers, and six servers stay empty and switch off. The name appears in their place." width="100%">
  </picture>
</p>

<h3 align="center">Which server should each virtual machine run on?</h3>
<p align="center">
  2.16.0 · Linux x86-64 · Linux ARM64 · macOS Apple Silicon · Windows with WSL
</p>
<p align="center">
  <a href="#install">Install</a> ·
  <a href="#a-first-result-in-a-minute">First result</a> ·
  <a href="#what-you-can-do">What you can do</a> ·
  <a href="#why-you-can-check-every-number">How it is checked</a> ·
  <a href="EXPERIMENTS.md">Guide</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

An empty server still needs power, unless you switch it off. So it matters which server each virtual machine (VM) gets.
Many rules can decide this, and it is hard to say which one is good.

**Lattora compares these rules in a simulation.** Every rule gets the same VMs and the same servers, and Lattora calculates
how much power each result would need. A second, separate program then checks the numbers.

It is for people who run servers, and for people who study placement. It only calculates: it does not connect to your
servers and moves no real VM.

<sub>The banner is a real run: 26 VMs on 10 servers. The best placement uses four servers, so six can switch off.
[Its data](media/README.md#banner) is in this repository.</sub>

## Install

```sh
curl -fsSL https://github.com/puneet-chandna/Lattora/releases/latest/download/install.sh | bash
```

This works on Linux (x86-64 and ARM64, but not Alpine) and on Macs with Apple Silicon. **On Windows, do not paste it into PowerShell or the
Command Prompt:** [first open Ubuntu](#on-windows). See the [requirements](DISTRIBUTION.md#requirements). You need no Python, Java or Git.
The download is 100 to 150 MB, depending on your system. The installer checks it and puts the app in your home folder.

You can [read the script](https://github.com/puneet-chandna/Lattora/releases/latest/download/install.sh) first.

Then open a new terminal. If it does not find `lattora`, run this first:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

### On Windows

On Windows 11, or 10 from version 2004, Lattora runs in WSL, the Linux that Microsoft offers for Windows. If you do not have it yet,
open PowerShell as administrator, run this once, and restart the computer:

```powershell
wsl --install
```

Then open **Ubuntu** from the start menu. The first time, it asks you to choose a user name and a password; you do not see the password
while you type it. Use the `curl` command from above in this window, and everything else in this guide too. It does not
work in PowerShell or the Command Prompt. On Windows 10, the free Windows Terminal from the Microsoft Store should show
the pictures better than the old window. To open a report, run `explorer.exe .` in the folder that contains it, and double-click
`report.html`.

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme:dark)" srcset="media/install-still-dark.png">
    <source media="(prefers-reduced-motion: reduce)" srcset="media/install-still-light.png">
    <source media="(prefers-color-scheme: dark)" srcset="media/install-dark.gif">
    <source media="(prefers-color-scheme: light)" srcset="media/install-light.gif">
    <img src="media/install-light.gif" alt="The first installation in a terminal. Blocks fall into a hall of servers while the download runs, light moves over the servers while it is checked, and at the end the blocks become the name Lattora." width="720">
  </picture>
  <br>
  <sub>A real installation. Some waiting time is cut out. <a href="media/README.md#installation">How this was recorded</a>.</sub>
</p>

<a name="your-first-experiment"></a>

## A first result in a minute

```sh
lattora run --profile scenario --preset provable-optimum
lattora compare latest
```

This compares nine methods on ten small workloads. A workload is a set of VMs, here 8 VMs for 4 servers. That is small
enough to prove the best possible answer. The column `Mean gap` in
the table *Algorithms* (scroll up a little) says how far each method is away from it.
Here it is as a chart:

<p align="center">
  <picture>
    <source media="(max-width: 640px) and (prefers-color-scheme:dark)" srcset="media/gaps-narrow-dark.svg">
    <source media="(max-width: 640px)" srcset="media/gaps-narrow-light.svg">
    <source media="(prefers-color-scheme: dark)" srcset="media/gaps-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="media/gaps-light.svg">
    <img src="media/gaps-light.svg" alt="Extra predicted power compared with the best possible placement, mean of ten workloads. Simple rules: FirstFit 23.4 %, Greedy 29.1 %, BestFit 29.8 %, GreedyDecreasing 33.6 %. Searches: RuleStartHO 1.1 %, GA 1.6 %, HO 2.0 %, RandomSearch 8.5 %, RandomRepair 11.2 %." width="100%">
  </picture>
</p>

A simple rule places each VM once. A search tries many placements and keeps the best one: `HO` stands for Hippopotamus
Optimization, `GA` for genetic algorithm. Here the searches came much closer. On other workloads a simple rule can be just as good, as it was in the banner.

`lattora report latest` turns the run into a page with charts for your browser. All nine methods are built in. You can
also give Lattora [a placement that you made yourself](SCENARIOS.md#compare-where-your-vms-run-now). To add a rule of your own, you have to
change the source code: [Contributing](CONTRIBUTING.md#how-the-project-is-built-and-released) says where.

## An example: old servers and new ones

Say you have two old servers, four newer ones that need less power, and eight VMs. `FirstFit` takes the first server that has room, and in
this list the old ones come first:

<p align="center">
  <picture>
    <source media="(max-width: 640px) and (prefers-color-scheme:dark)" srcset="media/office-narrow-dark.svg">
    <source media="(max-width: 640px)" srcset="media/office-narrow-light.svg">
    <source media="(prefers-color-scheme: dark)" srcset="media/office-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="media/office-light.svg">
    <img src="media/office-light.svg" alt="The same eight VMs on the same six servers. FirstFit uses the two old servers and needs 696 W. The best placement uses two newer servers and needs 339 W. The other four servers are off." width="100%">
  </picture>
</p>

Both answers use two servers, but one needs half the power. The example is made to show this effect, so do not expect it
everywhere. Run it yourself:

```sh
curl -fsSL https://raw.githubusercontent.com/puneet-chandna/Lattora/main/media/examples/office.json |
  lattora run --profile scenario --config -
lattora placement latest
lattora compare latest
```

```text
Predicted power 338.8 W, highest CPU use 100.0 %
...
2 of 6 hosts in use, 4 empty (switched off)
...
HOST  KIND     CORES  MEMORY       NETWORK     DISK            POWER W
3     hosts.1  16/16  57344/65536  2000/10000  540000/2000000  190.0
      db, web-4, build
4     hosts.1  10/16  57344/65536  3500/10000  160000/2000000  148.8
      web-1, web-2, web-3, cache-1, cache-2
```

`placement` shows the best answer of this run, and `compare` proves that no better one exists here. The program calls a server
a *host*.

For your own servers, give their sizes to [`lattora config new`](EXPERIMENTS.md#experiments-without-a-json-file), or turn two CSV
lists into an experiment with [`lattora inventory`](SCENARIOS.md#your-own-vms-and-hosts). You also need the power of each server without
work and at full load: the result is only as good as these two numbers.

## What you can do

| You want to | Start with |
| --- | --- |
| [Compare rules on a fixed set of VMs](SCENARIOS.md) | `lattora run --profile scenario --preset provable-optimum` |
| [See if your placement of today is a good one](SCENARIOS.md#compare-where-your-vms-run-now) | `lattora inventory --vms vms.csv --hosts hosts.csv --placement now.csv --output mine.json` |
| [Plan servers that promised more cores than they have](SCENARIOS.md#cpu-overcommit-hosts-that-promised-more-cores-than-they-have) | the line above, with `--set overcommit.cpu=1.5 --set workload.utilization=0.4` |
| [See which VM goes on which server](SCENARIOS.md#which-vm-goes-on-which-host) | `lattora placement latest` |
| [Find out which algorithm and setting is best for VMs like yours](SCENARIOS.md#find-the-best-method-and-setting) | `lattora run --profile tuning --preset heterogeneous-hosts --set replications=30` |
| [Let VMs come, go and move during a day](EXPERIMENTS.md#dynamic-workloads) | `lattora run --profile dynamic --preset day-hosts-off` |
| [See what saves power with real VMs from a cloud](EXPERIMENTS.md#real-vms-from-a-cloud) | `lattora run --profile dynamic --preset recorded-cloud` |
| [Get a report with charts, tables and data](EXPERIMENTS.md#turn-a-run-into-a-report) | `lattora report latest` |
| [Leave a long run in the background](EXPERIMENTS.md#long-runs-in-the-background) | `lattora start --profile stress --preset medium` |
| [Let your AI agent do the work](EXPERIMENTS.md#use-an-ai-agent) | Ask it: "Use lattora: does moving VMs save energy?" |

The second one only writes the experiment. Then run it with `lattora run --profile scenario --config mine.json`, and look at
`lattora compare latest`.

Experiments and reports work offline. Only the installation, updates and the download of the example above need the internet.

`lattora` alone opens the terminal app, where you can plan a run, watch it and look at its results. Each block is a VM inside its server.
Choose another rule, and the VMs move to where that rule puts them. [The guide of the app](docs/app.md) explains every screen.

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme:dark)" srcset="media/app-still-dark.png">
    <source media="(prefers-reduced-motion: reduce)" srcset="media/app-still-light.png">
    <source media="(prefers-color-scheme: dark)" srcset="media/app-dark.gif">
    <source media="(prefers-color-scheme: light)" srcset="media/app-light.gif">
    <img src="media/app-light.gif" alt="The app in a terminal. An experiment with 48 VMs and 18 servers starts, the VMs fall into four servers and the other servers switch off. Then the VMs move to where three other algorithms have put them, and back. Bars on the right compare the energy." width="900">
  </picture>
  <br>
  <sub>A real run at its real speed. <a href="media/README.md#terminal-app">How this was recorded</a>.</sub>
</p>

## Why you can check every number

- **Two programs, not one.** The simulation is written in Java. The checker is a separate Python program. It always
  checks the saved placements and calculates their power and energy again. A run counts only if both agree.
- **Searches are repeated, up to a limit.** The random numbers of a search come from a saved seed, so the checker can do it
  again and must get the same answer. It does this only in scenario and dynamic runs. Large ones are repeated in part or not at
  all, unless you add `--replay`. A run of any size can pass without a full repeat, even with `--replay`, because computers may
  round the last digit differently. The result then says so.
- **"Best possible" is proven or not said.** Lattora names a distance to the best answer only where it can prove that answer.
  Otherwise it says `UNKNOWN`.
- **No claim without enough evidence.** A report calls one method better only with at least 10 independent workloads, a
  mean difference of at least 1 %, and if all its other checks pass. Otherwise it says `NO_CLAIM`.
- **Nothing is thrown away.** Each run keeps its inputs, logs, raw results and check. You can check it again at any time with
  `lattora validate`.

**What it cannot tell you.** These are simulations with generated or listed VMs, not measurements in a datacenter. Lattora
does not say how much you would really save, and it names no best method in general. With equal servers, packing saves power
only if you really switch the empty ones off, and static runs do not count the time or energy to start them again. Static runs
let every VM use the same part of its CPU all the time, all of it unless you say otherwise, and keep no room free for a server that
fails. The assumptions are in
[Scenarios](SCENARIOS.md#supported-simulator-models) and [the dynamic model](docs/dynamic-model.md).

## What we measured

**Power.** Ten generated workloads with 10,000 VMs and 2,000 servers each. The search `HO` predicted 15.6 to 15.8 % less power than `FirstFit`
in every one. `GA` predicted 74 to 75 % more, and `BestFit` the same. The searches were short, with 930 tries each. All ten are the same kind of workload, so this shows nothing about others.
You can repeat this with [one command](docs/measured-limits.md#ten-workloads-with-10000-vms); it needs about 5 GiB of free memory.

**Moving VMs.** In the example day with 12 servers, moving VMs with the rule `Drain` used 1.9 to 3.9 % less energy. With short VMs and a slow network it
used 3.2 to 6.1 % *more*. These are three generated days each, too few for a general claim.

**Size.** The largest runs that passed the check:

| Run | VMs / servers | Time | Memory |
| --- | ---: | ---: | ---: |
| Static, one workload | 20,000 / 4,000 | 29 min | 619 MiB |
| Static, ten workloads | 10,000 / 2,000 | 36 min | 4,071 MiB |
| Dynamic, one day | 100,000 / 1,000 | 5 s | 289 MiB |

These are times of the simulation alone, without the check, with versions 2.2.0 and 2.5.1. They come from a Windows laptop that was also in use,
so they are rough. [All measurements and their limits](docs/measured-limits.md) ·
[Study of the search methods](docs/ho-improvement.md) · [Study of the rules that move VMs](docs/dynamic-planners.md)

<a name="results-and-interpretation"></a>

## Reference

<details>
<summary><strong>What your computer needs</strong></summary>

<br>

- Linux on x86-64 or ARM64 with glibc, or macOS on Apple Silicon. On Windows it runs in [WSL 2](#on-windows), not in PowerShell itself.
  Intel Macs, 32-bit ARM and Alpine (musl) are not supported.
- At least 3 GiB of usable memory, and enough for the Java heap you choose. `lattora doctor` checks your computer.
- The installer adds `~/.local/bin` to the settings of Bash, Zsh or Fish once. [Installer options](DISTRIBUTION.md#installer-options) can stop
  this with `--no-modify-path`, or install one fixed version.
- If you use Claude Code or Codex, the installer adds a small skill file for them. `--no-agent-skill` or `lattora agent remove` prevents it.

</details>

<a name="commands"></a>

<details>
<summary><strong>All commands</strong></summary>

<br>

| Command | What it does |
| --- | --- |
| `lattora` | Open the terminal app |
| `lattora run --profile PROFILE` | Run Smoke, Explore, Research, Stress, Scenario, Tuning or Dynamic |
| `lattora run --profile scenario --config FILE` | Run a configured static scenario from a versioned document |
| `lattora run --profile tuning --config FILE` | Try several populations with the same number of tries, and test the best one on new sets of VMs ([guide](SCENARIOS.md#find-the-best-method-and-setting)) |
| `lattora run --profile dynamic --preset day-hosts-off` | Run a ready example with arriving and moving VMs |
| `lattora run --profile dynamic --config FILE` | Run your own VM trace, or let Lattora draw one |
| `lattora inventory --vms CSV --hosts CSV --output FILE` | Turn your own VM and host lists into a scenario document. `--placement CSV` adds where your VMs run now, to see if a better placement exists ([guide](SCENARIOS.md#compare-where-your-vms-run-now)) |
| `lattora validate RUN` | Check saved results again with the separate program; it repeats searches up to a limit, and `--replay` removes the limit |
| `lattora placement RUN` | Show which VM goes on which host in a finished scenario run ([guide](SCENARIOS.md#which-vm-goes-on-which-host)) |
| `lattora config new` | Make a configuration from options; `lattora config schema scenario` (or `dynamic`) lists every key |
| `lattora compare RUN` | Compare a scenario run with simple rules and proven optimums, a dynamic run with one that moves nothing, or the settings of a tuning run |
| `lattora report RUN` | Turn a finished scenario, tuning or dynamic run into tables, charts and a readable report ([guide](EXPERIMENTS.md#turn-a-run-into-a-report)) |
| `lattora start --profile PROFILE` | Run in the background, also after the terminal has closed ([guide](EXPERIMENTS.md#long-runs-in-the-background)) |
| `lattora wait RUN` | Wait for the result of a run |
| `lattora logs RUN` | Show the last lines of the log of a run |
| `lattora cancel RUN` | Stop a run |
| `lattora results` | List your runs; `lattora results show RUN` shows one |
| `lattora status` | Show what works now, and the last run that ended |
| `lattora explain RUN` | Say why a run failed, or what may be said about it |
| `lattora presets` | List the ready examples |
| `lattora agent` | Print the [guide for AI agents](EXPERIMENTS.md#use-an-ai-agent) |
| `lattora doctor` | Check installation, runtimes, memory and data paths |
| `lattora --version` | Print the installed version |
| `lattora update --check` | Check for a newer stable release |
| `lattora update [VERSION]` | Install the latest stable or a specified version |
| `lattora rollback` | Restore the previously active version |
| `lattora completion bash` | Print completions (also `zsh` and `fish`) |
| `lattora uninstall` | Remove the app while retaining results and settings |

`RUN` is the folder of a run, its name or the last part of it. All except `cancel` also know `latest`. Every run
prints its folder at its end. `lattora run --help` shows all options of a run.

`lattora update` shows a moving picture too, and at the end what is new and how to go back. `LATTORA_MOTION=off` shows a
quiet list instead. In a script or a pipe it prints plain lines.

A failed update leaves the installed version as it was. A window that is already open keeps its version. Updates and
rollback never touch your results and settings. Lattora looks for a new version only when you ask.

</details>

<a name="profiles"></a>

<details>
<summary><strong>The seven kinds of runs</strong></summary>

<br>

| Profile | Purpose | VMs per scenario | Cases |
| --- | --- | --- | --- |
| `smoke` | Check the complete experiment pipeline | 10 | 4 |
| `explore` | Inspect descriptive comparisons | 10, 50 | 40 |
| `research` | Run the frozen protocol and sensitivity analysis | 10, 50, 100 | 450 |
| `stress` | Measure a configurable static campaign | User selected | Depends on settings |
| `scenario` | Run a versioned configured static campaign | User configured | User selected |
| `tuning` | Choose a method and its population on some sets of VMs, and test the choice on others | As in a scenario | User selected |
| `dynamic` | Compare energy and delay with and without moving running VMs | User configured, or a preset | User selected |

The settings of `research` and its limit of 100 VMs are fixed. `stress` and `scenario` describe what happened and do not
extend the claims of `research`. `research` says `NO_CLAIM` when its statistics cannot support a claim. The [experiment guide](EXPERIMENTS.md) explains them all.

The methods are `HO` (Hippopotamus Optimization), `GA` (genetic algorithm), `FirstFit`, `BestFit` and
[five more](SCENARIOS.md#algorithms-and-controls). Static runs use CloudSim Plus 8.5.7, dynamic runs an event loop of our own.

</details>

<details>
<summary><strong>Keys of the terminal app</strong></summary>

<br>

Everywhere: `n` new run · `r` all runs · `F5` this computer · `t` next colours · `?` all keys · `Esc` back · `q` quit, a run goes on

In a result: `←` `→` another algorithm · `↑` `↓` another set of VMs · `m` what the height of a block means · `e` all numbers

`Enter` starts an experiment, and `Ctrl+C` stops it, after a question. The last line of each screen shows the keys that work there.
For a first try, open `lattora` and press `Enter`. [The guide of the app](docs/app.md) has all keys.

</details>

<details>
<summary><strong>Where your results are</strong></summary>

<br>

| Platform | Results | Settings |
| --- | --- | --- |
| Linux | `~/.local/share/lattora/results/` | `~/.config/lattora/settings.json` |
| macOS | `~/Library/Application Support/lattora/results/` | `~/Library/Application Support/lattora/settings.json` |

On Linux, `XDG_DATA_HOME`, `XDG_CONFIG_HOME` and `XDG_CACHE_HOME` are respected. Paths for `--output-dir` and `--config`
start at the folder where you run the command. See [storage and recovery](DISTRIBUTION.md#installation-and-recovery).

Only complete runs that passed the check count as evidence. Interrupted runs and results from before version 2 do not. An installed app has
not run the project's own tests on your computer, so its runs say `NOT_RUN` for them.

</details>

## Documents and help

[Experiment guide](EXPERIMENTS.md) · [Scenarios](SCENARIOS.md) · [Website](https://lattora.puneetchandna.com/) ·
[Packaging and releases](DISTRIBUTION.md) · [Development](DEVELOPMENT.md)

Found a bug or have an idea? [Open an issue](https://github.com/puneet-chandna/Lattora/issues/new/choose). Report a security
problem [in private](SECURITY.md). To change the code, read [Contributing](CONTRIBUTING.md) and the
[code of conduct](CODE_OF_CONDUCT.md), and use `./lattora.sh` in a source checkout.

The project's source has the [MIT license](LICENSE). The bundled software keeps its own licenses, and CloudSim Plus has
GPL-3.0: see the [list of dependencies](src/main/resources/META-INF/third-party/DEPENDENCIES.txt), the
[matching sources](SOURCES.md) and the [distribution guide](DISTRIBUTION.md#acceptance-and-release).
