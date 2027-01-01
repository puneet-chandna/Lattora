#!/usr/bin/env python3
"""Make the list of VMs of the preset `recorded-cloud` again, from the trace that Microsoft has published.

Download "Azure Trace for Packing 2020" first (53 MB, CC-BY 4.0):
https://github.com/Azure/AzurePublicDataset/blob/master/AzureTracesForPacking2020.md

    python3 scripts/recorded_cloud_sample.py DOWNLOADED.zip --output vms.csv

docs/recorded-cloud.md says what is taken, what is left out and why. This program is not part of the installed app.
"""
import argparse
from contextlib import contextmanager
import hashlib
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import zipfile

import dynamic_model as model
import research_runner as shared

ORIGINAL = 'af967499c4f2c38bb37f8fbb202768115cff6c2e522272a498a414762d85fe16'       # SHA-256 of the download, on 1 January 2027.
MEMBER_BYTES = 1 << 30
SHARE, DAYS, DAY_MS = 600, 14, 86400000
MACHINE = 12                # One of the 35 kinds of servers. It fits nearly all VMs, and its CPU is what fills up first.
# One server of this kind. The trace has only parts of a server, so these sizes are our units: 1,000 parts of CPU, and round numbers for the rest.
SERVER = {'pes': 1000, 'mips_per_pe': 1, 'ram_mib': 262144, 'bw_mbps': 40000, 'storage_mib': 4000000}
EDGE_MS = 3600000           # A VM that ends so close to the end of the recording would end before it in one case and after it in another.


@contextmanager
def opened(archive):
    """The database of the download. Only the known file is read."""
    found = shared.sha256(Path(archive))
    if found != ORIGINAL:
        raise ValueError(f'This is not the file that was used: its SHA-256 is {found}, not {ORIGINAL}')
    with tempfile.TemporaryDirectory() as folder, zipfile.ZipFile(archive) as packed:
        member, = (entry for entry in packed.infolist() if entry.filename.endswith('.sqlite'))
        if member.file_size > MEMBER_BYTES:
            raise ValueError('The database is too large')
        path = Path(folder)/'trace.sqlite'
        with packed.open(member) as source, path.open('wb') as target:
            shutil.copyfileobj(source, target)
        connection = sqlite3.connect(f'{path.as_uri()}?mode=ro', uri=True)
        try:
            yield connection
        finally:
            connection.close()


def sizes(connection):
    """{VM type: its part of the CPU, memory, network and disk of one server}. A type that does not run on this kind of server is not there."""
    return {row[0]: row[1:] for row in connection.execute('select vmTypeId, core, memory, nic, ssd from vmType where machineId = ?', (MACHINE,))}


def chosen(vm_id, number, share=SHARE):
    """One VM of `share`, by its number in the trace. So the same VMs are always taken, and those of two samples are never the same."""
    return (vm_id * 2654435761 >> 7) % share == number


def whole(part, size):
    """A part of a server in whole units, rounded up. What is only a rounding error of the trace is none."""
    amount = part * size
    return max(1, round(amount) if abs(amount - round(amount)) < 1e-6 else int(amount) + 1)


def rows(connection, number=0, first_day=0, days=DAYS, share=SHARE):
    """(rows of the trace, counts) of one sample. A VM that was there before the first day arrives at time 0 with the time that it still had."""
    kinds, horizon, found = sizes(connection), days * DAY_MS, []
    counts = {'too_large': 0, 'at_the_start': 0, 'end_moved': 0}
    for vm, kind, start, end in connection.execute('select vmId, vmTypeId, starttime, endtime from vm order by vmId'):
        if not chosen(vm, number, share):
            continue
        since = round((start - first_day) * DAY_MS)
        until = model.MAX_TIME_MS if end is None else round((end - first_day) * DAY_MS)
        if since >= horizon or until <= 0:
            continue
        if kind not in kinds:
            counts['too_large'] += 1
            continue
        if abs(until - horizon) < EDGE_MS:
            until = horizon + DAY_MS
            counts['end_moved'] += 1
        counts['at_the_start'] += since < 0
        arrival = max(0, since)
        cpu, memory, network, disk = kinds[kind]
        found.append((arrival, since, vm, min(max(1, until - arrival), model.MAX_TIME_MS), whole(cpu, SERVER['pes']), SERVER['mips_per_pe'],
                      whole(memory, SERVER['ram_mib']), whole(network, SERVER['bw_mbps']), whole(disk, SERVER['storage_mib'])))
    found.sort()
    return [(index, entry[0], *entry[3:]) for index, entry in enumerate(found)], counts


def trace(entries):
    return ('\n'.join([','.join(model.TRACE_FIELDS), *(','.join(map(str, entry)) for entry in entries)]) + '\n').encode()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument('archive', type=Path, help='the downloaded .zip file')
    parser.add_argument('--number', type=int, default=0, choices=range(SHARE), metavar=f'0..{SHARE - 1}', help='which of the samples; the preset has number 0')
    parser.add_argument('--output', type=Path, required=True, help='new file')
    options = parser.parse_args(argv)
    try:
        with opened(options.archive) as connection:
            found, counts = rows(connection, options.number)
        data = trace(found)
        with options.output.open('xb') as file:
            file.write(data)
    except (OSError, ValueError, sqlite3.Error, zipfile.BadZipFile) as error:
        sys.exit(f'{type(error).__name__}: {error}')
    print(f'{len(found):,} VMs, {counts["at_the_start"]:,} of them there at the start. Left out because they do not fit: {counts["too_large"]:,}. '
          f'End moved behind the last moment: {counts["end_moved"]:,}. SHA-256: {hashlib.sha256(data).hexdigest()}')


if __name__ == '__main__':
    main()
