"""Parameter sweeps: how results depend on the value of a parameter.

A sweep is a request like the other routines, but it does not set values for
the model: it makes one scenario for each point in a file of its own, runs
all of them as one execution, and writes a table with one row per point and
run. Run n of every point draws the same random numbers.
"""
import copy
import csv
import datetime as dt
import itertools
import json
import math
from pathlib import Path

from .. import generate
from ..project import (ProjectError, approved, blocking, digest, finding, read_json, set_length, write_json)
from ..spec import Spec

SWEEPS = 'calibration/sweeps'
MAX_RUNS = 10000
STATISTICS = ('mean', 'sum', 'median', 'std', 'min', 'max')


def is_sweep(request):
    return any(r.get('routine') == 'parameter_sweep' for r in request.get('routines', []))


def values_of(entry):
    """The values of one parameter: a list, or from, to and step."""
    if entry.get('values'):
        return list(entry['values'])
    start, end, step = entry['from'], entry['to'], entry['step']
    count = math.floor((end - start) / step + 1e-9) + 1
    return [float(f'{start + n * step:.12g}') for n in range(count)]


def points_of(part, base):
    """[{variable: value}] of the design; ``base`` holds the present values."""
    names = [p['variable'] for p in part['parameters']]
    design = part.get('design', 'one_at_a_time')
    if design == 'latin_hypercube':
        import numpy as np
        rng, count = np.random.default_rng(part.get('seed', 0)), part['points']
        columns = [p['from'] + (rng.permutation(count) + rng.random(count)) / count * (p['to'] - p['from'])
                   for p in part['parameters']]
        return [{n: float(f'{c[i]:.10g}') for n, c in zip(names, columns)} for i in range(count)]
    lists = [values_of(p) for p in part['parameters']]
    if design == 'grid':
        found = [dict(zip(names, chosen)) for chosen in itertools.product(*lists)]
    else:  # the other parameters keep their present value
        found = [{**{n: base[n] for n in names}, name: value} for name, values in zip(names, lists)
                 for value in values]
    return [p for n, p in enumerate(found) if p not in found[:n]]


def _present(spec, scenario, variable):
    """Value of a variable in a scenario of scenarios.json, or None if it is drawn or missing."""
    entry = _blocks(spec, scenario, variable)[0].get(variable['code_name'], {})
    value = entry.get('var_value') if entry.get('var_type') == 'deterministic' else None
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _blocks(spec, scenario, variable):
    from . import blocks_of
    return blocks_of(spec, scenario, variable)


def observable(spec, owner):
    """{variable: description} that the runs record for an owner."""
    found = {v['code_name']: v['description'] for v in spec.variables_of(owner) if v['observed']}
    if owner in spec.markets:
        found.update(generate.MARKET_VARIABLES)
    return found if owner in ('model', *spec.agents, *spec.markets) else {}


class ParameterSweep:
    """The checks of a request; the runs are started by the toolbox."""

    @staticmethod
    def check(part, spec, given):
        found = []

        def wrong(text, *items):
            found.append(finding('ST-01', 'blocking', text, items))
        names = [p['variable'] for p in part['parameters']]
        for name in sorted({n for n in names if names.count(n) > 1}):
            wrong(f'{name} is listed twice in the sweep', name)
        sizes = {a['population'].get('symbol') for a in spec.data['agents']} - {None}
        populations = {v['id'] for v in spec.data['variables']
                       if v['kind'] == 'parameter' and v['symbol'] in sizes}
        hypercube = part.get('design') == 'latin_hypercube'
        if hypercube and 'points' not in part:
            wrong('A Latin hypercube needs the number of points')
        for p in part['parameters']:
            name, variable = p['variable'], spec.variables.get(p['variable'])
            if variable is None:
                wrong(f'The model has no variable {name}', name)
                continue
            if variable['initial']['type'] == 'computed':
                wrong(f'{variable["description"]} is calculated by the model and cannot be varied', name)
            if name in populations:
                wrong(f'{variable["description"]} is a number of economic agents, which cannot be varied in a '
                      'sweep', name)
            limits_known = 'from' in p and 'to' in p
            if limits_known and p['from'] >= p['to']:
                wrong(f'{variable["description"]}: the first value must be smaller than the last', name)
            elif hypercube and not limits_known:
                wrong(f'{variable["description"]}: a Latin hypercube needs a lowest and a highest value', name)
            elif not hypercube and not p.get('values') and not (limits_known and 'step' in p):
                wrong(f'{variable["description"]}: give a list of values, or the first value, the last value '
                      'and the step', name)
            elif not hypercube and not p.get('values') and (p['to'] - p['from']) / p['step'] > MAX_RUNS:
                wrong(f'{variable["description"]}: the step is too small', name)
        for outcome in part['outcomes']:
            owner, _, rest = outcome.partition('.')
            choices = observable(spec, owner)
            if rest.split(':')[0] not in choices:
                wrong(f'{outcome.split(":")[0]} is not recorded in the runs. Recorded for {owner}: '
                      f'{", ".join(choices) or "nothing"}', outcome.split(':')[0])
        return found

    @staticmethod
    def solve(part, spec, given):  # never reached: calibration.run refuses a sweep
        raise ProjectError('BAD_INPUT', 'A sweep is started, not solved')


