"""What the summary of a run says, in plain words for the page with the details.

cloudsim_results writes the exact terms, for programs and for people who know the method. Every rule here gives one of its sentences the same
meaning without them. A sentence that no rule knows stays as it is, so nothing gets lost. The page shows the exact terms on demand.
"""
import re

# (the exact text, the plain one). A plain text can be a function of the match.
NOTES = tuple((re.compile(exact), words) for exact, words in (
    (r'Lowest observed mean energy: (.+) · (.+ kJ)\.', lambda m: f'{m[1]} needed the least energy on average: {m[2]}.'),
    (r'(\S+) found no feasible placement in (\d+) of (\d+) replications\.', r'\1 found no place for all VMs in \2 of \3 sets of VMs.'),
    (r'Descriptive results for this (static|dynamic) workload; no statistical superiority claim\.', 'This describes these VMs and hosts. It is no proof that one algorithm is better in general.'),
    (r'Zero SLA is expected for this strict static workload without contention\.', 'That no VM is late says nothing about the algorithms: here every VM gets all the computing power that it asked for.'),
    (r'Case time includes scalar trace writing; parallel cases overlap\.', 'The time of a case includes writing down its tries, and cases can work at the same time. So do not add the times up.'),
    (r'Diagnostic provenance: this is not clean-source research evidence\.', 'This run was made with --skip-build or from changed source. Use it for tests only, not as evidence.'),
    (r'(\S+): ([\d,]+) finished, ([\d,]+) rejected, ([\d,]+) unfinished · ([\d,]+) moves · ([\d,]+) boots',
     r'\1: \2 VMs finished, \3 found no host, \4 still ran at the end. \5 moves, \6 host starts.'),
    (r'(\S+) against None, all (\d+) replications: (.+)', r'\1 against no moves, all \2 sets of VMs: \3'),
    (r'Replication (\d+), (\S+) against None: the work differs \(finished/rejected/unfinished VMs: (\S+) and (\S+), or not the same ones\), so no saving is given\.',
     lambda m: f'Set {int(m[1]) + 1}, {m[2]} against no moves: not the same VMs were finished ({m[3]} and {m[4]} finished, without a host, still running), so no saving is given.'),
    (r'Replication (\d+), (\S+) against None: (.+) \(same outcome for every VM(?:, (.+))?\)\.',
     lambda m: f'Set {int(m[1]) + 1}, {m[2]} against no moves: {m[3]}. Every VM ended the same way{", with " + m[4] if m[4] else ""}.')))
REPLAY = tuple((re.compile(exact), words) for exact, words in (
    (r'REPLAYED: all (\d+) searches \(([\d,]+) evaluations\) and their final placements match an independent replay from the recorded seeds\.?',
     r'It also repeated every search from the recorded seeds (\1, with \2 tries), and got the same placements.'),
    (r'REPLAYED: all searches of all (\d+) runs match an independent replay from the recorded seeds\.?', r'It also repeated every search of all \1 runs from the recorded seeds, and got the same placements.'),
    (r'CHECKED: this run contains no search to replay\.?', 'There was no search that it could repeat.'),
    (r'CHECKED, NOT REPLAYED: .*', 'It did not repeat the searches, because that takes long for a run of this size. "lattora validate RUN --replay" does it.'),
    (r'CHECKED, NOT FULLY REPLAYED: (\d+) of (\d+) searches replayed exactly; left open: (.*)', r'It repeated \1 of \2 searches exactly. The others are open: \3'),
    (r'REPEATED (\d+) of (\d+) cases with equal rows(.*)', lambda m: f'It also repeated {m[1]} of {m[2]} cases and got the same rows' + repeated(m[3]) + '.')))


def repeated(rest):
    """What else the checker of a dynamic run said."""
    followed = re.search(r' and (\d+) by following some recorded plans', rest)
    rounds = re.search(r'search rounds: (\d+) repeated, (\d+) only checked', rest)
    return ((f'. In {followed[1]} cases it followed some of the recorded plans instead' if followed else '')
            + (f'. It repeated {rounds[1]} searches and only checked the result of {rounds[2]}' if rounds and rounds[2] != '0' else f'. It repeated all {rounds[1]} searches' if rounds else '')
            + ('. It also drew the VMs again' if 'traces drawn again' in rest else ''))


def said(rules, text):
    for exact, words in rules:
        if match := exact.fullmatch(text.strip()):
            return match.expand(words) if isinstance(words, str) else words(match)
    return text


