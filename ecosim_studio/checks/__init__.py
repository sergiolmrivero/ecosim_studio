"""The verification stage: all groups of checks and one report."""
import os
from pathlib import Path

from ..project import ProjectError, blocking, finding, read_json, write_json
from ..spec import content_hash
from .. import calibration
from . import runs

REPORTS = 'results/verification'
LATEST = f'{REPORTS}/latest.json'
MEANING = {'static': 'Files and code', 'unit': 'Equations, matching and payments',
           'accounting': 'Accounts', 'reproducibility': 'Same seed, same result',
           'economic': 'Economic plausibility'}


def _group(name, findings, checks_run):
    return {'group': name, 'checks_run': checks_run,
            'result': 'failed' if blocking(findings) else 'warning' if findings else 'passed',
            **({'findings': findings} if findings else {})}


def _not_run(name, reason):
    return {'group': name, 'result': 'not_run', 'checks_run': 0, 'reason_not_run': reason}


def verify(box, tell=lambda text: None):
    """Run all checks of a Toolbox's project; returns (path, report)."""
    tell('Checking files and code')
    spec = box.spec()
    findings = [f for f in box.validate_spec()['findings']]
    parts = 1
    for check in (box.validate_config, box.validate_code):
        parts += 1
        try:
            findings += check()['findings']
        except ProjectError as error:
            findings += error.findings or [finding('ST-01', 'blocking', str(error))]
    groups = [_group('static', findings, parts + 8)]
    tell('Checking equations, matching and payments')
    try:
        result = box.run_tests()
        groups.append(_group('unit', result['findings'], result['passed'] + result['failed']))
    except ProjectError as error:
        groups.append(_not_run('unit', str(error)) if error.code == 'STATIC_CHECK_FAILED' else
                      _group('unit', error.findings or [finding('UN-07', 'blocking', str(error))], 0))
    execution = None
    if any(g['result'] in ('failed', 'not_run') for g in groups):
        first = next(g for g in groups if g['result'] in ('failed', 'not_run'))
        reason = f'{MEANING[first["group"]]}: errors must be corrected first'
        groups += [_not_run(n, reason) for n in ('accounting', 'reproducibility', 'economic')]
    else:
        more, execution = _run_groups(box, spec, tell)
        groups += more
    results = {g['result'] for g in groups}
    report = {'schema_version': '1.0', 'spec_hash': content_hash(spec.data), 'execution': execution,
              'result': 'failed' if results & {'failed', 'not_run'} else
              'passed_with_warnings' if 'warning' in results else 'passed', 'groups': groups}
    relative = f'{REPORTS}/{execution or _stamp()}.json'
    write_json(box.root / relative, report)
    write_json(box.root / LATEST, report)
    return relative, report


def _stamp():
    import datetime as dt
    return dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')


def _run_groups(box, spec, tell):
    """Accounts, reproducibility and economics of a few short runs."""
    first = spec.data['scenarios'][0]
    scenario, seed = first['id'], first['seed']
    plans = {
        'all': dict(scenario=None, seed=seed),
        'again': dict(scenario=scenario, seed=seed),
        'other': dict(scenario=scenario, seed=seed + 1),
        'alone': dict(scenario=scenario, seed=seed, options={'only_run': 1}),
        'parallel': dict(scenario=scenario, seed=seed, options={'parallel': 2}),
    }
    box.run_obstacles()
    at_once = max(1, (os.cpu_count() or 2) // 2)
    done, waiting, states = {}, list(plans), {}
    while waiting:
        batch, waiting = waiting[:at_once], waiting[at_once:]
        tell(f'Short runs: {len(done)} of {len(plans)} finished')
        for name in batch:
            done[name] = box.start_run(**plans[name])['execution']
        for name in batch:
            states[name] = box.wait(done[name])
    execution = done['all']
    if states['all'] != 'done':
        problem = box.get_run_status(execution)
        return ([_group('accounting', [finding(
            'RUN-01', 'blocking', f'The short run did not finish: '
            f'{problem["findings"][0]["message"] if problem["findings"] else problem["state"]}',
            technical=(problem['findings'] or [{}])[0].get('technical'))], 0),
            *(_not_run(n, 'The short run did not finish') for n in ('reproducibility', 'economic'))],
            execution)
    tell('Checking accounts, reproducibility and values')
    folder = box.execution_dir(execution)
    findings, _, tables = runs.accounting(folder, spec)
    wrong_runs = len(spec.data['scenarios']) * 2 - len(tables)
    if wrong_runs:
        findings.append(finding('AC-01', 'blocking', f'{wrong_runs} runs have no accounts'))
    findings += runs.phase_order(folder, spec)
    groups = [_group('accounting', findings, 6 * len(tables))]
    groups.append(_group('reproducibility', _reproducible(box, spec, done, states, scenario), 4))
    economic = [runs.values_possible(folder, spec), runs.solvency(folder, spec),
                runs.stable(folder, spec), runs.activity(folder, spec)]
    steady = calibration.steady_values(box.root, spec)
    if steady:
        economic.append(runs.near_steady_state(folder, spec, steady))
    groups.append(_group('economic', [f for part in economic for f in part], len(economic)))
    return groups, execution


def _reproducible(box, spec, done, states, scenario):
    findings = []
    base = runs.frames(box.execution_dir(done['all']))
    texts = {
        'again': ('RP-01', None, 'Two runs with the same seed differ'),
        'alone': ('RP-03', [1], 'The second run of a series differs from the same run started alone: '
                                'something is left over from the first run'),
        'parallel': ('RP-04', None, 'Runs at the same time and runs one after the other differ'),
    }
    for name, (code, only, text) in texts.items():
        if states[name] != 'done':
            findings.append(finding(code, 'blocking', f'The run for this check failed ({states[name]})'))
            continue
        other = runs.frames(box.execution_dir(done[name]))
        difference = runs.first_difference(base, other, scenario, only)
        if difference:
            entity, variable, run, period = difference
            findings.append(finding(code, 'blocking', f'{text}. First difference: {variable} of '
                                    f'{entity}, period {period + 1}', period=period))
    random_model = any(v['initial']['type'] == 'distribution' for v in spec.data['variables']) or \
        bool(spec.data['markets'])  # every matching rule draws at random
    if states['other'] != 'done':
        findings.append(finding('RP-02', 'blocking', 'The run with another seed failed'))
    elif random_model and runs.first_difference(
            base, runs.frames(box.execution_dir(done['other'])), scenario) is None:
        findings.append(finding('RP-02', 'blocking', 'Another seed gives exactly the same results, so '
                                'the seed has no effect'))
    return findings


def latest(root):
    return read_json(Path(root) / LATEST)
