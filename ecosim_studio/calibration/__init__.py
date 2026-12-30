"""Calibration: a request in, a scenarios file and a report out.

Each routine is a class with ``check(request part, specification)``, which
returns findings before any calculation, and ``solve``, which returns the
values. This version has direct assignment; other routines are registered in
``ROUTINES``.
"""
import copy
import datetime as dt
from pathlib import Path

from .. import generate
from ..project import (ProjectError, approved, backup, blocking, digest, finding, read_json,
                       record_approval, schema_findings, write_json)
from ..spec import (content_hash, in_bounds, initial_value, load, require_approved,
                    save_approved)

REQUESTS, REPORTS = 'calibration/requests', 'calibration/reports'


def _text(value):
    return str(value['value']) if value['type'] == 'constant' else value['dist']['distribution']


class DirectAssignment:
    """The user gives each value, with its source."""

    @staticmethod
    def check(part, spec):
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
            elif isinstance(value, (int, float)) and not in_bounds(value, variable.get('bounds', {})):
                findings.append(finding('CA-03', 'blocking', f'{variable["description"]} would be '
                                        f'{value:g}, outside its limits', [a['variable']],
                                        measured=float(value)))
        return findings

    @staticmethod
    def solve(part, spec):
        return [{'variable': a['variable'], 'value': a['value'], 'source': a['source'],
                 'routine': 'direct_assignment', 'class': value_class(spec.variables[a['variable']])}
                for a in part['assignments']]


ROUTINES = {'direct_assignment': DirectAssignment}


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
    known = set()
    for part in data['routines']:
        routine = ROUTINES.get(part['routine'])
        if routine is None:
            findings.append(finding('CA-07', 'blocking', f'The routine "{part["routine"]}" is not '
                                    'available in this version'))
            continue
        findings += routine.check(part, spec)
        names = {a['variable'] for a in part.get('assignments', [])}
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


def run(root, request):
    """Run an approved request. Returns (path of the report, report)."""
    root = Path(root)
    path, data = request_path(root, request)
    spec = require_approved(root)
    findings = check_request(root, data, spec)
    if blocking(findings):
        raise ProjectError('BAD_INPUT', 'The request has errors', findings)
    if not approved(root, 'calibration', data):
        raise ProjectError('APPROVAL_REQUIRED', f'The user has not approved {request}')
    values = []
    for part in data['routines']:
        values += ROUTINES[part['routine']].solve(part, spec)
    numbers = {v['variable']: v['value'].get('value') for v in values}
    findings += initial_balance(spec, numbers)
    report = {'schema_version': '1.0', 'document': 'report', 'request_hash': digest(data),
              'result': 'not_solved' if blocking(findings) else
              'solved_with_warnings' if findings else 'solved',
              'output': data['output'], 'values': values, 'checks': findings}
    stamp = dt.datetime.now().strftime('%Y%m%d_%H%M%S')
    relative = f'{REPORTS}/{path.stem}_{stamp}.json'
    if not blocking(findings):  # otherwise the previous scenarios file stays
        _write(root, spec, data, values)
    write_json(root / relative, report)
    return relative, report


def _write(root, spec, request, values):
    """Put the values into the scenario; into every scenario where they are missing."""
    target = root / generate.CONFIG_FILES[1]
    old = read_json(target)
    if old is None:
        raise ProjectError('FILE_MISSING', 'Generate the configuration first')
    classes = {a['id']: a['class_name'] for a in spec.data['agents']}
    spaces = {m['id']: m['space_name'] for m in spec.data['markets']}
    for name, scenario in old['scenarios'].items():
        for v in values:
            variable = spec.variables[v['variable']]
            entry = generate.variable_json(variable, v['value'])
            owner = variable['owner']
            if owner == 'model':
                blocks = [scenario['scenario_variables'].setdefault('Scenario', {})]
            elif owner in spaces:
                blocks = [scenario['spaces_init'][spaces[owner]]]
            else:
                blocks = [scenario['agents_init'][classes[a]] for a in spec.members(owner)]
            for block in blocks:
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
