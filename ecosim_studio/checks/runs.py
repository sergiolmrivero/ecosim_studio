"""Checks of finished runs: accounts (AC), reproducibility (RP), economics (EC).

They read the files of an execution folder; no model code is imported.
"""
import csv
import json
import math
from pathlib import Path

from ..generate import ECONOMY
from ..project import ProjectError, finding

KEYS = ['scenario', 'run', 'step']
READ_BYTES = 4_000_000_000  # largest table that is read as a whole
NOT_COMPARED = {'simulation', 'observer', 'sim_time', 'time'}
TABLES = ('balance_sheet_initial', 'balance_sheet_final', 'flow_matrix_initial', 'flow_matrix_final')
TEXTS = {
    'AC-01': 'the payments in the row "{place}" do not add up: {gap} is paid without a receiver, or '
             'received without a payer',
    'AC-02': 'the receipts and payments of {place} do not explain the change of their money: {gap} '
             'is missing',
    'AC-03': '{place} held by all sectors differ from what the issuers owe by {gap}',
    'AC-04': 'the net worth of all sectors together differs from the real assets by {gap}',
    'AC-05': '{place}: the stock changed by {gap} more than the payments explain',
}


# ----------------------------------------------------------------------
# accounts
# ----------------------------------------------------------------------

def table_paths(exec_dir):
    """{'baseline/run_0': [files]} of the tables of an execution."""
    folder = Path(exec_dir) / 'results' / 'sfc'
    return {f'{run.parent.name}/{run.name}': sorted(run.glob('*.csv'))
            for run in sorted(folder.glob('*/run_*'))}


def accounting(exec_dir, spec, period=None):
    """(findings, residuals, tables). One finding for each kind of gap, at its first period."""
    tables = table_paths(exec_dir)
    if not tables:
        raise ProjectError('NO_ACCOUNTS', 'This execution has no accounting tables')
    findings, residuals = [], []
    for run, files in tables.items():
        names = {f.stem for f in files}
        if 'gaps' not in names or not set(TABLES) <= names:
            findings.append(finding('AC-01', 'blocking', f'{run}: the accounts were not closed; the '
                                    'run stopped early'))
            continue
        with open(next(f for f in files if f.stem == 'gaps'), encoding='utf-8', newline='') as file:
            residuals += [{**row, 'run': run} for row in csv.DictReader(file)
                          if period is None or int(row['period']) == period]
    labels = {t['label']: t['id'] for t in spec.data['transactions']}
    rows = {}
    for t in spec.data['transactions']:
        rows.setdefault(t['flow_row'], []).append(t)
    seen = set()
    for row in sorted(residuals, key=lambda r: (int(r['period']), r['code'])):
        kind = (row['code'], row['payments'].split(' from ')[0], row['place']
                if row['code'] != 'AC-05' else row['place'].split(', ')[-1])
        if kind in seen:
            continue
        seen.add(kind)
        gap = float(row['gap'])
        text = TEXTS[row['code']].format(place=row['place'], gap=f'{abs(gap):,.2f}'
                                         if abs(gap) >= 0.005 else f'{abs(gap):.2g}')
        items = [i for label, i in labels.items()
                 if f'"{label}"' in row['payments'] or row['payments'].startswith(f'{label} from')]
        more = f'. Payment of this amount: {row["payments"]}' if row['payments'] else ''
        findings.append(finding(
            row['code'], 'blocking', f'Period {int(row["period"]) + 1}: {text}{more}', items,
            period=int(row['period']), measured=gap, threshold=float(row['tolerance']),
            technical=f'{row["run"]}, {row["place"]}'))
    return findings, residuals, {k: [str(f) for f in v] for k, v in tables.items()}


