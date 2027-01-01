#!/usr/bin/env python3
"""Turn one finished run into tables, charts and a report.

Supported are `scenario`, `dynamic` and `tuning` runs, given as an experiment directory or as the run directory in it. The run
is validated first and never changed. The report goes to a new folder next to the experiment. The same run and
settings always give the same files. Nothing is sent anywhere.
"""
import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import sys
import tempfile

import dynamic_validator
import lattora_context
from lattora_context import CodedError
import report_dynamic
import report_html
import report_markdown
import report_static
import report_stats
import report_text_dynamic
import report_text_static
import report_text_tuning
import report_tuning
from research_runner import sanitize
from tuning_runner import SETS
import run_validation
import scenario_validator
from stress_validator import digest
import tuning_validator

REPORT_VERSION = 1
ANALYSIS_VERSION = 1
KINDS = {'scenario': (scenario_validator, report_static, report_text_static),
         'dynamic': (dynamic_validator, report_dynamic, report_text_dynamic),
         'tuning': (tuning_validator, report_tuning, report_text_tuning)}
UNSUPPORTED = {
    'statistics': 'Smoke, Explore and Research runs have a frozen analysis that must not get a second set of tests. Read analysis/ in '
                  'the run directory, and check it with lattora validate.',
    'stress': 'Stress runs are descriptive only. Read analysis/summary.csv in the run directory.'}
MANIFEST = 'manifest.json'


def diagnose(directory):
    """The error of an unfinished run or experiment, with what it says about itself, or None if it looks complete."""
    for name, state, good in (('runner.json', 'status', 'complete'), ('run.json', 'state', 'COMPLETE')):
        path = directory/name
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as error:
            return CodedError('VALIDATION_FAILED', f'{name} cannot be read: {error}')
        if not isinstance(data, dict):
            return CodedError('VALIDATION_FAILED', f'{name} is not a JSON object')
        if data.get('action') not in (None, 'profile'):
            return None         # Not an experiment; run_validation says so in its own words.
        if data.get(state) == good and data.get('error') is None:
            return None
        text = f'The run is not complete: {state} is {data.get(state)}.'
        done = data.get('completed_cases', data.get('attempted_cases'))
        if done is not None and data.get('expected_cases') is not None:
            text += f' {done} of {data["expected_cases"]} cases were done.'
        error = data.get('error')
        if error:
            text += ' Recorded error: ' + (f'{error.get("code")}: {error.get("message")}' if isinstance(error, dict) else str(error)).rstrip('.') + '.'
        return CodedError('RUN_NOT_COMPLETE', text + ' A partial run is not evidence, so no report was written.')
    return None


def locate(directory):
    """(run, kind, folder that must stay untouched) of a supported complete run."""
    directory = Path(directory)
    if not directory.is_dir():
        raise ValueError(f'Not a directory: {directory}')
    problem = diagnose(directory.resolve())
    if problem:
        raise problem
    targets = run_validation.validation_targets(directory)
    run, kind = targets[-1]
    if kind in UNSUPPORTED:
        raise CodedError('NOT_SUPPORTED', UNSUPPORTED[kind])
    # A run inside an experiment: a new folder next to it would break the validation of the experiment.
    root = next((parent for parent in run.parents if (parent/'runner.json').is_file()), run)
    return run, kind, root


def input_hashes(run):
    return {path.relative_to(run).as_posix(): digest(path) for path in sorted(run.rglob('*')) if path.is_file()}


def build(run, kind, baseline=None, replay=False):
    """{file name: text} of the whole report. The run is hashed before the check and after the last read."""
    validator, collector, writer = KINDS[kind]
    inputs = input_hashes(run)
    try:
        validation = validator.validate(run, replay)
    except (OSError, ValueError, KeyError) as error:
        raise CodedError('VALIDATION_FAILED', f'The run did not validate, so no report was written: {error}') from error
    data = collector.collect(run, baseline, validation)
    data['replay'] = replay
    report = writer.build(data)
    if input_hashes(run) != inputs:
        raise CodedError('VALIDATION_FAILED', 'The run changed while the report was made; no report was written')
    report.settings = {'baseline': data['baseline'], 'replay_all_searches': replay, **report_stats.settings(), **report.settings}
    files = {table.file: table.csv() for table in report.tables.values()}
    files['report.md'] = report_markdown.markdown(report)
    files['report.html'] = report_html.page(report)
    files['evidence.json'] = report_markdown.as_json(report_markdown.evidence(report, ANALYSIS_VERSION))
    outputs = {name: hashlib.sha256(text.encode()).hexdigest() for name, text in sorted(files.items())}
    files[MANIFEST] = report_markdown.as_json({
        'report_version': REPORT_VERSION, 'analysis_version': ANALYSIS_VERSION, 'kind': kind, 'run_id': report.run_id,
        'lattora_version': lattora_context.get_context().version,
        'validation': validation, 'settings': report.settings, 'inputs': inputs, 'outputs': outputs})
    return files


