"""What the earlier tuning runs in a results folder mean for a new one: has one of them tested on the same workloads?

Only a run that `lattora results show` accepts is believed. A run that cannot be checked is named too, because a missing warning would look like
"never tested". What a run says about others is never copied: those that are still there are looked at themselves, and the others are named as not checked.
"""
import json
import os
from pathlib import Path
import time

import lattora_context
import lattora_runs as runs
import research_runner as shared
import scenario_runner as scenario
from stress_validator import load
import tuning_record
import tuning_runner as tuning
import tuning_text

SEARCH_SECONDS, LOOK_SECONDS = 10, 1        # In a run, and before it starts.
NOTHING, TESTED, SAME, NOT_CHECKED = 'nothing', 'tested_before', 'same_experiment_as', 'not_checked'
OWN = 'runner.json', 'tuning-request.json', tuning.SELECTION, f'{tuning.PHASE}.jar'      # Other programs write a plan.json too, but none of these next to it.


def engine_now(args):
    """The hash of the engine that a run would use, or None if it is only built after the start."""
    root = tuning.ROOT
    jars = [*root.glob('engine/app.jar')] if lattora_context.get_context(root).bundled else [*root.glob('target/lattora-*.jar')] if args.skip_build else []
    try:
        return shared.sha256(jars[0]) if len(jars) == 1 else None
    except OSError:
        return None


def is_run(folder):
    """Has a tuning run made this folder? Somebody can have given it another name."""
    names = os.listdir(folder)
    return folder.name.startswith(tuning.PHASE + '-') and 'runner.json' in names or tuning.PLAN in names and any(name in names for name in OWN)


def drawn_from(resolved):
    """What two configurations have in common if they draw the same VMs for the same hosts."""
    return [resolved['name'], resolved['master_seed'], resolved['vms'], [{key: value for key, value in host.items() if key != 'names'} for host in resolved['hosts']]]


class Search:
    """`engine` is None if nobody knows it yet. Then a run with the same plan counts as the same experiment here."""
    def __init__(self, plan, engine):
        self.engine, self.resolved = engine, scenario.resolve_config(plan['config'])
        self.workloads, self.populations = set(plan['sets'][tuning.EVALUATION]['workloads'] or ()), [setting['population'] for setting in plan['settings']]
        self.plan, self.drawn = json.loads(tuning.file_bytes(tuning.with_workloads(plan, None))), drawn_from(self.resolved)

    def judge(self, folder):
        """(what this folder is for the new run, its runner.json)."""
        data = runs.read(folder)
        if data is None or data['damaged']:
            return NOT_CHECKED, {}
        if data['profile'] != tuning.PHASE:
            return NOTHING, {}
        if data['state'] == 'complete':
            return self.complete(folder, data)
        # It has no answer, but somebody can have seen how its test began, or will see it soon if the run still works or nobody knows if it does. The record of a run that ended by
        # itself has a hash; that of a lost or working one has none.
        ended = data.get('exit_code') is not None
        if (ended or data['state'] == 'lost') and not any(part['phase'] == tuning.EVALUATION for part in data.get('parts') or ()):
            return NOTHING, {}
        if ended:
            tuning_record.unchanged(folder, load(folder/'runner.json'))
        if drawn_from(data['resolved_config']) != self.drawn or (
                data['resolved_config'] == self.resolved and data['populations'] == self.populations and self.engine in (None, data.get('artifact_sha256'))):
            return NOTHING, {}          # Other workloads, or the same experiment without an end: that is no second look and no evidence.
        return TESTED if ended else NOT_CHECKED, {}

    def complete(self, folder, data):
        """The hashes are looked at for every run, all the rest only for a run that matters. That keeps the start quick."""
        tuning_record.unchanged(folder, load(folder/'runner.json'))
        plan = load(folder/tuning.PLAN)
        if plan['tuning_version'] != tuning.VERSION:            # Its plan can mean something else, but its VMs and hosts are in the record.
            return NOT_CHECKED if drawn_from(data['resolved_config']) == self.drawn else NOTHING, {}
        same = tuning.with_workloads(plan, None) == self.plan
        if not same and self.workloads.isdisjoint(plan['sets'][tuning.EVALUATION]['workloads']) and drawn_from(scenario.resolve_config(plan['config'])) != self.drawn:
            return NOTHING, {}
        runs.result(data)
        return SAME if same and self.engine in (None, data['artifact_sha256']) else TESTED, data


def earlier_runs(output_dir, plan, engine, limit=SEARCH_SECONDS, own=None, known=None):
    """What the other tuning runs in this folder mean, as it goes into runner.json. `tested_before`: other experiments that have tested on one of these workloads. Then the test is not
    new any more: somebody has seen its result. `same_experiment_as`: finished runs with the same plan and the same engine, the oldest first. They make the same choice and the same
    test, so it is no second look at the workloads. It also is no second proof. With another engine the numbers can differ, so that is another experiment. If the engine is not
    known yet, runs with the same plan are in `same_plan_as`. `not_checked`: runs of which nobody knows if they have tested on these workloads, also those that still work.
    `own`: the folder of the new run. `known`: what the same search has found before. What was sure then stays, and so does a run that is gone now."""
    search, found, end = Search(plan, engine), {TESTED: [], SAME: [], NOT_CHECKED: []}, time.monotonic() + limit
    parent = Path(output_dir)
    try:
        folders = sorted((parent/name for name in os.listdir(parent) if os.path.isdir(parent/name) and parent/name != own), reverse=True)     # Path.is_dir and is_file can fail before Python 3.14.
    except (FileNotFoundError, NotADirectoryError):
        folders = []
    except OSError:                     # Nobody can say what is in there.
        folders = []
        found[NOT_CHECKED].append(('', parent.resolve().name))
    for folder in folders:
        try:
            what, data = (NOTHING, {}) if not is_run(folder) else search.judge(folder) if time.monotonic() < end else (NOT_CHECKED, {})
        except Exception:               # A damaged file can break any rule.
            what, data = NOT_CHECKED if os.path.isdir(folder) and folder.name.startswith(tuning.PHASE + '-') or os.path.isfile(folder/tuning.PLAN) else NOTHING, {}        # Or somebody deletes it just now.
        if what != NOTHING:
            found[what].append((str(data.get('started_at')), folder.name))
        if what == SAME:                # All that was said about the first run holds for the new one too. Who is still there speaks for itself.
            found[NOT_CHECKED] += [('', name) for name in (*data[TESTED], *data[NOT_CHECKED]) if not os.path.isdir(parent/name)]
    sure = {name for what in (TESTED, SAME) for _, name in found[what]}
    for what, entries in (known or {}).items():
        found[what] += [('', name) for name in entries if name not in sure and (what != NOT_CHECKED or not os.path.isdir(parent/name))]
    sure.update(name for what in (TESTED, SAME) for name in (known or {}).get(what, ()))
    found[NOT_CHECKED] = [entry for entry in found[NOT_CHECKED] if entry[1] not in sure]
    names = {what: list(dict.fromkeys(name for _, name in (sorted(entries) if what == SAME else entries))) for what, entries in found.items()}      # Two runs of one second have no order in their names.
    return names if engine else {'same_plan_as' if what == SAME else what: entries for what, entries in names.items()}


def warnings(args):
    """What a person must know before the start."""
    return tuning_text.not_new(earlier_runs(args.output_dir, args.plan, engine_now(args), LOOK_SECONDS), args.resolved['master_seed'])
