"""Calibration: a request in, a scenarios file and a report out.

Each routine is a class with two operations. ``given`` holds the numbers that
earlier routines of the same request have set.

* ``check(part, specification, given)`` returns findings before any calculation;
* ``solve(part, specification, given)`` returns (values, findings, residuals).

Routines are registered in ``ROUTINES``: direct assignment, the steady state and the
parameter sweep, which sets no values but runs the model (sweep.py).
"""
import copy
import datetime as dt
from pathlib import Path

from .. import generate
from ..project import (ProjectError, approved, backup, blocking, digest, finding, read_json,
                       record_approval, schema_findings, write_json)
from ..spec import (content_hash, in_bounds, initial_value, load, require_approved,
                    save_approved)
from .steady_state import SteadyState, implausible
from . import sweep
from .sweep import ParameterSweep, is_sweep

REQUESTS, REPORTS = 'calibration/requests', 'calibration/reports'


def _text(value):
    return str(value['value']) if value['type'] == 'constant' else value['dist']['distribution']


def limits(variable, value):
    """CA-03: a number outside its limits, or negative where that makes no sense."""
    name = variable['description']
    if not in_bounds(value, variable.get('bounds', {})):
        return [finding('CA-03', 'blocking', f'{name} would be {value:g}, outside its limits',
                        [variable['id']], measured=float(value))]
    if implausible(variable, value):
        return [finding('CA-03', 'warning', f'{name} would be negative: {value:g}. Is this intended? If '
                        'not, look at the values it follows from', [variable['id']],
                        measured=float(value))]
    return []


class DirectAssignment:
    """The user gives each value, with its source."""

    @staticmethod
    def check(part, spec, given):
        findings = []
        names = [a['variable'] for a in part['assignments']]
        for name in sorted({n for n in names if names.count(n) > 1}):
            findings.append(finding('ST-01', 'blocking', f'{name} gets two values', [name]))
        for a in part['assignments']:
            variable = spec.variables.get(a['variable'])
            if variable is None:
                findings.append(finding('ST-01', 'blocking', f'The model has no variable '
                                        f'{a["variable"]}', [a['variable']]))
                continue
            if not a['source'].strip():
                findings.append(finding('CA-06', 'blocking', f'{variable["description"]} has no '
                                        'source', [a['variable']]))
            if variable['initial']['type'] != 'calibrated':
                findings.append(finding('CA-08', 'blocking', f'{variable["description"]} has a value '
                                        'in the specification. Change it there, or mark it as '
                                        'calibrated', [a['variable']]))
            override = variable['initial'].get('override')
            if override and override['value'] != a['value']:
                findings.append(finding('CA-10', 'warning', f'{variable["description"]}: you have set '
                                        f'this value yourself ({_text(override["value"])}). This request '
                                        f'replaces it by {_text(a["value"])}', [a['variable']]))
            value = a['value'].get('value')
            if a['value']['type'] not in ('constant', 'distribution'):
                findings.append(finding('CA-06', 'blocking', f'{variable["description"]} needs a '
                                        'number or a distribution', [a['variable']]))
            elif isinstance(value, (int, float)):
                findings += limits(variable, value)
        return findings

    @staticmethod
    def solve(part, spec, given):
        return [{'variable': a['variable'], 'value': a['value'], 'source': a['source'],
                 'routine': 'direct_assignment', 'class': value_class(spec.variables[a['variable']])}
                for a in part['assignments']], [], {}


ROUTINES = {'direct_assignment': DirectAssignment, 'steady_state': SteadyState,
            'parameter_sweep': ParameterSweep}


def value_class(variable):
    if variable['kind'] == 'parameter':
        return variable.get('calibration_class') or 'pre_steady_state'
    return 'initial_stock' if variable['nature'] == 'stock' else 'initial_flow'


def missing_values(root, spec):
    """Calibrated variables without a value in scenarios.json."""
    return generate.scenarios_json(spec, read_json(Path(root) / generate.CONFIG_FILES[1]))[1]