# ----------------------------------------------------------------------
# from the request to the scenarios
# ----------------------------------------------------------------------

def _steady_request(root, spec):
    """The newest calibration with a steady state that the user has accepted, or None."""
    from . import REQUESTS, solved_reports
    requests = {digest(r): r for r in map(read_json, (Path(root) / REQUESTS).glob('*.json'))}
    for path, report in reversed(solved_reports(root)):
        request = requests.get(report['request_hash'])
        if request and any(r['routine'] == 'steady_state' for r in request['routines']) and \
                approved(root, 'calibration_result', {'report': path, 'hash': digest(report)}):
            return request
    return None


def _solve_again(spec, request, point):
    """({variable: value source}, findings) of the steady state with the values of a point."""
    from . import solve_routines
    from .steady_state import find_variable
    data, request = copy.deepcopy(spec.data), copy.deepcopy(request)
    left = dict(point)
    for v in data['variables']:
        if v['id'] in point and v['initial']['type'] != 'calibrated':
            v['initial'] = {'type': 'constant', 'value': left.pop(v['id'])}
    for part in request['routines']:
        for a in part.get('assignments', []):
            if a['variable'] in point:
                a['value'] = {'type': 'constant', 'value': point[a['variable']]}
                left.pop(a['variable'], None)
        for name in part.get('targets', {}):
            variable = find_variable(spec, name)
            if variable in point:
                part['targets'][name] = point[variable]
                left.pop(variable, None)
    left = [n for n in left if spec.variables[n].get('calibration_class') != 'free']
    if left:
        return {}, [finding('CA-01', 'blocking', f'{spec.variables[n]["description"]} follows from the steady '
                            'state. It cannot be varied together with values that the steady state depends on', [n]) for n in left]
    values, findings, _ = solve_routines(Spec(data), request)
    return {v['variable']: v['value'] for v in values.values()
            if spec.variables[v['variable']]['initial']['type'] == 'calibrated'}, findings


