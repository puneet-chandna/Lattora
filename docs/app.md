# The app

`lattora` without anything else opens the app in your terminal. It works with the keyboard alone, and also with the mouse. It needs at
least 60 columns and 18 lines; 120 × 34 or more is nicer.

This page says what is on each screen. The keys that work are always in the last line, and `?` shows all of them.

## The picture

Everywhere in the app the servers look the same:

- A tall block is a **host**. Inside it are the **VMs**, as tall as the part of the host that they need.
- The floor of a host is its **power**: the stronger its warm colour, the more. A host without that colour is switched off.
- If there are too many hosts for that, each one is a small tile: the brighter, the fuller (in a light theme: the darker). If even that is too much for the window, a tile or a
  line of a day stands for some hosts together, and the text below says for how many.
- Red is only for errors.
- With [CPU overcommit](../SCENARIOS.md#cpu-overcommit-hosts-that-promised-more-cores-than-they-have), a host is as tall as the cores that it may
  promise. A line beside a host marks what is above its real cores.

When you choose another algorithm, the VMs move to where it has put them.

## Start a run

The first screen has three experiments that take seconds, your own file, and your last runs. `n` shows every experiment, with what it
does, how many cases it has and how long it took here the last time. Press Enter to start.

`e` on an experiment opens its **settings**. You see at once what they lead to: how many placements are tried, and how much memory and disk
the run needs. A value that does not work is marked, with the reason. The settings of `smoke`, `explore` and `research` are fixed; only the seed
and the speed can be changed. In a scenario you can also change the CPU overcommit
and how much of their CPU the VMs use. Everything else in scenario and dynamic experiments is changed in a file, see
[experiments without a JSON file](../EXPERIMENTS.md#experiments-without-a-json-file).

**Your own VMs and hosts:** choose "Your own VMs and hosts" and give the path of a file that
[`lattora inventory`](../SCENARIOS.md#your-own-vms-and-hosts) or `lattora config new` has made. `e` opens the settings of that file. With a
placement of your own there is one more, the **CPU overload**: the page says at once which hosts are overloaded. What you change there is
only for this run, your file stays as it is.

A big run asks first. If something stops a run before it starts, for example too little memory, the page says why and what helps.

## While it works

You see what happens now, how many placements were tried, and the best power that was found so far. When an algorithm has finished, its
placement appears. `l` shows the log.

**A run does not need the app.** Press Esc to do something else, or quit with `q`: the run goes on, also if you close the window. You find it
again in the list, or with `lattora status`. `Ctrl+C` stops the run, after a question.

A run that you start with `lattora run` in a terminal is different: it belongs to that terminal, as with any normal command. If you close the
terminal, the run stops. For a run that must go on, use the app or `lattora start`.

If the program of a run was killed from outside, the run is **lost**. The app says so at once. If its Java process still works, the page also
gives the command that ends it, because Lattora does not end such a process by itself.

## The result

| Key | What it does |
| --- | --- |
| `←` `→` | The next algorithm: the VMs move |
| `↑` `↓` | The next set of VMs, or the next day |
| `,` `.` | One host after another. You can also point at a host with the mouse |
| `m` | What the height of a block means: cores, CPU use, memory, network or disk |
| `e` | Details: all numbers, what was checked, what it means, the files, and the command that repeats the run |
| `v` | Let the second program check the run again |
| `o` | Write a [report](../EXPERIMENTS.md#turn-a-run-into-a-report) for your browser (scenario, tuning and dynamic runs) |
| `x` | Write the placement to a CSV file (scenario runs) |
| `a` | Run it again |

A run that looked for [the best method and setting](../SCENARIOS.md#find-the-best-method-and-setting) has no picture of a placement. Its page says in words what to use and how sure
that is. You start such a run with `lattora run` or `lattora start`, and the app shows it.

The bars compare the energy of all algorithms, and only on the same work: the sets of VMs that all of them placed, or the days on which all
of them finished the same VMs. The heading says how many these are. If there are none, the page says so and shows no percentage. With several
sets, a number is the mean, and "better" means better on average.

Below the bars is one line about the algorithm that you see:

- **"a search, 130 tries"**: it tries many placements and keeps the best one. "Too short" means that the second half of the tries still saved
  one percent or more, so more tries could find a better placement.
- **"a rule"**: it places every VM once and tries nothing else. If a rule was better than a search, the line says that too.

If the run has a placement of your own ([`Given`](../SCENARIOS.md#compare-where-your-vms-run-now)), it comes first, with the answer whether a
better one was found.

If your placement [overloads a host](../SCENARIOS.md#an-overloaded-host-in-your-own-placement), the page lists the overloaded hosts, the worst
first, and each one says how much of its CPU its VMs need, such as **135 %**. The hatched part on top of a host is the CPU that it does not
have. Such a placement has no watts, no energy and no bar, because it is not simulated. The other algorithms are compared as always.

If the VMs use only a part of their CPU, or hosts may promise more cores than they have, the page says so beside the numbers, with what the
simulation leaves out. The details have the full text.

In a small window the numbers and this line stay, and the picture makes room for them. In the details, `m` shows everything that was recorded,
with the exact terms.

## This computer

`F5` shows whether Java works and enough memory is free, and where your results and settings are. Here you can change how much memory Java may
use, check the files of a run again, and choose the colours. An installed Lattora also remembers other results folders that you have chosen:
their runs stay in the list, and come back when a drive is connected again. In a [source checkout](../DEVELOPMENT.md) you can also build Lattora, run its tests
and install Java for the project.

## Keys that work everywhere

`n` new run · `r` all runs · `F5` this computer · `t` the next colours · `?` all keys · `Esc` back · `q` quit · `Ctrl+Z` to the shell, and `fg`
back

## In a shell

`lattora run` in a terminal shows one moving line and then the same picture and comparison. If you send the output to a file or another
program, or use `--plain`, it writes simple lines. Programs should use [`--json`](../EXPERIMENTS.md#use-an-ai-agent).

## If it looks wrong

| | |
| --- | --- |
| Too much movement | `LATTORA_MOTION=off` shows every picture at once |
| Wrong colours on a light terminal | The app asks the terminal if it is light, but not every terminal answers, and in GNU screen it does not ask. `lattora run` never asks, and knows the answer only in a terminal that says its own name. Choose the theme Paper with `t` in the app; `lattora run` follows it. Or set `LATTORA_THEME=light` |
| No colours wanted | `NO_COLOR=1` |
| Boxes or question marks in the picture | The terminal does not use UTF-8, or its font has no such signs. Set `LANG` to a UTF-8 locale, or use `LANG=C` for a picture without special signs |