def inside_run(path):
    """The run or experiment that a place is in, or None. A new or changed file there would make it invalid."""
    return next((parent for parent in (path, *path.parents) if (parent/'run.json').is_file() or (parent/'runner.json').is_file()), None)


def check_target(output, root, overwrite):
    """Refuse an output that could touch the run or anything that is not an old report."""
    if output == root or output.is_relative_to(root) or root.is_relative_to(output):
        raise ValueError('The report must be outside the experiment directory, and must not contain it')
    if other := inside_run(output):
        raise ValueError(f'{other} is another run or experiment. A report in it would make that run invalid; choose another --output')
    if not output.exists() and not output.is_symlink():
        return
    if not overwrite:
        raise CodedError('FILE_EXISTS', f'{output} exists. Choose another --output, or replace an old report with --overwrite')
    try:
        old = json.loads((output/MANIFEST).read_text(encoding='utf-8'))
        known = {MANIFEST, *old['outputs']} if 'report_version' in old else None
    except (OSError, ValueError, KeyError, TypeError):
        known = None
    if known:
        known |= {parent.as_posix() for name in known for parent in Path(name).parents if parent.name}
    found = {path.relative_to(output).as_posix() for path in output.rglob('*')} if known else set()
    if known is None or output.is_symlink() or found - known:
        raise ValueError(f'{output} is not only a report of this command, so it is not replaced'
                         + (': ' + ', '.join(sorted(found - known)[:3]) if known and found - known else ''))


def write(files, output):
    """Write next to the target first, so that a stopped command leaves no half report and keeps the old one."""
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.report-', dir=output.parent) as temporary:
        new = Path(temporary)/'new'
        for name, content in files.items():
            path = new/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding='utf-8', newline='\n')
        if output.exists():
            old = Path(temporary)/'old'
            output.rename(old)
            try:
                new.rename(output)
            except BaseException:
                old.rename(output)
                raise
        else:
            new.rename(output)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog='lattora report', description=__doc__, allow_abbrev=False,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('directory', type=lattora_context.given_run, help='finished scenario, dynamic or tuning run: folder name, its last part, "latest" or a path')
    parser.add_argument('--output', type=Path, metavar='DIR', help='folder of the report (default: <experiment>-report next to it)')
    parser.add_argument('--overwrite', action='store_true', help='replace an older report in that folder')
    parser.add_argument('--baseline', metavar='NAME', help='scenario runs: the algorithm to compare with (default: the first of '
                        + ', '.join(report_static.RULES) + ' in the run)')
    parser.add_argument('--replay', action='store_true', help='repeat every search in the check, however long that takes')
    parser.add_argument('--json', action='store_true', help='with "lattora report": one JSON object on stdout, messages on stderr (beta: fields may still change)')
    return parser.parse_args(argv)


def part_of(run, root):
    """The name of a part of a tuning run, so that its report does not take the place of that of the whole run."""
    found = run.relative_to(root).parts
    return '-' + '-'.join(found[:2]) if found and found[0] in SETS else ''


def make(args, say):
    """Check the run and write its report. Return the folder of the report."""
    run, kind, root = locate(args.directory)
    output = args.output.absolute() if args.output else root.with_name(root.name + part_of(run, root) + '-report')
    output = output.parent.resolve()/output.name
    check_target(output, root, args.overwrite)
    if not lattora_context.writable(output.parent):
        # Never over an older report here: --overwrite was meant for the other folder.
        free = next(name for number in itertools.count(1) if not os.path.lexists(name := output.name + (f'-{number}' if number > 1 else '')))
        raise lattora_context.ReadOnlyFolder(output, '--output', './'+free, root)
    lattora_context.get_context().verify()
    say('Checking the run with its independent validator...')
    files = build(run, kind, args.baseline, args.replay)
    check_target(output, root, args.overwrite)
    write(files, output)
    return output


def main(argv=None, options=None):
    output = make(options or parse_args(argv), lambda text: print(text, flush=True))
    print(f'Report: {sanitize(output/"report.html")}\nAlso there: report.md, tables/ (CSV), evidence.json and {MANIFEST}')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError) as error:
        print(f'Report failed: {sanitize(error)}', file=sys.stderr)
        sys.exit(1)