def plan(root, request, spec):
    """(points, scenarios file, findings) of a sweep. Writes nothing."""
    from . import initial_balance, limits
    root, part = Path(root), request['routines'][0]
    existing = read_json(root / generate.CONFIG_FILES[1])
    if existing is None:
        raise ProjectError('FILE_MISSING', 'Generate the configuration first')
    base = existing['scenarios'].get(request['scenario'])
    if base is None:
        return [], {}, [finding('ST-01', 'blocking', f'There is no scenario {request["scenario"]}')]
    itself = next((s for s in spec.data['scenarios'] if s['id'] == request['scenario']), {})
    names, findings = [p['variable'] for p in part['parameters']], []
    present = {n: _present(spec, base, spec.variables[n]) for n in names}
    for name in names:
        variable = spec.variables[name]
        if any(c['variable'] == name and generate.during_run(c) for c in itself.get('changes', [])):
            findings.append(finding('ST-01', 'blocking', f'The scenario {request["scenario"]} itself changes '
                                    f'"{variable["description"]}" during the run. Choose another scenario', [name]))
        if present[name] is None and len(names) > 1 and part.get('design', 'one_at_a_time') == 'one_at_a_time':
            findings.append(finding('ST-01', 'blocking', f'{variable["description"]} has no single present value. '
                                    'Vary it alone, or choose another design', [name]))
    if findings:
        return [], {}, findings
    points = points_of(part, present)
    if len(points) * part['runs_per_point'] > MAX_RUNS:
        return [], {}, [finding('ST-01', 'blocking', f'{len(points)} points with {part["runs_per_point"]} runs each '
                                f'are more than {MAX_RUNS} runs')]
    periods = part.get('periods') or base['scenario_parameters']['no_of_steps']
    if part.get('first_period', 0) >= periods:
        findings.append(finding('ST-01', 'blocking', f'The runs have {periods} periods. The first period used must '
                                'be earlier'))
    # only what is set before the steady state changes it (decision 026)
    moving = [n for n in names if spec.variables[n].get('calibration_class') == 'pre_steady_state']
    steady = _steady_request(root, spec) if moving else None
    if [n for n in names if spec.variables[n].get('calibration_class') != 'free'] and not steady:
        findings.append(finding('CA-11', 'warning', 'The runs of all points start from the same initial values, '
                                'because the program has not calculated the steady state of this model. The economy '
                                'first adjusts to the new value: leave out the first periods'))
    scenarios = {}
    for number, point in enumerate(points, 1):
        scenario, about = copy.deepcopy(base), []
        sources = {n: {'type': 'constant', 'value': v} for n, v in point.items()}
        if steady:
            solved, about = _solve_again(spec, steady, point)
            sources = {**solved, **sources}
        for name, value in sources.items():
            variable = spec.variables[name]
            if name in point:
                about += limits(variable, value['value'])
                if variable['nature'] == 'count' and value['value'] != int(value['value']):
                    about.append(finding('CA-03', 'blocking', f'{variable["description"]} must be a whole number',
                                         [name]))
            for block in _blocks(spec, scenario, variable):
                kept = {k: n for k, n in block[variable['code_name']].items() if k == 'history'}
                block[variable['code_name']] = {**generate.variable_json(variable, value), **kept}
        about += initial_balance(spec, {n: v.get('value') for n, v in sources.items()})
        text = ', '.join(f'{spec.variables[n]["symbol"]} = {v:g}' for n, v in point.items())
        for f in about:
            f = {**f, 'message': f'{text}: {f["message"]}'}
            if f not in findings:
                findings.append(f)
        set_length(scenario, part['runs_per_point'], periods)
        scenarios[f'point_{number}'] = scenario
    return points, {'scenarios': scenarios}, findings


def seed_of(spec, request):
    part = request['routines'][0]
    scenario = next(s for s in spec.data['scenarios'] if s['id'] == request['scenario'])
    return part.get('seed', scenario['seed'])


def write(root, name, request, points, scenarios):
    """Files of a new sweep; returns its folder, relative to the project."""
    folder = f'{SWEEPS}/{name}_{dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")}'
    write_json(Path(root) / folder / 'scenarios.json', scenarios)
    write_json(Path(root) / folder / 'sweep.json', {'request': request, 'points': points})
    return folder


def started(root, folder, execution, findings):
    path = Path(root) / folder / 'sweep.json'
    write_json(path, {**read_json(path), 'execution': execution, 'findings': findings})


# ----------------------------------------------------------------------
# results
# ----------------------------------------------------------------------

def sweeps(root):
    """[(folder, contents of sweep.json)], the newest first."""
    found = [(p.parent.relative_to(root).as_posix(), read_json(p))
             for p in (Path(root) / SWEEPS).glob('*/sweep.json')]
    return sorted(found, key=lambda f: f[0].rsplit('_', 3)[-3:], reverse=True)


def choices(spec):
    """What the user can vary and measure, for the form of the application."""
    sizes = {a['population'].get('symbol') for a in spec.data['agents']} - {None}
    return {
        'scenarios': [{'id': s['id'], 'periods': s['periods']} for s in spec.data['scenarios']],
        'parameters': [{'id': v['id'], 'description': v['description'], 'symbol': v['symbol'],
                        'value': v['initial'].get('value'), 'bounds': v.get('bounds', {})}
                       for v in spec.data['variables'] if v['kind'] == 'parameter'
                       and v['initial']['type'] != 'computed' and v['symbol'] not in sizes],
        'outcomes': [{'id': f'{owner}.{code}', 'owner': owner, 'description': text, 'agents': owner in spec.agents}
                     for owner in (*spec.agents, *spec.markets, 'model') for code, text in observable(spec, owner).items()]}


def of_execution(root, execution):
    found = next((s for s in sweeps(root) if s[1].get('execution') == execution), None)
    if found is None:
        raise ProjectError('UNKNOWN_EXECUTION', f'{execution} is not the execution of a sweep')
    return found


