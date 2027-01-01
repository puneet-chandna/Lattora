---
name: lattora-vm-placement
description: Run and explain VM placement experiments with the lattora command. Use when the user wants to place virtual machines on hosts, compare placement algorithms, check if their current placement could use fewer servers or less power, see what moving VMs saves or costs, or read Lattora results. It simulates; it does not change real servers.
---
Lattora simulates the placement of VMs on hosts and checks every result with a second program.

1. Run `lattora agent` first. It is the guide for the installed version.
   If the command is not found, try `~/.local/bin/lattora`. If `lattora agent` is unknown, use `lattora --help`.
2. In a sandbox, add `--output-dir ./lattora-results` to commands that write, and do not use `lattora start`: the sandbox can end its run.
3. Ask the user before a big run (`--yes`), `lattora update`, `lattora rollback` or `lattora uninstall`.
4. Without data of their own, `lattora run --profile dynamic --preset recorded-cloud --json` replays real VMs of a cloud. With its numbers always say: 180 equal servers and 10 % CPU use are assumed, it is one sample, and the saving by switching off is calculated.
5. Every result is simulated. Never say that it proves savings in a real datacenter, and say only what `claims` in the output allows.
