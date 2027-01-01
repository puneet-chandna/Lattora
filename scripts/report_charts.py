"""The charts of both reports, each drawn from the rows of one table (see report_svg)."""
from collections import namedtuple

import recorded_cloud
from report_dynamic import ENERGY, MOVE_RESULTS, SLOWDOWN_GROUPS
import report_svg as svg
from report_tables import Block

Chart = namedtuple('Chart', 'title svg table note')


def strip_note(rows, unit):
    """What the marks mean, only for the marks that are there."""
    counts = [len(row['values']) for row in rows]
    parts = []
    if any(0 < count <= svg.DOTS_UP_TO for count in counts):
        parts.append(f'Each dot is one {unit}. The vertical place of a dot has no meaning.')
    if any(count > svg.DOTS_UP_TO for count in counts):
        parts.append(f'The bar is the middle half of the values (one per {unit}), its line the median, and the thin line the full range.')
    if any(row['mean'] is not None for row in rows):
        parts.append('The diamond is the mean.')
    if any(row.get('low') is not None for row in rows):
        parts.append('The line through the diamond is the interval that the decision uses.')
    return ' '.join(parts)


def chart(title, drawing, table, note=''):
    """A block for the report, or None if there is nothing to draw."""
    return Block('chart', Chart(title, drawing, table, note)) if drawing else None


def mean_of(rows, key):
    return {row[rows.keys[-1]]: row[key] for row in rows.rows}


# Scenario runs

def energy_spread(tables, names):
    cases, means = tables['cases'], mean_of(tables['algorithms'], 'energy_j_mean')
    rows = []
    for name in names:
        values = [(row['energy_j'] / 1000, f'{name}, replication {row["replication"]}: {row["energy_j"] / 1000:,.2f} kJ')
                  for row in cases.rows if row['algorithm'] == name and row['energy_j'] is not None]
        rows.append({'name': name, 'values': values, 'mean': None if means[name] is None else means[name] / 1000, 'note': f'n = {len(values)}'})
    title = 'Simulated energy of every placed case'
    return chart(title, svg.strips(title, 'Simulated energy (kJ), lower is better', rows), cases, strip_note(rows, 'case'))


def difference_strip(tables, title, axis, measure, column, who, names, unit):
    pairs, comparisons = tables['pairs'], tables['comparisons']
    rows = []
    for name in names:
        summary = comparisons.index[(measure, name)]
        values = [(row[column], f'{name}, replication {row["replication"]}: {row[column]:+.2f} %')
                  for row in pairs.rows if row[who] == name and row[column] is not None]
        rows.append({'name': name, 'values': values, 'mean': summary['mean_percent'], 'low': summary['low_percent'],
                     'high': summary['high_percent'], 'note': f'n = {len(values)}, {summary["decision"]}'})
    if not any(row['values'] for row in rows):
        return None
    return chart(title, svg.strips(title, axis, rows, zero=True), pairs, strip_note(rows, unit))


def static_differences(data):
    """Both measures against the baseline."""
    names = [name for name in data['names'] if name != data['baseline']]
    for measure, column, title in (('objective_score', 'objective_percent', 'Objective score'), ('observed_energy_j', 'energy_percent', 'Simulated energy')):
        yield difference_strip(data['tables'], f'{title} against {data["baseline"]}, same workload',
                               f'Difference from {data["baseline"]} (%), negative is lower and better', measure, column, 'algorithm', names, 'replication')


def search_progress(data):
    table = data['tables']['convergence']
    series = [(name, index, [(row['evaluations'], row['mean_best_score']) for row in table.rows if row['algorithm'] == name])
              for index, name in enumerate(data['searches'], 1)]
    placed = table.rows[0]['workloads']
    title = f'Best score after the same number of evaluations (n = {placed} workloads)'
    base = [row['objective_score'] for row in data['tables']['cases'].rows if row['algorithm'] == data['baseline']]
    reference = None
    if data['baseline'] not in data['searches'] and None not in base and placed == len(base):
        reference = f'{data["baseline"]}, one evaluation', data['tables']['algorithms'].index[(data['baseline'],)]['objective_score_mean']
    return chart(title, svg.lines(title, 'Evaluations (logarithmic scale)', 'Mean best objective score (no unit)', series, reference), table,
                 'Lower is better. A line starts when the search has a placement for every one of these workloads.')