def initial_balance(spec, values=None):
    """CA-02: do the initial financial stocks of all sectors add up?

    Stocks drawn at random are left out: their sum is known only in a run, where
    the same check is made on the first balance sheet.
    """
    values = values or {}
    sums, drawn = {}, set()
    for a in spec.data['agents']:
        for v in spec.variables_of(a['id']):
            account = spec.account(v)
            if not account or spec.instruments[account['instrument']]['kind'] != 'financial':
                continue
            value = values.get(v['id'], initial_value(spec, v['id']))
            if v['initial']['type'] == 'computed' and not v['initial'].get('placeholder'):
                value = 0
            if value is None:
                drawn.add(account['instrument'])
                continue
            total = value * a['population']['value'] * (1 if account['side'] == 'asset' else -1)
            assets, liabilities = sums.get(account['instrument'], (0, 0))
            sums[account['instrument']] = (assets + max(total, 0), liabilities - min(total, 0))
    findings = []
    for instrument, (assets, liabilities) in sums.items():
        if instrument not in drawn and abs(assets - liabilities) > 1e-9 * max(assets, liabilities, 1):
            label = spec.instruments[instrument]['label']
            findings.append(finding(
                'CA-02', 'blocking', f'{label}: all owners together start with {assets:,.2f}, but the '
                f'issuers owe {liabilities:,.2f}. {abs(assets - liabilities):,.2f} is missing. Which '
                'stock should adjust?', [instrument], measured=assets - liabilities, threshold=0.0))
    return findings


def request_path(root, request):
    """The file of a request, which must be in calibration/requests/."""
    folder = (Path(root) / REQUESTS).resolve()
    path = (Path(root) / request).resolve()
    if folder not in path.parents or path.suffix != '.json':
        raise ProjectError('BAD_INPUT', f'A request is a .json file in {REQUESTS}/')
    data = read_json(path)
    if data is None:
        raise ProjectError('BAD_INPUT', f'{request} does not exist')
    return path, data


def check_request(root, data, spec=None):
    findings = schema_findings('calibration', data, 'CA-06', 'request')
    if findings:
        return findings
    spec = spec or require_approved(root)
    if data['spec_hash'] != content_hash(spec.data):
        findings.append(finding('CA-09', 'blocking', 'The request was written for another version of '
                                'the specification'))
    if data['scenario'] not in [s['id'] for s in spec.data['scenarios']]:
        findings.append(finding('ST-01', 'blocking', f'There is no scenario {data["scenario"]}'))
    if data['output'] != generate.CONFIG_FILES[1]:
        findings.append(finding('ST-01', 'blocking', f'The output must be {generate.CONFIG_FILES[1]}'))
    if is_sweep(data) and len(data['routines']) > 1:
        findings.append(finding('ST-01', 'blocking', 'A sweep needs a request of its own, without other '
                                'routines'))
    known, given = set(), {}
    for part in data['routines']:
        routine = ROUTINES.get(part['routine'])
        if routine is None:
            findings.append(finding('CA-07', 'blocking', f'The routine "{part["routine"]}" is not '
                                    'available in this version'))
            continue
        findings += routine.check(part, spec, given)
        names = {a['variable'] for a in part.get('assignments', [])}
        given.update({a['variable']: a['value']['value'] for a in part.get('assignments', [])
                      if isinstance(a['value'].get('value'), (int, float))})
        findings += [finding('ST-01', 'blocking', f'{n} gets two values', [n])
                     for n in sorted(names & known)]
        known |= names
    return findings


def approve(root, request, person):
    """The user approves the content of a request."""
    _, data = request_path(root, request)
    problems = blocking(check_request(root, data))
    if problems:
        raise ProjectError('BAD_INPUT', 'The request has errors', problems)
    record_approval(root, 'calibration', data, person)


def ready(root, request):
    """(path, request, specification, findings) of a request that is correct and approved."""
    root = Path(root)
    path, data = request_path(root, request)
    spec = require_approved(root)
    findings = check_request(root, data, spec)
    if blocking(findings):
        raise ProjectError('BAD_INPUT', 'The request has errors', findings)
    if not approved(root, 'calibration', data):
        raise ProjectError('APPROVAL_REQUIRED', f'The user has not approved {request}')
    return path, data, spec, findings


def solve_routines(spec, request):
    """({variable: value}, findings, residuals) of the routines of a request, in their order."""
    findings, values, residuals = [], {}, {}  # a later routine may replace a value that it lists as unknown
    for part in request['routines']:
        given = {k: v['value']['value'] for k, v in values.items()
                 if isinstance(v['value'].get('value'), (int, float))}
        found, more, gaps = ROUTINES[part['routine']].solve(part, spec, given)
        findings += [f for f in more if f not in findings]
        values.update({v['variable']: v for v in found})
        residuals.update(gaps)
    return values, findings, residuals


