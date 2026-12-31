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


def engine_now(args):
    """The hash of the engine that a run would use, or None if it is only built after the start."""
    root = tuning.ROOT
    jars = [*root.glob('engine/app.jar')] if lattora_context.get_context(root).bundled else [*root.glob('target/lattora-*.jar')] if args.skip_build else []
    try:
        return shared.sha256(jars[0]) if len(jars) == 1 else None
    except OSError:
        return None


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
        names = os.listdir(folder)
        if 'runner.json' not in names and tuning.PLAN not in names:
            return NOTHING, {}          # No run, for example a report.
        data = runs.read(folder)
        if data is None or data['damaged']:
            return NOT_CHECKED, {}
        if data['profile'] != tuning.PHASE:
            return NOTHING, {}
        if data['state'] == 'complete':
            return self.complete(folder, data)
        # It has no answer, but somebody can have seen how the test began. The record of a run that ended by itself has a hash; that of a lost or working one has none.
        if not any(part['phase'] == tuning.EVALUATION for part in data.get('parts') or ()):
            return NOTHING, {}
        ended = data.get('exit_code') is not None
        if ended:
            tuning_record.unchanged(folder, load(folder/'runner.json'))
        if drawn_from(data['resolved_config']) != self.drawn or (
                data['resolved_config'] == self.resolved and data['populations'] == self.populations and self.engine in (None, data['artifact_sha256'])):
            return NOTHING, {}          # Other workloads, or the same experiment without an end: that is no second look and no evidence.
        return TESTED if ended else NOT_CHECKED, {}

    def complete(self, folder, data):
        """The hashes are looked at for every run, all the rest only for a run that matters. That keeps the start quick."""
        tuning_record.unchanged(folder, load(folder/'runner.json'))
        plan = load(folder/tuning.PLAN)
        if plan['tuning_version'] != tuning.VERSION:
            return NOT_CHECKED, {}
        same = tuning.with_workloads(plan, None) == self.plan
        if not same and self.workloads.isdisjoint(plan['sets'][tuning.EVALUATION]['workloads']) and drawn_from(scenario.resolve_config(plan['config'])) != self.drawn:
            return NOTHING, {}
        runs.result(data)
        return SAME if same and self.engine in (None, data['artifact_sha256']) else TESTED, data


def earlier_runs(output_dir, plan, engine, limit=SEARCH_SECONDS):
    """What the other tuning runs in this folder mean, as it goes into runner.json. `tested_before`: other experiments that have tested on one of these workloads. Then the test is not
    new any more: somebody has seen its result. `same_experiment_as`: finished runs with the same plan and the same engine, the oldest first. They make the same choice and the same
    test, so it is no second look at the workloads. It also is no second proof. With another engine the numbers can differ, so that is another experiment. If the engine is not
    known yet, runs with the same plan are in `same_plan_as`. `not_checked`: runs of which nobody knows if they have tested on these workloads."""
    search, found, end = Search(plan, engine), {TESTED: [], SAME: [], NOT_CHECKED: []}, time.monotonic() + limit
    parent = Path(output_dir)
    try:
        folders = sorted((path for path in parent.iterdir() if path.is_dir() and (path.name.startswith(tuning.PHASE + '-') or (path/tuning.PLAN).is_file())), reverse=True)
    except OSError:
        folders = []
    for folder in folders:
        try:
            what, data = search.judge(folder) if time.monotonic() < end else (NOT_CHECKED if (folder/'runner.json').exists() or (folder/tuning.PLAN).exists() else NOTHING, {})
        except Exception:               # A damaged file can break any rule.
            what, data = NOT_CHECKED if folder.is_dir() else NOTHING, {}        # Somebody can delete it just now.
        if what != NOTHING:
            found[what].append((str(data.get('started_at')), folder.name))
        if what == SAME:                # All that was said about the first run holds for the new one too. Who is still there speaks for itself.
            found[NOT_CHECKED] += [('', name) for name in (*data[TESTED], *data[NOT_CHECKED]) if not (parent/name).is_dir()]
    names = {what: list(dict.fromkeys(name for _, name in (sorted(entries) if what == SAME else entries))) for what, entries in found.items()}      # Two runs of one second have no order in their names.
    return names if engine else {'same_plan_as' if what == SAME else what: entries for what, entries in names.items()}


def warnings(args):
    """What a person must know before the start."""
    return tuning_text.not_new(earlier_runs(args.output_dir, args.plan, engine_now(args), LOOK_SECONDS), args.resolved['master_seed'])
