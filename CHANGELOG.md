# Changelog

The middle number goes up for new features, the last one for fixes and small changes.
Frozen Research results are the same as in 2.1.0.

## 2.16.0 (2027-01-01)

**New: two weeks with real VMs from a cloud**

- `lattora run --profile dynamic --preset recorded-cloud` replays 8,853 VMs that ran in a cloud of Microsoft, for 14 days. It says how many servers they use, what switching off empty servers saves, and what moving VMs saves on top.
  The VMs are real. The servers are assumed: all alike, with the power that was measured on one server. It takes less than a minute.
- The answer: these VMs used up to 164 servers at the same time. Switching off empty servers saved 5.5 % against leaving all 180 servers on, and moving VMs saved another 2.2 %. This is one sample of VMs, and no promise for your data center.
- **Most of the 5.5 % is servers that nobody needed:** without moves, 16 of the 180 were never used, and they make 4.0 of it. With 164 servers it is 1.5 %, with 400 servers 39 %. So every answer names the number of servers and how many were never used.
- The search `HO` saved less than the simple rule `Drain`: 0.5 % on these two weeks (0.8 % if a plan may have 100 moves), where `Drain` saved 2.3 %. That is not the 2.2 % from above, because there a plan is made every hour and not every 15 minutes. In our tests with single weeks it saved nothing.
- The data does not say how much CPU the VMs used. 10 % is assumed, every answer says so, and one setting changes it. With more CPU use, less can be saved.
- The terminal, the app and `lattora report` draw the servers in use over the days, without and with moves. `compare`, `results show` and JSON have the same answer in the same words.
  `lattora run --plain`, a pipe and the file `summary.txt` have it too. The saving by switching off is calculated from the run and not simulated a second time, and every place says so.
- **Known:** we tested if this small part of the data stands for all of it, with limits that we did not change. Three checks passed, one failed: the servers are fuller than real ones, 95 to 99 % on the first five days.
  So a real data center needs more servers. [The guide](docs/recorded-cloud.md) has all checks, and a program repeats them.