def placed_cases(data):
    table = data['tables']['algorithms']
    title = 'Cases with and without a placement'
    return chart(title, svg.stacked_bars(title, 'Cases', [(row['algorithm'], [row['placed'], row['no_placement']]) for row in table.rows],
                                         ('placed', 'no placement'), 0), table)


# Dynamic runs

def energy_split(data):
    table = data['tables']['replanners']
    replications = table.rows[0]['replications']
    title = f'Energy per replication by cause (mean of {replications} replications)'
    rows = [(row['replanner'], [row[f'energy_{part}_kj_mean'] for part in ENERGY]) for row in table.rows]
    return chart(title, svg.stacked_bars(title, 'Energy (kJ)', rows, ('idle', 'CPU', 'boot')), table,
                 'Read it together with the work done: less finished work also needs less energy.')


def ways(data):
    table = data['tables']['ways']
    title = 'Energy by cause, with all servers on, with the empty ones off, and with moves'
    return chart(title, svg.stacked_bars(title, 'Energy (kWh)', [(row['way'], [row[f'{part}_kwh'] for part in ENERGY]) for row in table.rows], ('idle', 'CPU', 'boot'), 0), table,
                 'Moves and switching off save only idle power. The work of the VMs stays the same.')


def fullness(data):
    table = data['tables'].get('fullness')
    if not table:
        return None
    title = 'How full the servers in use were on each day'
    return chart(title, svg.columns(title, 'Day', 'CPU that is reserved (%)', [(str(row['day']), row['reserved_percent'] or 0) for row in table.rows], ('Microsoft names 85 to 90 % for its own servers', 85, 90)), table,
                 'Only the run without moves. The scale starts at 0.')


def servers_in_use(data):
    """The servers in use over the days, without and with moves."""
    table = data['tables']['servers_in_use']
    names = list(dict.fromkeys(row['replanner'] for row in table.rows))
    title = f'Servers in use over {data["cloud"]["days"]:g} days'
    series = [('Without moves' if name == 'None' else f'With moves ({name})', [row['servers'] for row in table.rows if row['replanner'] == name]) for name in names]
    drawing, first = svg.curves(title, 'Day', 'Servers in use', series, 24)
    return chart(title, drawing, table, ' '.join(filter(None, (f'The scale starts at {first:,.0f} servers, not at 0.' if first else '', 'The area between the lines is what moving saved.' if len(names) == 2 and recorded_cloud.less(data['cloud'], data['cloud']['moving'][0]['algorithm']) else ''))))


def dynamic_differences(data):
    tables = data['tables']
    for measure, column, title in (('energy_kj', 'energy_difference_percent', 'Energy'), ('slowdown_mean', 'slowdown_difference_percent', 'Mean slowdown')):
        yield difference_strip(tables, f'{title} against None, same outcome for every VM', 'Difference from None (%), negative is lower and better',
                               measure, column, 'replanner', data['others'], 'replication in which every VM ended the same way')


def sla(data):
    table = data['tables']['replanners']
    title = f'SLA violations of all VMs (n = {table.rows[0]["vms"]:,} VMs per re-planner)'
    return chart(title, svg.ranges(title, 'Share of all VMs (%), lower is better', [(row['replanner'], row['sla_low_percent'], row['sla_high_percent'])
                                                                    for row in table.rows]), table)


def slowdowns(data):
    table = data['tables']['slowdowns']
    groups = [*SLOWDOWN_GROUPS, 'unfinished', 'rejected']
    counted = sum(row['vms'] for row in table.rows if row['replanner'] == data['names'][0])
    title = f'Slowdown of the VMs (n = {counted:,} VMs per re-planner)'
    rows = [(name, [table.index[(name, group)]['percent'] for group in groups]) for name in data['names']]
    return chart(title, svg.panels(title, 'Share of all VMs (%)', groups, rows), table,
                 '"to 1.05" means above the group before it and at most 1.05. Above 1.10 is an SLA violation.')


def moves(data):
    table = data['tables']['moves']
    if not any(row['planned'] for row in table.rows):
        return None
    title = 'Planned moves by result, all replications'
    return chart(title, svg.stacked_bars(title, 'Moves', [(row['replanner'], [row[move] for move in MOVE_RESULTS]) for row in table.rows
                                                          if row['replanner'] != 'None'], MOVE_RESULTS, 0), table)