def phase_order(exec_dir, spec):
    """ST-10: the recorded events are those of the specification, in every period."""
    wanted = [p['id'] for p in spec.phases]
    files = sorted((Path(exec_dir) / 'results' / 'phases').glob('*.csv'))
    if not files:
        return [finding('ST-10', 'blocking', 'The run did not record the order of its events')]
    for file in files:
        with open(file, encoding='utf-8', newline='') as text:
            rows = list(csv.reader(text))[1:]
        for start in range(0, max(len(rows), 1), len(wanted)):
            part = rows[start:start + len(wanted)]
            if [r[1] for r in part] != wanted or {r[0] for r in part} != {str(start // len(wanted))}:
                return [finding('ST-10', 'blocking', f'Period {start // len(wanted) + 1}: the events '
                                'did not run in the order of the specification', technical=str(file))]
    return []


# ----------------------------------------------------------------------
# observed values
# ----------------------------------------------------------------------

def observers(exec_dir):
    """{(kind, entity): observer} of an execution."""
    from ..results import read_metadata
    path = Path(exec_dir) / 'metadata.json'
    if not path.is_file():
        raise ProjectError('NOT_FINISHED', 'This run has no results yet')
    return {(o['kind'], o['entity']): o for o in read_metadata(path)['observers']}


def columns_of(observer):
    """Names in the file of an observer, without technical columns."""
    import pyarrow.parquet as pq
    return [c for c in pq.read_schema(observer['file']).names if c not in NOT_COMPARED]


def read_table(observer, variables=None, scenario=None, runs=None, periods=None):
    """Rows of an observer, sorted. Only what is asked for is read, and never more than READ_BYTES."""
    import pandas as pd
    from ..results import Executions
    path, names = Path(observer['file']), columns_of(observer)
    if variables is not None:
        names = [c for c in names if c in {*KEYS, observer['id_column'], *variables}]
    contents, rows, chosen = Executions.read_contents(path, observer), 0, []
    for (name, run), found in contents['runs'].items():
        if (scenario is None or str(name) == scenario) and (runs is None or run in runs):
            share = 1
            if periods:
                steps = min(found['last'], periods[-1]) - max(found['first'], periods[0]) + 1
                share = max(steps, 0) / (found['last'] - found['first'] + 1)
            rows += found['rows'] * share
            chosen.append((name, run))
    size = rows * sum(8 if c in contents['numeric'] or c in ('run', 'step') else 24 for c in names)
    if size > READ_BYTES:
        raise ProjectError('TOO_LARGE', f'The results of {observer["entity"]} need about {size / 1e9:.0f} GB '
                           'of memory. Ask for fewer variables, runs or periods')
    filters = [(key, 'in', sorted({c[i] for c in chosen})) for i, key in enumerate(('scenario', 'run'))]
    if periods:
        filters += [('step', '>=', periods[0]), ('step', '<=', periods[-1])]
    frame = pd.read_parquet(path, columns=names, filters=filters if chosen else None)
    if not chosen:
        frame = frame.head(0)
    frame['scenario'] = frame['scenario'].astype(str)
    for column in ('run', 'step'):
        frame[column] = pd.to_numeric(frame[column]).astype(int)
    return frame.sort_values([*KEYS, observer['id_column']], kind='stable').reset_index(drop=True)


def frames(exec_dir, wanted=None, scenario=None):
    """{(kind, entity): table} of an execution, sorted, without technical columns.

    ``wanted``: {(kind, entity): variables} to read no more than these.
    """
    return {key: read_table(observer, None if wanted is None else wanted[key], scenario)
            for key, observer in observers(exec_dir).items() if wanted is None or key in wanted}


def first_difference(a, b, scenario, runs=None):
    """None, or (entity, variable, run, period) of the first different value."""
    for key, left in a.items():
        right = b.get(key)
        if right is None:
            return key[1], 'all variables', 0, 0
        pair = []
        for frame in (left, right):
            frame = frame[frame['scenario'] == scenario]
            if runs is not None:
                frame = frame[frame['run'].isin(runs)]
            pair.append(frame.reset_index(drop=True))
        left, right = pair
        if len(left) != len(right):
            return key[1], 'the number of values', 0, 0
        for column in left.columns:
            same = (left[column] == right[column]) | (left[column].isna() & right[column].isna())
            if not same.all():
                row = left[~same].iloc[0]
                return key[1], column, int(row['run']), int(row['step'])
    return None


def values_possible(exec_dir, spec):
    """EC-01: every observed value is a number inside the limits of its variable."""
    findings = []
    data = frames(exec_dir)
    for owner, frame in _owners(spec, data):
        for variable in spec.variables_of(owner):
            name = variable['code_name']
            if name not in frame.columns:
                continue
            values = frame[name].astype(float)
            bounds = {'min': -math.inf, 'max': math.inf, **variable.get('bounds', {})}
            room = 1e-9 * max(1.0, float(values.abs().max() or 0))  # last digits
            bad = ~values.map(math.isfinite)
            bad |= (values < bounds['min'] - room) | (values > bounds['max'] + room)
            if 'exclusive_min' in bounds:
                bad |= values <= bounds['exclusive_min']
            if 'exclusive_max' in bounds:
                bad |= values >= bounds['exclusive_max']
            if not bad.any():
                continue
            rows = frame[bad]
            first = rows.iloc[0]
            same = rows[(rows['step'] == first['step']) & (rows['run'] == first['run'])
                        & (rows['scenario'] == first['scenario'])]
            equation = [e['id'] for e in spec.data['equations']
                        if e['output']['variable'] == variable['id']]
            findings.append(finding(
                'EC-01', 'blocking', f'Period {int(first["step"]) + 1}: {len(same)} of '
                f'{_size(spec, owner)} {owner.replace("_", " ")} have an impossible value of '
                f'{variable["description"].lower()}: {float(first[name]):g}',
                [variable['id'], *equation], period=int(first['step']),
                measured=float(first[name]) if math.isfinite(first[name]) else None))
    return findings


def _size(spec, owner):
    return spec.agents[owner]['population']['value'] if owner in spec.agents else 1


def _owners(spec, data):
    for a in spec.data['agents']:
        if ('agent', a['class_name']) in data:
            yield a['id'], data['agent', a['class_name']]
    for m in spec.data['markets']:
        if ('space', m['space_name']) in data:
            yield m['id'], data['space', m['space_name']]
    if ('space', ECONOMY) in data:
        yield 'model', data['space', ECONOMY]


def solvency(exec_dir, spec):
    """EC-04: payments not made and negative net worth, where the model has no rule for them."""
    findings, seen = [], set()
    agents = {a['class_name']: a for a in spec.data['agents']}
    for run, files in table_paths(exec_dir).items():
        file = next((f for f in files if f.stem == 'solvency'), None)
        if file is None:
            continue
        with open(file, encoding='utf-8', newline='') as text:
            rows = list(csv.DictReader(text))
        for row in rows:
            key, amount = (row['kind'], row['item']), abs(float(row['amount']))
            if key in seen:
                continue
            seen.add(key)
            when = f'Period {int(row["period"]) + 1}: '
            if row['kind'] == 'unpaid':
                item = spec.transactions[row['item']]
                if item.get('if_insufficient_funds', 'default') != 'default' or all(
                        'payment_missed' in spec.agents[p].get('bankruptcy', {}).get('when', [])
                        for p in item['payer']):
                    continue
                message = (f'{when}{row["number"]} payments "{item["label"]}" are not made in full; '
                           f'{amount:,.2f} is missing. The model has no rule for this')
            else:
                item = agents[row['item']]
                if item.get('if_net_worth_negative') or \
                        'negative_net_worth' in item.get('bankruptcy', {}).get('when', []):
                    continue
                message = (f'{when}{row["number"]} of {item["population"]["value"]} '
                           f'{item["id"].replace("_", " ")} have negative net worth, {row["example"]} '
                           f'{-amount:,.2f}. The model has no rule for this')
            findings.append(finding('EC-04', 'blocking', f'{message}. Please decide what should happen',
                                    [item['id']], period=int(row['period']), measured=-amount,
                                    technical=f'{run}, {row["example"]}'))
    return findings


def near_steady_state(exec_dir, spec, steady):
    """EC-02: is the first period close to the calibrated steady state?"""
    findings, data = [], frames(exec_dir)
    first = spec.data['scenarios'][0]['id']
    for owner, frame in _owners(spec, data):
        start = frame[(frame['step'] == 0) & (frame['scenario'] == first)]
        for variable in spec.variables_of(owner):
            target, name = steady.get(variable['id']), variable['code_name']
            if target is None or name not in start.columns or variable['nature'] == 'state' or \
                    variable['nature'] == 'flow' and 'money' in variable['unit'].split('/')[0]:
                continue  # profits and the like are small differences of large numbers
            mean = float(start[name].astype(float).mean())
            share = variable['nature'] in ('rate', 'ratio')
            if abs(mean - target) <= (0.02 if share else 0.1 * abs(target)) + 1e-9:
                continue
            numbers = f'{mean:.1%}, in the steady state {target:.1%}' if share else \
                f'{mean:,.4g}, in the steady state {target:,.4g}'
            findings.append(finding('EC-02', 'warning', f'{variable["description"]} is on average '
                                    f'{numbers}. The model does not start near its steady state',
                                    [variable['id']], period=0, measured=mean, threshold=float(target)))
    return findings


def unemployment(spec, data):
    """(id, table with the columns run, step and rate) or None if the model does not show it."""
    for owner, frame in _owners(spec, data):
        if 'unemployment_rate' in frame.columns:
            return owner, frame.assign(rate=frame['unemployment_rate'].astype(float))
    for m in spec.data['markets']:
        frame = data.get(('space', m['space_name']))
        workers = sum(spec.agents[a]['population']['value'] for a in m['supply_side'])
        if m['good'].lower() in ('labor', 'labour') and frame is not None:
            offered = frame['traded_quantity'] + frame['unsold_supply']
            if (offered == workers).all():  # everybody offers in every period
                return m['id'], frame.assign(rate=frame['unsold_supply'] / offered)
    return None


def stable(exec_dir, spec):
    """EC-03: no collapse and no explosion in the first 20 periods of the first scenario."""
    findings, data = [], frames(exec_dir)
    first = spec.data['scenarios'][0]['id']

    def early(frame):
        return frame[(frame['scenario'] == first) & (frame['step'] < 20)]
    for m in spec.data['markets']:
        frame = data.get(('space', m['space_name']))
        if frame is None or m['good'].lower() in ('labor', 'labour', 'credit', 'deposits', 'loans'):
            continue
        frame = early(frame)
        start = frame[frame['step'] == 0].set_index('run')['traded_quantity']
        share = frame['traded_quantity'] / frame['run'].map(start)
        bad = frame[(share < 0.5) | (share > 2)]
        if len(bad) and (start > 0).all():
            row, size = bad.iloc[0], float(share[bad.index[0]])
            findings.append(finding(
                'EC-03', 'warning', f'Period {int(row["step"]) + 1}: the quantity traded in '
                f'{m["space_name"].replace("_", " ").lower()} is {size:.2f} times that of the first '
                f'period. The economy {"collapses" if size < 1 else "explodes"}', [m['id']],
                period=int(row['step']), measured=size, threshold=0.5 if size < 1 else 2.0))
    found = unemployment(spec, data)
    if found:
        frame = early(found[1])
        bad = frame[frame['rate'] > 0.5]
        if len(bad):
            row = bad.iloc[0]
            findings.append(finding('EC-03', 'warning', f'Period {int(row["step"]) + 1}: unemployment is '
                                    f'{row["rate"]:.0%}. The economy collapses', [found[0]],
                                    period=int(row['step']), measured=float(row['rate']), threshold=0.5))
    return findings


def activity(exec_dir, spec):
    """EC-05: markets without trade, and determined variables that never change."""
    findings = []
    data = frames(exec_dir)
    for m in spec.data['markets']:
        frame = data.get(('space', m['space_name']))
        if frame is not None and not (frame['traded_quantity'] > 0).any():
            findings.append(finding('EC-05', 'warning', f'Nothing is ever traded in '
                                    f'{m["space_name"].replace("_", " ").lower()}', [m['id']]))
    for owner, frame in _owners(spec, data):
        for v in spec.variables_of(owner):
            if v['determination'] == 'endogenous' and v['code_name'] in frame.columns and \
                    frame[v['code_name']].nunique() == 1:
                findings.append(finding('EC-05', 'warning', f'{v["description"]} never changes, '
                                        'although the model determines it', [v['id']]))
    return findings

