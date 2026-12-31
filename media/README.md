# Pictures of the README

Every picture shows real results. This page says where they come from and how to draw them again.

## Banner

`banner-dark.svg` and `banner-light.svg` show a run of Lattora 2.9.0 from 30 December 2026: 26 VMs and 10 equal servers with 32 cores each.
Each block is one VM, and its area is its number of cores. A block falls into the server that the run chose for it, in the
order of the list. The place inside the server is only for the picture. The best placement uses four servers, and the other six switch off.
`lattora compare` proved that no placement needs less power. `FirstFit` found an equally good one in this run.

- `banner/scenario.json` is the experiment: `lattora run --profile scenario --config media/banner/scenario.json`
- `banner/placement.csv` is the answer of `lattora placement RUN --output placement.csv`
- `python3 media/banner/make_banner.py` draws the files again, and the two files in `logo/`. Colours, times and sizes are at its top.

The movement is CSS inside the file. `banner-still-*.svg` is the same picture without it, for readers whose system asks for less motion.

## Charts

`python3 media/make_pictures.py FOLDER_WITH_JETBRAINS_MONO` draws these pictures from the files in `examples/`. Each has a narrow version
for phones, such as `gaps-narrow-dark.svg`. All runs are from 2.9.0 on 30 December 2026.

| Picture | Run | Data |
| --- | --- | --- |
| `gaps-*.svg` | preset `provable-optimum`, then `lattora compare latest` | `provable-optimum-cases.csv`, the file `cases.csv` of the comparison |
| `office-*.svg` | `office.json` | `office-FirstFit.csv` and `office-HO.csv`, both from `lattora placement --output` |

## Installation

`install-dark.gif` and `install-light.gif` show the installer of 2.10.0 with a real package on Linux x86-64, recorded on 30 December 2026 in a
terminal of 80 by 24 cells and an empty home folder. The package came from a server on the same computer at about 40 MB/s, so a normal connection needs
longer. Some seconds of waiting are cut out, but the time at the end is the measured one. `install-still-*.png` are the last pictures, for readers whose
system asks for less motion.

## Terminal app

`app-dark.gif` and `app-light.gif` show the app of 2.13.0 on Linux x86-64, recorded on 31 December 2026 in a terminal of 108 by 32 cells. The run is
the preset `heterogeneous-hosts`, "Pack 48 VMs onto unequal hosts", and the placements and numbers are those of this run. Each film is a run of its own.

A script started the app and pressed the keys: Enter after 2.2 seconds, then → after 7.8, 9.7, 11.6 and 14.2 seconds. What the app wrote was recorded with its times
and then drawn as pictures with a window around them. Only the line with the command at the start was added. Nothing is cut or faster than it was.

The files are 900 pixels wide. `app-still-*.png` are the last pictures, for readers whose system asks for less motion.