- The VMs are from the [Azure Trace for Packing 2020](https://github.com/Azure/AzurePublicDataset/blob/master/AzureTracesForPacking2020.md) (CC-BY 4.0), the power is from the [SPECpower_ssj®2008 result of a Dell Inc. PowerEdge R740](https://www.spec.org/power_ssj2008/results/res2017q3/power_ssj2008-20170829-00780.html) (11,790 overall ssj_ops/watt, read on 1 January 2027).
  SPEC® and SPECpower_ssj® are registered trademarks of SPEC, see www.spec.org/power_ssj2008/. Results of Lattora are no SPEC results.
- All other examples and profiles and their results are the same as before.

**Fixed**

- If the disk is full during `lattora validate`, the command now says `DISK_LOW` and that the result is not checked. Before, it said `VALIDATION_FAILED`, as if the result was wrong.
- While the app is open, a run that it has started and that has ended no longer stays in the list of processes, and the pipe to it is closed at once. The connection to a web server that answers with an error is closed at once too.

## 2.15.1 (2027-01-01)

**Fixed: a full disk no longer hides why a run ended**

- If the disk becomes full while an experiment runs, the run now ends with `DISK_LOW` and says so. Before, its last status could not be written, so the run was lost (`RUN_LOST`), as if somebody had killed it.
  While it works, each run keeps a little room in its folder for that, 256 KiB or more. It gives that room back at the end, unless it is killed: then you get it back by deleting the folder of the run. Thanks to [liu-yanhwr](https://github.com/liu-yanhwr) for the fix ([#73](https://github.com/puneet-chandna/Lattora/pull/73)).
- This also helps the next tuning run on the same workloads: it can now read the record of a run that the full disk has stopped, and says if that one has already tested on them.
- If the disk becomes full during the check, the run says that too. Its result is not checked then. Before, it said `VALIDATION_FAILED`, as if the result was wrong.

**Fixed: tuning runs**

- If something went wrong after the end of a tuning run, for example in the app, its record was changed but not the hash in it. Later commands then called the run changed. Now both are saved together.
- If the engine fails, `lattora run --profile tuning` ends with the exit code of the engine, as all other runs do. For example, 3 means that Java needed more memory than its heap.

**Guides and help texts**

- They now say what 2.15 does: the app starts dynamic runs too, `compare`, `report` and `--replay` know tuning runs, and a long tuning run needs `--yes`.
- The colours of the hosts in the app are described for dark and light themes, and the exit codes at a limit are complete.

## 2.15.0 (2027-01-01)

**New: find the best method and setting for VMs like yours**

- `lattora run --profile tuning` tries several populations of `HO`, `GA` and `RuleStartHO` with the same number of tries. It chooses on one set of workloads and tests the choice
  on another set, because a setting that looks best is often only lucky. See [the guide](SCENARIOS.md#find-the-best-method-and-setting).
- The answer is in words: what to use, as a command to copy, how sure that is, and what it cost. Often the default stays, and the answer says so. A simple rule can win too.
- Something else is only recommended if it was reliably better than what it replaces, or if it placed more workloads. Then the answer also says what that costs. If another tuning run
  has tested on the same workloads before, the answer, `compare`, the report and the app say that the test is not new. A run that cannot be checked, or that works at the same time, is named too.
- It takes any scenario with drawn VMs. `--dry-run` shows the runs, tries, minutes and disk first, and `lattora start` asks for `--yes` if it takes more than about 30 minutes or much disk.
  The largest plan is shown as quickly as a small one, before its workloads are drawn.
- The checker makes the plan, the choice, the test with its intervals and the recommendation again with its own code. `lattora validate RUN --replay` repeats every search.
- `lattora report`, `compare`, `results`, `status`, `logs`, `explain` and the app know these runs. The app shows the answer on its own page. Each part is an ordinary scenario run.
- The defaults, all other profiles and their results are the same as before. Versions before 2.15.0 do not list tuning runs.

**Fixed**

- A run whose results folder has a name that is not valid UTF-8 is refused before the start, with the reason. Before, it failed in the middle, because Java cannot open files there.
- For a run that was moved or copied, every command and the app now name the folder of the whole run as its first place. Before, they named a folder inside it, and the details in the app called the run changed.
- If the clock of the computer was set back during a run, no negative time is shown.

## 2.14.1 (2027-01-01)

**Fixed: the pictures look right in more terminals**

Tested on Linux in Warp, Ghostty, GNOME Terminal, kitty, Alacritty, WezTerm and xterm, and in tmux and GNU screen. Lattora now also knows the terminals of Windows and macOS, but this version was not tried there yet, so for them this list says "should".

- On a light background the app now starts in its light colours, in most terminals. It asks the terminal once how light it is. The first picture never waits longer than 0.3 seconds for the answer; if it comes later, the colours change then. `lattora run` and `lattora update` use the same colours afterwards if the terminal says its own name, as Warp and Ghostty do. The theme Paper and `COLORFGBG` count more. The installer never asks, and its colours can be read on both. `LATTORA_THEME` still decides if you set it, and then nobody is asked.
- Keys that you type while the app starts or opens a page no longer end it with an error, and no strange byte from a terminal does.
- If only the app gets the hang-up signal and its window stays open, it now puts the terminal back in order.
- Settings that you made read-only stay as they are. The app keeps the access rights of the file, and a link to it stays a link.
- Terminals that call themselves only `xterm` get 256 colours instead of 16. Windows Terminal, the Terminal of macOS 26, and `ssh` from a terminal with all colours should now show all of them.
- In GNU screen the pictures had wrong colours everywhere. It cannot show all colours and does not say so.
- The old console window of Windows should show no more empty boxes: it gets only signs that its font has.
- In a terminal that draws blocks two cells wide the app shows a simple picture instead of a broken one.
- In Git Bash on Windows, where Lattora cannot run, the installer should say in two steps what to do.
- `lattora update` also works when GitHub's hourly limit is used up, as can happen in an office where many people share one internet address. It then finds the newest version through the normal download address, without the list of what is new.

## 2.14.0 (2026-12-31)

**New: which of your hosts are overloaded today, and by how much**

- If the VMs on a host really use more CPU than it has, Lattora still refuses the placement, but now names one more number that allows it: `--set placement.cpu_overload=1.3`, up to 4. It is only for your own placement (`Given`). No algorithm ever overloads a host.
- `lattora inventory` then says at once which hosts are too full, the worst first, how much of their CPU the VMs get and how much longer their work takes. The run adds what the best placement without overload needs, and `lattora compare` can prove it. See [the guide](SCENARIOS.md#an-overloaded-host-in-your-own-placement) with an example to copy.
- The app and the picture of `lattora run` show it: the overloaded hosts with their percent, the worst first, and on each host the part of the CPU that it does not have. In the app, `e` on your own file opens its settings, with the new number.
- If all hosts together have too little CPU, `lattora run` stops before anything runs, and the message lists the overloaded hosts. The app shows all of them.
- A host that is above 100 % only because Lattora rounds up what each core needs is never called overloaded. The text says what its VMs really need.
- An overloaded placement has no watts and no energy, and is not compared with the algorithms. It does its work more slowly, and that would look like a saving.
- Memory, network, disk and the promised cores (`overcommit.cpu`) stay limits, and the message names the smallest numbers that work.
- Versions before 2.14.0 refuse to show or check a run with this number. Runs without it have the same files, numbers and hashes as before.

**Fixed**

- `--set` with a key of `placement` now also works together with `--placement`.
- The guide says how to use Lattora on Windows: in WSL, where it works since 2.11.1. The installer says so too if somebody starts it in Git Bash.
- In the app, a run goes on from the moment when you press Enter. Before, closing the window in the first second cancelled it.
- The app no longer ends with an error in the rare moments when you leave a page while something still works for it: the list of runs while it reads the selected one, and the page of a run while that is asked to stop.
- `Ctrl+C` during the last movement of an update or installation ends only the movement; a second `Ctrl+C` always stops. Before, the last lines, such as how to go back, could be missing in rare cases. The update itself was complete.
- A wrong option, preset or command gets two lines instead of a list of all options: what is wrong, and the nearest right name or the command that lists them. Exit codes and `--json` are the same as before.

## 2.13.0 (2026-12-31)

**New: the app shows your servers**

- `lattora` opens a new app. Every host is a block with its VMs inside, and the warm floor is its power. When you choose another algorithm, the VMs move to where it has put them. For a dynamic run you see when each host was busy during the day. See [the guide](docs/app.md).
- **A run goes on when you close the app.** Before, it was stopped. The app finds it again, also after a crash, and `Ctrl+C` still stops it. `lattora run` in a terminal has not changed: it stops when you close that terminal. `lattora start` is for runs that go on.
- The comparison of a result counts only the sets of VMs and the days that all algorithms finished. If there are none, it says so and shows no percentage.
- A run whose program was killed is shown as lost at once, in the app and in `lattora status`, with the command that ends the Java process that may be left.
- Results folders that you choose in the app stay in its list after a restart.
- While a search works, you see how many placements it has tried and the best power so far.
- One line says what an algorithm is, for example "a search, 130 tries". It also says if the search was too short to show what it can do, or if a simple rule was better.
- Your own placement (`Given`) comes first, with its answer and the names of your hosts.
- The app and `lattora run` show [CPU overcommit](SCENARIOS.md#cpu-overcommit-hosts-that-promised-more-cores-than-they-have): a line beside a host marks what is above its real cores, and the page says what the simulation leaves out. `e` on a scenario changes the overcommit and the CPU use of its VMs.
- The settings of a run say what this computer has too little of, memory or disk, in every size of the window.
- A run that failed says why, what helps, and shows it: how much memory the VMs need and how much the hosts have, or how far the run came.
- A run whose record is damaged says so on its own page. All other runs still work.
- The details of a run are in plain words. `m` shows the exact terms and everything that was recorded.
- Experiments have plain names, such as "Pack 48 VMs onto unequal hosts". `lattora presets` and `lattora results` show them in a terminal next to the real names.

**New: `lattora run` shows its result as a picture**

- In a terminal you see one moving line, and at the end the placement, the comparison of the algorithms and the commands that can follow. A file, a pipe, `--plain` and `--json` get the same lines as before.

**Changed**

- Every command starts faster, because the package now brings its Python files compiled. `lattora --version` needs less than half of the time. On the computer where it was measured, the first picture of an installed app is there after a tenth of a second, and the whole first page after a fifth.
- The app works in terminals with 16, 256 or all colours, without colours, without UTF-8, on a light background, and from 60 × 18 up to very large windows. `LATTORA_MOTION=off` shows everything without movement. After `Ctrl+Z` and `fg`, the app and `lattora run` go on properly.
- In the app, `F2` to `F5` open a new run, all runs, and this computer (`F4` and `F5`). `Ctrl+1` to `Ctrl+4` are gone.
- The check of the computer no longer leaves a folder in your results. Folders that are there already stay.
- Output that cannot be written, because a window was closed, a pipe has no reader or a disk is full, no longer stops a run or changes its exit code. `lattora run --json` then says on stderr where the run is. A command whose only result is text, such as `lattora results show` or `--dry-run`, ends with an error when that text is lost.
- The app ends when its window is gone, also with `nohup`. Your runs go on.

## 2.12.0 (2026-12-31)

**New: hosts that have promised more CPU cores than they have**

- Most real clusters give their VMs more cores together than the hosts have, because the VMs do not use all of them. Lattora still refuses that, but now you can allow it with two numbers: `--set overcommit.cpu=1.5` for at most 1.5 promised cores for each real one, and `--set workload.utilization=0.4` if your VMs use 40 % of their CPU. This works in `lattora inventory`, `lattora config new scenario` and `lattora run`. See [the guide](SCENARIOS.md#cpu-overcommit-hosts-that-promised-more-cores-than-they-have) with an example to copy, and how to find both numbers for your servers.
- It applies to all algorithms, to your own placement (`Given`), to the proven optimum of `lattora compare` and to the independent check, which repeats every search as before.
- There are limits: the ratio is at most 16, and above 4 there is a warning. The CPU that the VMs really use never exceeds a host, no VM has more cores than its host, and memory, network and disk are never overcommitted.
- `lattora placement` shows for every host how many cores it has promised, such as `24/16 (150 %)`, and how much of its CPU is in use.
- **Read this with every such result:** all VMs use the same part of their CPU all the time. Busy moments and waiting for a core are not simulated, so real VMs may be slower. Every answer and report says so.
- Runs without the two numbers have the same files, numbers and hashes as before.

**Changed**

- `workload.utilization` can be any part from 0.01 to 1, also without overcommit. Before, only 1.0 was possible. The speed that a core uses is rounded up to a multiple of 8 MIPS, so the use is never calculated too low.
- If your own placement gives out too many cores, the message says which ratio it needs, how much of their CPU the VMs can use at most, and what a higher ratio cannot solve, such as too little memory. If a VM has more cores than its host, the message names that VM.
- If your VMs cannot fit only because the hosts have too few cores, the error now names a ratio with which they fit, or says that nobody knows if a higher one is enough.
- Older versions of Lattora refuse to show or check a run with these numbers, also after `lattora rollback`.

## 2.11.2 (2026-12-31)

- After an update Lattora removes old versions of itself and says how much space is free again. Each one needed about 390 MB, and until now all of them stayed. The active version and the one that `lattora rollback` goes back to are kept, and so is every version that is still in use. Results, settings and logs are never touched. When you update from an older version, the next `lattora update` does this for the first time.

## 2.11.1 (2026-12-31)

- Lattora now runs in WSL without systemd. It stopped there with "Cannot verify Linux/cgroup memory", because nothing limits the memory and so one file does not exist.

## 2.11.0 (2026-12-31)

**New: is the placement that you have today a good one?**

- Give Lattora a CSV file that says on which host each of your VMs runs now, by the names of your VMs and hosts: `lattora inventory --vms vms.csv --hosts hosts.csv --placement now.csv --output mine.json`. `lattora config new scenario` has the same option. See [the guide](SCENARIOS.md#compare-where-your-vms-run-now) with an example to copy.
- The run scores, simulates and checks your placement next to the algorithms, under the name `Given`. It says how many hosts and watts your placement needs, and what the best one that was found needs. The answer also says what it assumes: every VM at full CPU load, and empty hosts off or on. `lattora compare` says if a placement is proven to be the best possible.
- `hosts.csv` can have the column `name`. Equal hosts can then be in any order, and `lattora placement` shows the names of your hosts. The names are stored in the configuration and in every run. If your hosts have names, `now.csv` must use them: a number alone could mean another host.
- `lattora placement --algorithm Given` shows your placement host by host, and `lattora report --baseline Given` compares every algorithm with it.
- A mistake in the file stops the command before anything runs, and the message names the row. A placement that needs more than a host has is refused, with the host, the resource and both numbers. The run uses exactly the file that was checked, also if you change yours meanwhile. The command that repeats a run uses the copy that the run kept, with the new option `lattora run --placement FILE.csv`.
- Runs without `Given` have the same files, numbers and hashes as before.

**Changed inside**

- All placement algorithms are now in one list in the engine, and every result passes the same check before it counts. The checker keeps its own list, written by hand. [CONTRIBUTING](CONTRIBUTING.md) says how to add an algorithm.
- If an algorithm fails, the run now names the case that really failed, and keeps the first failure if a second one follows.

## 2.10.0 (2026-12-31)

**New: a moving picture while you install and update**

- The first installation shows a hall of servers. Every megabyte that arrives is a block, and at the end the blocks become the name.
- `lattora update` shows your version and the next one on three wheels. The new number is built from what is downloaded, and it turns to the front when it is active. Below the picture you see the step, how much is downloaded, how fast, and the time left. You see it when you update from 2.10.0.
- At the end, `lattora update` says what is new since your version and how to go back. `lattora update --check` says what is new and which command installs it. `lattora rollback` looks the same way.
- `LATTORA_MOTION=off` shows a quiet list of the steps instead. Small windows get a list too. If the picture has a problem, the installation goes on without it.
- If something fails, the screen says why, what to do, and which version is active.
- An update moves the unpacked files instead of copying them. It is faster and needs about 390 MB less free space. All checks are still done.
- Without a terminal, the output is still plain lines, with one short line before the download and one before the installation. `NO_COLOR` and terminals without UTF-8 work too.

**Fixed**

- If an update or installation was killed, the next `lattora update` removes the download and the half-installed version it left, also when there is nothing new. `lattora update --check` removes nothing.
- An installation that is stopped in the middle can no longer leave a first version without its command.
- The installer only adds its lines to your shell configuration. On a full disk, your own lines stay as they were.
- `lattora update | head -1` now finishes the update without an error.
- `lattora report` and `lattora validate` now also take the name of a run or `latest`, as the other commands do.
- In the terminal app, the details of a past run open again.

## 2.9.0 (2026-12-30)

**New: see which VM goes on which host**

- `lattora placement RUN` shows the best placement that a finished scenario run found: the VMs of each host by your own names, how full the host is, its predicted power, and which hosts stay empty. `--algorithm` and `--replication` choose another one. See [the guide](SCENARIOS.md#which-vm-goes-on-which-host).
- `--output FILE.csv` writes the host of every VM to a file. For a big run, the answer itself shows only the first hosts.
- The result of a scenario run now says how many hosts each algorithm used.
- `lattora results show` now says which file of a run is missing or damaged, and the JSON answers of `compare` and `report` warn about a diagnostic run.
- [Measured](docs/measured-limits.md): ten different workloads with 10,000 VMs each took 36 minutes with eight workers. In all ten, a short `HO` search gave 15.6 to 15.8 % less predicted power than `FirstFit`.

## 2.8.0 (2026-12-30)

**New: a whole experiment in one command, without a file**

- `lattora config new` makes an experiment from options such as `--host count=2,pes=16,...` and `--vm count=9,pes=2,...`. With `--output -` you can send it straight to `lattora run --profile scenario --config -`. See [the guide](EXPERIMENTS.md#experiments-without-a-json-file).
- `--set hosts.0.count=8` changes one value of a preset or a file for one run. The run keeps the changed version, so it can be repeated.
- `lattora config schema scenario` and `lattora config schema dynamic` list every key with its unit, limits and meaning.
- `lattora inventory` can now replace a file, change values with `--set`, write to a pipe and answer with `--json`.
- `lattora compare` now also works for dynamic runs.
- The JSON result of a dynamic run says how many hosts were in use at most, so you can see if fewer servers would do.
- `lattora run --dry-run --json` says how long the same experiment took before on your computer.
- [Measured sizes and times](docs/measured-limits.md): up to 20,000 VMs in static and 100,000 VMs in dynamic runs. In one test with 10,000 VMs, a short `HO` search gave practically the same predicted power as one of almost 8 hours.

## 2.7.0 (2026-12-30)

**New: long runs in the background**

- `lattora start` begins a run and answers at once. The run goes on after the command, the terminal or your AI agent has ended.
- `lattora wait RUN` shows the result when the run ends. If it still works after 100 seconds (or `--timeout`), the exit code is 3.
- `lattora logs RUN` shows the last lines of its log. `lattora cancel RUN` stops it as Ctrl+C does.
- If the program that leads a run was killed but its Java process still works, Lattora now says so and names the process.

**Fixed**

- `lattora report` stopped with an error if a comparison had a clear result (`LOWER` or `HIGHER`). This was so since 2.5.0.
- A run now uses its own copy of your configuration and list of VMs. Before, if you changed the file in the first seconds of a run, the run could use the new numbers and still say `PASS`. `validate`, `compare` and `report` refused such a run.
- If Java runs out of memory, Lattora now tells you to use a larger `--heap-mib`.
- A stress run with its own size is no longer listed with the name of a preset.
- After a run was stopped on purpose, agents are now told to ask you before they start it again.

## 2.6.0 (2026-12-30)

**New: let your AI agent use Lattora**

- Installing or updating Lattora adds a small skill file for Claude Code and Codex, if you use them. So you can just ask your agent for an experiment. `lattora agent remove` takes it away and keeps it away; `install.sh --no-agent-skill` never adds it.
- `lattora agent` prints a short guide for agents: the usual steps, what to ask you, and what a simulation does not prove.
- `--json` gives one JSON object for `run`, `validate`, `compare`, `report` and `doctor`. Errors have a fixed code and say how to fix the problem. The format is beta, so fields may still change. With `--json`, a big run asks for `--yes` first.
- New commands: `lattora results` lists your runs and shows their numbers, `status` shows what works now, `explain` says why a run failed, and `presets` lists the ready examples.
- A run whose program was killed is now shown as `lost` instead of running forever.
- Closing the terminal now stops a run cleanly, like Ctrl+C. Runs started with `nohup` go on.

## 2.5.1 (2026-12-30)

- Lattora now works where the home folder cannot be written, such as in the sandbox of an AI agent. If the results folder is read-only, it stops before any work and prints the exact command to use.
- Help and dry runs answer in under a second, and small runs take about half the time, because the installed app is checked once per command instead of up to five times.
- `validate`, `doctor` and `rollback` have their own `--help`.

## 2.5.0 (2026-12-30)

- `lattora report DIRECTORY` turns a finished scenario or dynamic run into a readable report with tables and charts: one HTML file, a text version and CSV files. See [the guide](EXPERIMENTS.md#turn-a-run-into-a-report).
- It says that one method is better only if enough independent workloads support it. Otherwise it says `NO_CLAIM` and why.

## 2.4.0 (2026-12-30)

- `RuleStartHO` can now plan moves in dynamic runs. It is an `HO` that starts from the plan of the simple `Drain` rule, so no round is planned worse than by that rule.
- In [our study](docs/dynamic-planners.md) it saved clearly more energy than plain `HO` in five of six settings, and about as much as `Drain`.
- The example `day-planners` compares it with the other planners.

## 2.3.0 (2026-12-30)

**New: does moving running VMs pay off?**

- `lattora run --profile dynamic` runs VMs that arrive, finish and move, from your own list or drawn from your settings. It then checks the run and shows energy, delays and moves for each planner. See [the guide](EXPERIMENTS.md#dynamic-workloads).
- Four ready examples, such as `--preset day-hosts-off`: one day on 12 servers where moving VMs saves 1.9 to 3.9 % energy.
- `HO`, `GA` and `RandomSearch` can now plan moves too, each with the same number of tries. In the example `day-planners` the simple `Drain` rule still saves the most in total.
- `lattora validate` and the results list work for these runs. The checker repeats every case, and every search in small runs.

## 2.2.0 (2026-12-30)

**New: your own scenarios**

- `lattora run --profile scenario` runs an experiment that you describe in a JSON file, or one of the ready presets. See [SCENARIOS.md](SCENARIOS.md).
- `lattora inventory` builds such a file from CSV lists of the VMs and servers you really have.
- Choose what to optimize: power, highest CPU use, or a weighted mix of both.
- Empty servers can count as switched off or as idling. This can change which placement is best.
- A workload is refused only if it is proven that no placement exists.

**New: fairer comparisons**

- `lattora compare` shows how far each algorithm is from the best known or proven placement, on the same workloads.
- More competitors: two greedy rules, two kinds of random search with the same budget, and `RuleStartHO`, an HO that starts from the simple rules.
- Validation repeats every search from its recorded seed, so changed results are found.

**New: workloads that change over time (first part)**

- VMs arrive, wait, run and leave, servers switch off and boot, and running VMs can move. It answers how much energy moving VMs saves and what it costs in delay. See [the model](docs/dynamic-model.md).
- For now this runs only from the engine JAR, with one planner called `Drain`. See [how to run and check it](docs/dynamic-format.md#9-running-and-checking).

**Fixed**

- Server settings that the simulator cannot run are refused before the start.
- Configuration files that start with a byte order mark get a clear message.
- A JAR built in a linked Git worktree records the right commit.

## 2.1.0 (2026-10-05)

- First standalone app: the terminal workbench with Java, Python and all checks included, for Linux x86-64, Linux ARM64 and Apple Silicon macOS.
- Smoke, Explore and frozen Research profiles, and configurable Stress runs.