def run(root, request):
    """Run an approved request. Returns (path of the report, report)."""
    root = Path(root)
    path, data, spec, findings = ready(root, request)
    if is_sweep(data):
        raise ProjectError('BAD_INPUT', 'A sweep runs the model and is started by the application, or with '
                           f'"ecosimstudio calibrate PROJECT {request}"')
    values, more, residuals = solve_routines(spec, data)
    findings += [f for f in more if f not in findings]
    values = list(values.values())
    numbers = {v['variable']: v['value'].get('value') for v in values}
    findings += initial_balance(spec, numbers)
    report = {'schema_version': '1.0', 'document': 'report', 'request_hash': digest(data),
              'result': 'not_solved' if blocking(findings) else
              'solved_with_warnings' if findings else 'solved',
              'output': data['output'], 'values': values, 'checks': findings,
              **({'residuals': residuals} if residuals else {})}
    stamp = dt.datetime.now().strftime('%Y%m%d_%H%M%S')
    relative = f'{REPORTS}/{path.stem}_{stamp}.json'
    if not blocking(findings):  # otherwise the previous scenarios file stays
        _write(root, spec, data, [v for v in values if spec.variables[v['variable']]['initial'][
            'type'] == 'calibrated'])  # values of the specification stay in force
    write_json(root / relative, report)
    return relative, report


def solved_reports(root):
    """[(path, report)] of all finished calibrations, the oldest first."""
    root, found = Path(root), []
    for path in (root / REPORTS).glob('*.json'):
        report = read_json(path)
        if report['result'] != 'not_solved' and 'sweep_results' not in report:
            found.append((path.relative_to(root).as_posix(), report))
    return sorted(found, key=lambda f: f[0].rsplit('_', 2)[-2:])


def results_to_accept(root):
    """Calculated results that the user has not accepted. Assigned values were approved before."""
    requests = {digest(read_json(p)) for p in (Path(root) / REQUESTS).glob('*.json')}
    latest = {r['request_hash']: (p, r) for p, r in solved_reports(root)}
    return [{'report': path, 'values': report['values'], 'checks': report['checks'],
             'content': {'report': path, 'hash': digest(report)}}
            for key, (path, report) in latest.items()
            if key in requests and any(v['routine'] != 'direct_assignment' for v in report['values'])
            and not approved(root, 'calibration_result', {'report': path, 'hash': digest(report)})]


def steady_values(root, spec):
    """{variable: steady value} of the newest steady state, for the check EC-02."""
    for _, report in reversed(solved_reports(root)):
        found = {v['variable']: v['value'] for v in report['values']}
        if any(v['routine'] == 'steady_state' for v in report['values']):
            return {k: v['value'] for k, v in found.items() if k in spec.variables
                    and isinstance(v.get('value'), (int, float))}
    return {}


def blocks_of(spec, scenario, variable):
    """The parts of a scenario of scenarios.json that hold the value of a variable."""
    owner = variable['owner']
    if owner == 'model':
        return [scenario['scenario_variables'].setdefault('Scenario', {})]
    if owner in spec.markets:
        return [scenario['spaces_init'][spec.markets[owner]['space_name']]]
    return [scenario['agents_init'][spec.agents[a]['class_name']] for a in spec.members(owner)]


def _write(root, spec, request, values):
    """Put the values into the scenario; into every scenario where they are missing."""
    target = root / generate.CONFIG_FILES[1]
    old = read_json(target)
    if old is None:
        raise ProjectError('FILE_MISSING', 'Generate the configuration first')
    for name, scenario in old['scenarios'].items():
        for v in values:
            variable = spec.variables[v['variable']]
            entry = generate.variable_json(variable, v['value'])
            for block in blocks_of(spec, scenario, variable):
                if name == request['scenario'] or variable['code_name'] not in block:
                    block[variable['code_name']] = entry
    data, _ = generate.scenarios_json(spec, old)  # same order as a new file
    backup(root, generate.CONFIG_FILES[1], 'calibration')
    write_json(target, data)
    generate.keep_base(root)
    names = {v['variable'] for v in values}
    if any('override' in spec.variables[n]['initial'] for n in names):  # replaced, as approved
        present = load(root)
        updated = copy.deepcopy(present)
        for v in updated['variables']:
            if v['id'] in names:
                v['initial'].pop('override', None)
        save_approved(root, present, updated)
