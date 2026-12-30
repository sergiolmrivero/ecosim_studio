"""Checks of finished runs: accounts (AC), reproducibility (RP), economics (EC).

They read the files of an execution folder; no model code is imported.
"""
import csv
import json
import math
from pathlib import Path

from ..project import ProjectError, finding

KEYS = ['scenario', 'run', 'step']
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

def frames(exec_dir):
    """{(kind, entity): table} of an execution, sorted, without technical columns."""
    import pandas as pd
    path = Path(exec_dir) / 'metadata.json'
    if not path.is_file():
        raise ProjectError('NOT_FINISHED', 'This run has no results yet')
    found = {}
    for observer in json.loads(path.read_text(encoding='utf-8'))['observers']:
        frame = pd.read_parquet(observer['file'])
        frame['scenario'] = frame['scenario'].astype(str)
        for column in ('run', 'step'):
            frame[column] = pd.to_numeric(frame[column]).astype(int)
        keys = [*KEYS, observer['id_column']]
        frame = frame.sort_values(keys, kind='stable').reset_index(drop=True)
        found[observer['kind'], observer['entity']] = frame[
            [c for c in frame.columns if c not in NOT_COMPARED]]
    return found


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