def check(entry):
    """(what was looked at, what came out, did it pass) of one check. `passed` is None if there was nothing to pass."""
    label, status, detail = entry['label'], entry['status'], entry.get('detail') or ''
    if label == 'Independent validation':
        replay = detail.removeprefix('The per-run Python validator passed; recorded outcome.').strip()
        return 'A second program calculated the result again', ('It read the files of the run when the run ended, and found the same. ' + (said(REPLAY, replay.removesuffix('.')) if replay else '')).strip(), True
    if label == 'Result summary':
        return 'The files are the ones that the run wrote', 'They have not changed since then' + ('.' if detail.startswith('The stored hashes of the plan') else ', and the averages on this page fit every single case.'), True
    if label == 'Descriptive analysis':
        return 'The averages', f'The averages{" and how far the cases are apart" if "standard deviations" in detail else ""} that the run wrote down are right.', True
    if label == 'Release verification':
        passed = status == 'RECORDED_PASS'
        return ('This version of Lattora was tested' if passed else 'The tests of this version'), ('It passed all its tests before it was published.' if passed else 'Nothing is recorded about them.') + (
            ' They were not made again on this computer.' if 'NOT_RUN' in detail else ''), passed or None
    if label == 'Build verification':
        when = detail.partition('; originally tested ')[2]
        how = 'An engine that was tested before was used again' if detail.startswith('Verified build reused') else 'The engine was built and tested just before this run' if detail.startswith('Fresh') else 'What is recorded about the build and its tests'
        return ('The engine was tested' if status == 'PASS' else 'The engine was not tested for this run' if status == 'NOT_RUN' else 'The tests of the engine: ' + status.lower().replace('_', ' ')), how + (f'. Its tests were made on {when[:10]}' if when else '') + '.', status == 'PASS' or None
    if label == 'Hypothesis tests':
        if found := re.search(r'(\d+) CLAIM / (\d+) NO_CLAIM', detail):
            return 'The statistical tests', f'In {found[1]} of {int(found[1]) + int(found[2])} comparisons the difference is large and sure enough to claim it. In {found[2]} it is not.', True
        if status == 'RECORDED_PASS' and detail.startswith('The rules were fixed'):
            return 'The test of the choice', detail, True
        return 'No statistical test', 'This run says what happened with these VMs. Only the profile "research" tests if a difference can be claimed.', None
    return label, detail, status.endswith('PASS') or None


def fact(name, value):
    """One line at the top, or None if another line says the same."""
    if name == 'Experiment':
        value = value.replace(' VMs / ', ' VMs on ')
        value = re.sub(r'\bN(\d+)( ·| /) T(\d+)( ·| /) R(\d+)', r'population \1, \3 iterations, \5 sets of VMs', value)
        value = re.sub(r'· R(\d+)\b', lambda m: f'· {m[1]} set{"" if m[1] == "1" else "s"} of VMs', value)
        value = re.sub(r'(\d+) host class(es)?', lambda m: f'{m[1]} kind{"s" if m[2] else ""} of hosts', value)
        value = re.sub(r'· ([\d.]+) h ·', r'· \1 hours each ·', value).replace('unused hosts off', 'empty hosts switch off').replace('unused hosts idle', 'empty hosts stay on')
        return 'What', re.sub(r'\bGiven\b', 'your placement', re.sub(r',(?=[A-Za-z])', ', ', value.replace(' · ', '; ')))
    if name == 'Master seed':
        return 'Seed', value
    if name == 'Completed':
        value = re.sub(r'([\d,]+)/([\d,]+) cases', r'\1 of \2', value)
        return 'Cases', re.sub(r'([\d,]+) evaluations', r'\1 placements tried', value).replace(' · ', ', ')
    if name == 'Cloudlets':
        count = value.partition(' ')[0]
        return 'Work', 'every VM finished its work' if count == '0' else f'{count} VMs failed or were not finished in time'
    if name == 'Elapsed':
        parts = re.sub(r'(\d)s\b', r'\1 s', value).split(' · ')
        return 'Took', parts[0].replace(' total', '') + (', of it ' + ' and '.join(parts[1:]).replace('validation', 'checking') if len(parts) > 1 else '')
    if name == 'Runtime':
        found = re.fullmatch(r'(\d+) workers / ([\d,]+) MiB shared heap(?: · ([\d,]+) MiB sampled peak RSS)?', value)
        return ('Computer', f'{found[1]} case{"" if found[1] == "1" else "s"} at once, {found[2]} MiB of memory for Java' + (f', the engine used about {found[3]} MiB at most' if found[3] else '')) if found else (name, value)
    return name, value


def note(text, unplaced=False):
    """`unplaced`: some algorithm did not place every set of VMs. Then only those that did are compared, and the sentence says so."""
    text = said(NOTES, text)
    return text.replace(' needed the least energy on average', ' needed the least energy on average, of those that placed every set of VMs') if unplaced else text