def collect(root, folder, exec_dir, spec, findings):
    """Write the table and the report of a finished sweep; ``findings`` are those of the accounts."""
    from . import REPORTS
    from ..checks import runs
    from ..results import Executions
    root, sweep = Path(root), read_json(Path(root) / folder / 'sweep.json')
    findings = sweep.get('findings', []) + findings
    part, tables = sweep['request']['routines'][0], dict(runs._owners(spec, runs.observers(exec_dir)))
    columns = {}
    for outcome in part['outcomes']:
        name, _, statistic = outcome.partition(':')
        owner, variable = name.split('.')
        file = tables[owner]['file']
        frame = Executions.read_aggregate(file, Executions.read_contents(file, tables[owner])['runs'],
                                          statistic or 'mean', [variable])
        frame = frame[frame['step'] - frame['step'].min() >= part.get('first_period', 0)]
        columns[outcome] = frame.groupby(['scenario', 'run'])[variable].mean()
    names, rows = [p['variable'] for p in part['parameters']], []
    for number, point in enumerate(sweep['points'], 1):
        keys = sorted(k for k in next(iter(columns.values())).index if k[0] == f'point_{number}')
        rows += [[number, run, *(point[n] for n in names), *(float(c[scenario, run]) for c in columns.values())]
                 for scenario, run in keys]
    path = root / folder / 'results.csv'
    with open(path, 'w', encoding='utf-8', newline='') as file:
        writer = csv.writer(file)
        writer.writerow(['point', 'run', *names, *columns])
        writer.writerows(rows)
    report = {'schema_version': '1.0', 'document': 'report', 'request_hash': digest(sweep['request']),
              'result': 'not_solved' if blocking(findings) else 'solved_with_warnings' if findings else 'solved',
              'values': [], 'checks': findings, 'sweep_results': f'{folder}/results.csv'}
    relative = f'{REPORTS}/{Path(folder).name}.json'
    write_json(root / relative, report)
    write_json(root / folder / 'sweep.json', {**sweep, 'report': relative})
    return relative


def results(root, folder):
    """{'columns', 'rows', 'summary', 'checks', ...} of a collected sweep."""
    root, sweep = Path(root), read_json(Path(root) / folder / 'sweep.json')
    part = sweep['request']['routines'][0]
    with open(root / folder / 'results.csv', encoding='utf-8', newline='') as file:
        columns, *lines = csv.reader(file)
    rows = [[int(x) for x in r[:2]] + [float(x) for x in r[2:]] for r in lines]
    return {'parameters': [p['variable'] for p in part['parameters']], 'outcomes': part['outcomes'],
            'design': part.get('design', 'one_at_a_time'), 'columns': columns, 'rows': json.loads(
                json.dumps([[None if isinstance(x, float) and not math.isfinite(x) else x for x in r] for r in rows])),
            'summary': _summary(part, columns, rows), 'path': f'{folder}/results.csv',
            'report': sweep['report'], 'checks': read_json(root / sweep['report'])['checks']}


def _summary(part, columns, rows):
    """Mean, deviation, smallest and largest result of the runs, for each value of each parameter."""
    names, found = [p['variable'] for p in part['parameters']], []
    single = part.get('design', 'one_at_a_time') == 'one_at_a_time' and len(names) > 1
    for name, entry in zip(names, part['parameters']):
        used = rows
        if single:  # the points that were made for this parameter: the others have their usual value
            usual = {n: _usual(rows, columns.index(n)) for n in names if n != name}
            used = [r for r in rows if all(r[columns.index(n)] == v for n, v in usual.items())]
        at = columns.index(name)
        for value in sorted({r[at] for r in used}):
            for outcome in part['outcomes']:
                numbers = [x for r in used if r[at] == value
                           if math.isfinite(x := r[columns.index(outcome)])]
                mean = sum(numbers) / len(numbers) if numbers else None
                found.append({
                    'parameter': name, 'value': value, 'outcome': outcome, 'runs': len(numbers), 'mean': mean,
                    'std': math.sqrt(sum((x - mean) ** 2 for x in numbers) / (len(numbers) - 1))
                    if len(numbers) > 1 else None,
                    'min': min(numbers, default=None), 'max': max(numbers, default=None)})
    return found


def _usual(rows, column):
    """The value that most points have."""
    values = [r[column] for r in rows]
    return max(dict.fromkeys(values), key=values.count)
