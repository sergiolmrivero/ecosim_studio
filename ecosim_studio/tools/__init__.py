"""The functions behind the MCP server and the command line.

Each answers {"ok": bool, "findings": [...], ...} or raises ProjectError with
one of the documented codes. None of them approves, decides or replaces
something that belongs to the user.
"""
import difflib
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ..calibration import sweep as sweeps
from .. import calibration, generate, spec as specification, validation
from ..checks import runs as run_checks
from ..project import (ProjectError, approved, blocking, digest, finding, is_spec_project,
                       read_json, write_json)
from ..projects import Project, StudioError
from ..results import APP_DIR, Executions, clean_environment
from ..spec import Spec

LIMIT = 200              # findings or rows in one answer
MEMORY_GB = 4
VERIFY = {'runs': 2, 'periods': 20}
VERIFY_SECONDS = 3600
LONG_SECONDS, MANY_RUNS = 600, 100   # above these the user must approve
STATES = {'starting': 'queued', 'error': 'failed'}


class _Single:
    """The part of a workspace that Executions needs, for one folder."""

    def __init__(self, root):
        self.root = Path(root)

    def executions_of(self, name):
        folder = self.root / 'runs' / 'executions'
        folder.mkdir(parents=True, exist_ok=True)
        return folder


def answer(findings, **more):
    result = {'ok': not blocking(findings), 'findings': findings[:LIMIT], **more}
    if len(findings) > LIMIT:
        result.update(truncated=True, total=len(findings))
    return result


class Toolbox:
    """All tools for one project folder."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise ProjectError('PROJECT_INVALID', f'There is no folder {root}')
        if not is_spec_project(self.root):
            raise ProjectError('PROJECT_INVALID', 'This project has no specification. Start with a '
                               'model document')
        self.executions = Executions(_Single(self.root))
        self.project = Project(self.root.name, self.root)

    def spec(self):
        data = specification.load(self.root)
        findings = specification.schema_findings('model-spec', data)
        if findings:
            raise ProjectError('BAD_INPUT', 'The specification does not match its format', findings)
        return Spec(data)

    def page_image(self, page, dpi=300, region=None):
        """An image of a PDF page, or of a part of it, at a higher resolution, to read small print."""
        from .. import documents, pdf
        known = read_json(self.root / documents.SCAN) or {}
        if 'pdf' not in known:
            raise ProjectError('BAD_INPUT', 'This project has no PDF document')
        path, width, height = pdf.image(self.root, self.root / known['pdf']['path'], page, dpi, region)
        return answer([], path=path, width=width, height=height)

    # checks ---------------------------------------------------------------

    def validate_spec(self, items=None):
        """Schema, references and automatic consistency checks of docs/model_spec.json."""
        data = specification.load(self.root)
        findings = specification.check(data, items)
        issues = data.get('issues') if isinstance(data, dict) else None
        return answer(findings, hash=specification.content_hash(data),
                      open_issues=[i.get('id') for i in issues or []
                                   if isinstance(i, dict) and i.get('status') == 'open'])

    def validate_config(self):
        """Do model.json and scenarios.json agree with the specification?"""
        if not (self.root / 'config.json').is_file():
            raise ProjectError('FILE_MISSING', 'config.json does not exist yet')
        return answer(validation.check_configuration(self.root, self.spec()),
                      files=['config.json', *generate.CONFIG_FILES])

    def validate_code(self, paths=None):
        """Static checks of the code; nothing is run."""
        findings = validation.check_code(self.root, self.spec(), paths)
        writing = [f for f in findings if 'writing error' in f['message']]
        if writing:
            raise ProjectError('SYNTAX_ERROR', writing[0]['message'], writing)
        files = [p for p in generate.code_files(self.root) if not paths or p in paths]
        return answer(findings, units_checked=sum(
            len(generate.units((self.root / p).read_text(encoding='utf-8'))) for p in files))

    def run_tests(self, items=None, timeout_s=300):
        """Unit checks of equations, matching and payments, and the tests of the project."""
        if not 1 <= timeout_s <= 600:
            raise ProjectError('BAD_INPUT', 'timeout_s must be between 1 and 600')
        spec = self.spec()
        # code is imported from here on, so it must be harmless even if unfinished
        static = [f for f in validation.check_code(self.root, spec)
                  if f['code'] in ('ST-07', 'ST-06', 'ST-09', 'ST-10')]
        if blocking(static):
            raise ProjectError('STATIC_CHECK_FAILED', 'The code must first pass the static checks',
                               static)
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / 'unit.json'
            command = [sys.executable, '-m', 'ecosim_studio.checks.unit', '--project',
                       str(self.root), '--out', str(out), '--time-limit', str(timeout_s),
                       '--memory-limit', str(MEMORY_GB)]
            if items:
                command += ['--items', ','.join(items)]
            aside = generate.outdated_tests(self.root, spec)
            if aside:
                command += ['--without', ','.join(
                    t.removeprefix('tests/').replace('.py: ', '.') for t in aside)]
            try:
                done = subprocess.run(command, cwd=str(APP_DIR), capture_output=True, text=True,
                                      env=clean_environment(PYTHONDONTWRITEBYTECODE='1'),
                                      timeout=timeout_s + 30)
            except subprocess.TimeoutExpired:
                raise ProjectError('TIMEOUT', f'The tests took more than {timeout_s} seconds') from None
            result = read_json(out)
        if result is None:
            raise ProjectError('INTERNAL', 'The tests could not be started', [finding(
                'UN-07', 'blocking', 'The code of the model cannot be loaded',
                technical=done.stderr[-1500:])])
        if result.get('timeout'):
            raise ProjectError('TIMEOUT', f'The tests took more than {timeout_s} seconds')
        findings = result['findings'] + [finding(
            'UN-07', 'warning', 'A test is set aside, because its equation or phase has changed since '
            'it was written. The verifier calculates it again at the verify stage', technical=t)
            for t in aside]
        return answer(findings, passed=result['passed'], failed=result['failed'])

    # runs -----------------------------------------------------------------

    def _measured(self, periods):
        """(seconds of one process for one period, bytes of one period) in the finished execution with
        the most similar number of periods, or None. In a short run, starting the program counts much."""
        best = None
        for status in self.executions.list(self.project.name):  # the latest first
            done = (status.get('total_runs') or 0) * (status.get('total_steps') or 0)
            if status['state'] == 'done' and done and status.get('duration', 0) > 1:
                distance = abs(math.log(status['total_steps'] / periods))
                if best is None or distance < best[0]:
                    best = distance, status, done
        if best is None:
            return None
        _, status, done = best
        folder = self.root / 'runs' / 'executions' / status['id']
        at_once = status.get('parallel')
        if at_once is None:  # written by version 0.1.0
            model = (read_json(folder / 'metadata.json') or {}).get('model', {})
            at_once = (model.get('simulation_parameters') or {}).get('parallel_runs', 1)
        size = sum(p.stat().st_size for p in folder.rglob('*') if p.is_file())
        return status['duration'] * self._at_once(at_once, status['total_runs']) / done, size / done

    @staticmethod
    def _at_once(parallel, runs):
        """Runs that are really calculated at the same time."""
        return max(1, min(parallel, runs, os.cpu_count() or 1))

    def estimate(self, sizes):
        """(seconds, bytes on the disk or None) for [(runs, periods), ...], from the most similar
        finished run or else from the number of agents."""
        number, steps = sum(r for r, _ in sizes), sum(r * p for r, p in sizes)
        model = read_json(self.root / generate.CONFIG_FILES[0]) or {}
        at_once = self._at_once((model.get('simulation_parameters') or {}).get('parallel_runs', 1), number)
        measured = self._measured(max(p for _, p in sizes))
        if measured:
            return max(1, round(measured[0] * steps / at_once)), round(measured[1] * steps)
        agents = sum(a['population']['value'] for a in self.spec().data['agents'])
        return max(1, round(1 + 6e-5 * agents * steps / at_once)), None

    def run_size(self, scenario=None, runs=None, periods=None):
        """Scenarios, runs, time and disk space of a run, and whether the user must allow it."""
        spec = self.spec()
        found = next((s for s in spec.data['scenarios'] if s['id'] == scenario), None)
        if found is None and scenario is not None:
            raise ProjectError('BAD_INPUT', f'There is no scenario {scenario}. Scenarios: '
                               f'{", ".join(s["id"] for s in spec.data["scenarios"])}')
        chosen = [found] if found else spec.data['scenarios']
        sizes = [(s['runs'] if runs is None else runs, s['periods'] if periods is None else periods)
                 for s in chosen]
        if min(min(size) for size in sizes) < 1:
            raise ProjectError('BAD_INPUT', 'runs and periods must be positive')
        seconds, size = self.estimate(sizes)
        number = sum(r for r, _ in sizes)
        content = {'scenario': scenario, 'runs': runs, 'periods': periods}
        return {'scenarios': chosen, 'runs': number, 'seconds': seconds, 'bytes': size, 'content': content,
                'to_allow': (seconds > LONG_SECONDS or number > MANY_RUNS)
                and not approved(self.root, 'large_run', content)}

    def run_obstacles(self):
        """Raise the reason why the model cannot be run now."""
        spec = self.spec()
        missing = calibration.missing_values(self.root, spec)
        if missing:
            raise ProjectError('NOT_CALIBRATED', 'Some values must be calibrated first', [
                finding('ST-03', 'blocking', f'{spec.variables[m]["description"]} has no value yet',
                        [m]) for m in missing])
        findings = validation.check_configuration(self.root, spec)
        findings += validation.check_code(self.root, spec)
        if blocking(findings):
            raise ProjectError('STATIC_CHECK_FAILED', 'The model does not pass the static checks',
                               findings)
        modules = validation.imported_modules(self.root, spec)
        if not approved(self.root, 'first_run', modules):
            raise ProjectError('APPROVAL_REQUIRED', 'The user must allow the first run of this code. '
                               f'It uses these Python modules: {", ".join(modules)}')
        return spec

    def start_run(self, scenario, runs=None, periods=None, seed=None, purpose='verify', options=None):
        """Start a simulation and return at once."""
        if purpose not in ('verify', 'analyse'):
            raise ProjectError('BAD_INPUT', 'purpose must be "verify" or "analyse"')
        self.run_obstacles()
        if purpose == 'verify':
            runs, periods = runs or VERIFY['runs'], periods or VERIFY['periods']
        size = self.run_size(scenario, runs, periods)
        found, seconds = size['scenarios'][0], size['seconds']
        if purpose == 'verify' and runs > 10:
            raise ProjectError('TOO_MANY_RUNS', 'A verification has at most 10 runs. For more use the '
                               'purpose "analyse"')
        if size['to_allow']:
            raise ProjectError('APPROVAL_REQUIRED', f'{size["runs"]} runs need about '
                               f'{seconds / 60:.0f} minutes. The user must allow this run')
        limit = VERIFY_SECONDS if purpose == 'verify' else max(VERIFY_SECONDS, 3 * seconds)
        execution = self.executions.start(
            self.project, *generate.CONFIG_FILES, found['seed'] if seed is None else seed,
            label='Verification' if purpose == 'verify' else scenario or '',
            options={'scenario': scenario, 'runs': runs, 'periods': periods, 'time_limit': limit,
                     'memory_limit': MEMORY_GB, **(options or {})})
        return answer([], execution=execution, estimated_seconds=seconds)

    def _status(self, execution):
        try:
            return self.executions.status(self.project.name, execution, log_lines=10)
        except StudioError:
            raise ProjectError('UNKNOWN_EXECUTION', f'There is no execution {execution}') from None

    def get_run_status(self, execution):
        """Progress of a run."""
        status = self._status(execution)
        state = STATES.get(status['state'], status['state'])
        findings = []
        if state in ('failed', 'limit_reached'):
            findings.append(finding('RUN-01', 'blocking', status.get('error') or 'The run failed',
                                    technical=(status.get('traceback') or '')[-1500:] or None))
        started = status.get('started')
        elapsed = status.get('duration')
        if elapsed is None and started:
            import datetime as dt
            elapsed = (dt.datetime.now() - dt.datetime.fromisoformat(started)).total_seconds()
        total = (status.get('total_runs') or 0) * (status.get('total_steps') or 0)
        done = int(status['progress'] * total)
        steps = status.get('total_steps') or 1
        return answer(findings, state=state, run=done // steps, period=done % steps,
                      progress=round(status['progress'], 3), elapsed_s=round(elapsed or 0, 1),
                      log=status['log'][-10:])

    def cancel_run(self, execution):
        """Stop a run; what it has written is kept."""
        if self.get_run_status(execution)['state'] not in ('queued', 'running'):
            raise ProjectError('ALREADY_FINISHED', 'This run has already ended')
        try:
            self.executions.cancel(self.project.name, execution)
        except StudioError:
            raise ProjectError('ALREADY_FINISHED', 'This run has already ended') from None
        return answer([], state='cancelled')

    def wait(self, execution, poll=0.2):
        """Wait for a run (command line and verification only; not an MCP tool)."""
        while True:
            state = self._status(execution)['state']
            if state not in ('starting', 'running'):
                return STATES.get(state, state)
            time.sleep(poll)

    def execution_dir(self, execution):
        self._status(execution)
        return self.root / 'runs' / 'executions' / execution

    # results --------------------------------------------------------------

    def _finished(self, execution):
        state = self.get_run_status(execution)['state']
        if state != 'done':
            raise ProjectError('NOT_FINISHED', f'This run is not complete (state: {state})')
        return self.execution_dir(execution)

    def query_results(self, execution, owner, variables, statistic='mean', periods=None, runs=None):
        """Values of an agent type, a market or the economy ("model"): for each scenario, run and period."""
        folder = self._finished(execution)
        spec = self.spec()
        observer = dict(run_checks._owners(spec, run_checks.observers(folder))).get(owner)
        if observer is None:
            raise ProjectError('UNKNOWN_VARIABLE', f'There are no results for "{owner}". Available: '
                               f'{", ".join([*spec.agents, *spec.markets, *(["model"] if spec.recorded() else [])])}')
        choices = [c for c in run_checks.columns_of(observer) if c not in run_checks.KEYS]
        for name in variables:
            if name not in choices:
                near = difflib.get_close_matches(name, choices, 3) or choices
                raise ProjectError('UNKNOWN_VARIABLE', f'{owner} has no observed variable "{name}". '
                                   f'Did you mean: {", ".join(near)}?')
        variables = list(variables)
        if statistic == 'series':
            table = run_checks.read_table(observer, variables, None, runs, periods)
            table = table[[*run_checks.KEYS, observer['id_column'], *variables]]
        elif statistic in ('mean', 'sum'):
            table = self.executions.aggregate(observer, statistic, variables)
            table = table.assign(scenario=table['scenario'].astype(str))
            if periods:
                table = table[table['step'].between(periods[0], periods[-1])]
            if runs:
                table = table[table['run'].isin(runs)]
        elif statistic == 'quantiles':
            import pandas as pd
            found = self.executions.metadata(self.project.name, execution)['scenarios']['scenarios']
            parts = []
            for name in sorted(map(str, found)):  # one at a time, which needs less memory
                frame = run_checks.read_table(observer, variables, name, runs, periods)
                parts.append(frame.groupby(['scenario', 'step'])[variables].quantile([0.1, 0.5, 0.9]))
            table = pd.concat([p for p in parts if len(p)] or parts[:1])
            table = table.rename_axis(['scenario', 'step', 'quantile']).reset_index()
        else:
            raise ProjectError('BAD_INPUT', 'statistic must be series, mean, sum or quantiles')
        folder = self.root / 'results' / 'queries'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'{execution}_{owner}_{statistic}_{digest([variables, periods, runs])[7:15]}.csv'
        table.to_csv(path, index=False)
        rows = json.loads(table.head(LIMIT).to_json(orient='values'))
        more = {'truncated': True, 'total': len(table)} if len(table) > LIMIT else {}
        return answer([], columns=list(table.columns), rows=rows,
                      path=path.relative_to(self.root).as_posix(), **more)

    def check_accounting(self, execution, period=None):
        """Do the accounts of a run close in every period?"""
        findings, residuals, tables = run_checks.accounting(self._finished(execution), self.spec(),
                                                            period)
        return answer(findings, residuals=residuals[:LIMIT], table_paths={
            k: [os.path.relpath(p, self.root) for p in v] for k, v in list(tables.items())[:LIMIT]})

    def stylized_facts(self, execution, scenario=None, burn_in=None):
        """Compare a finished run with the stylized facts of the business cycle."""
        from ..checks import empirical
        result = empirical.facts(self._finished(execution), self.spec(), scenario, burn_in)
        path = f'results/verification/facts_{execution}_{result["scenario"]}.json'
        result = {'execution': execution, **result}
        write_json(self.root / path, result)
        return answer(empirical.findings(result), path=path, **result)

    def run_calibration(self, request):
        """Run a calibration request that the user has approved."""
        path, data = calibration.request_path(self.root, request)
        if calibration.is_sweep(data):
            return self._start_sweep(request)
        path, report = calibration.run(self.root, request)
        if report['result'] == 'not_solved':
            raise ProjectError('NOT_SOLVED', f'The values cannot be used; see {path}',
                               report['checks'])
        return answer(report['checks'], report=path, result=report['result'])

    # parameter sweeps -----------------------------------------------------

    def sweep_plan(self, request):
        """Size, time and findings of a sweep, before anything is run or approved."""
        spec = specification.require_approved(self.root)
        points, scenarios, findings = sweeps.plan(self.root, request, spec)
        runs = len(points) * request['routines'][0]['runs_per_point']
        notes, seconds = [f['message'] for f in findings], None
        if points:
            periods = scenarios['scenarios']['point_1']['scenario_parameters']['no_of_steps']
            seconds = self.estimate([(runs, periods)])[0]
            time_needed = f'{max(seconds, 2)} seconds' if seconds < 120 else f'{seconds / 60:.0f} minutes'
            notes.insert(0, f'Points: {len(points)}; runs: {runs}, each of {periods} periods; time needed: '
                         f'about {time_needed}')
        return {'points': points, 'scenarios': scenarios, 'findings': findings, 'runs': runs,
                'estimated_seconds': seconds, 'notes': notes}

    def _start_sweep(self, request):
        path, data, spec, findings = calibration.ready(self.root, request)
        self.run_obstacles()
        plan = self.sweep_plan(data)
        findings += plan['findings']
        if blocking(findings):
            raise ProjectError('NOT_SOLVED', 'The sweep cannot be run', findings)
        folder = sweeps.write(self.root, path.stem, data, plan['points'], plan['scenarios'])
        execution = self.executions.start(
            self.project, generate.CONFIG_FILES[0], f'{folder}/scenarios.json', sweeps.seed_of(spec, data),
            label=f'Sweep {path.stem}', options={'time_limit': max(VERIFY_SECONDS, 3 * plan['estimated_seconds']),
                                                 'memory_limit': MEMORY_GB})
        sweeps.started(self.root, folder, execution, plan['findings'])
        return answer(findings, execution=execution, runs=plan['runs'],
                      estimated_seconds=plan['estimated_seconds'])

    def sweep_results(self, execution):
        """Table and summary of a finished sweep, by value of each parameter."""
        folder, sweep = sweeps.of_execution(self.root, execution)
        if 'report' not in sweep:
            exec_dir = self._finished(execution)
            findings = run_checks.accounting(exec_dir, self.spec())[0]
            sweeps.collect(self.root, folder, exec_dir, self.spec(), findings)
        found = sweeps.results(self.root, folder)
        if blocking(found['checks']):
            raise ProjectError('NOT_SOLVED', 'The accounts of these runs do not close, so the results must not '
                               'be used', found['checks'])
        rows, more = found.pop('rows'), {}
        if len(rows) > LIMIT:
            more = {'truncated': True, 'total': len(rows)}
        return answer(found.pop('checks'), **found, rows=rows[:LIMIT], **more)


# ----------------------------------------------------------------------
# descriptions for the MCP server
# ----------------------------------------------------------------------

def _schema(required=(), **properties):
    return {'type': 'object', 'properties': properties, 'required': list(required),
            'additionalProperties': False}


TEXT, COUNT = {'type': 'string'}, {'type': 'integer', 'minimum': 1}
TEXTS = {'type': 'array', 'items': TEXT}
EXECUTION = {'type': 'string', 'pattern': r'^\d{8}_\d{6}_\d{6}$'}
TOOLS = {
    'page_image': _schema(['page'], page=COUNT, dpi={'type': 'integer', 'minimum': 72, 'maximum': 600},
                          region={'type': 'array', 'items': {'type': 'number', 'minimum': 0, 'maximum': 1},
                                  'minItems': 4, 'maxItems': 4, 'description': '[left, top, right, '
                                  'bottom] as parts of the page, from its upper left corner; '
                                  '[0, 0.4, 1, 0.6] is a strip in the middle'}),
    'validate_spec': _schema(items=TEXTS),
    'validate_config': _schema(),
    'validate_code': _schema(paths=TEXTS),
    'run_tests': _schema(items=TEXTS, timeout_s={'type': 'integer', 'minimum': 1, 'maximum': 600}),
    'start_run': _schema(['scenario'], scenario=TEXT, runs=COUNT, periods=COUNT,
                         seed={'type': 'integer', 'minimum': 0},
                         purpose={'enum': ['verify', 'analyse'], 'default': 'verify'}),
    'get_run_status': _schema(['execution'], execution=EXECUTION),
    'cancel_run': _schema(['execution'], execution=EXECUTION),
    'query_results': _schema(
        ['execution', 'owner', 'variables'], execution=EXECUTION, owner=TEXT,
        variables={**TEXTS, 'minItems': 1},
        statistic={'enum': ['series', 'mean', 'sum', 'quantiles'], 'default': 'mean'},
        periods={'type': 'array', 'items': {'type': 'integer', 'minimum': 0}, 'minItems': 1,
                 'maxItems': 2, 'description': 'first and last period, counted from 0'},
        runs={'type': 'array', 'items': {'type': 'integer', 'minimum': 0}}),
    'check_accounting': _schema(['execution'], execution=EXECUTION,
                                period={'type': 'integer', 'minimum': 0}),
    'stylized_facts': _schema(['execution'], execution=EXECUTION, scenario=TEXT,
                              burn_in={'type': 'integer', 'minimum': 0}),
    'run_calibration': _schema(['request'], request=TEXT),
    'sweep_results': _schema(['execution'], execution=EXECUTION),
}


def call(root, name, arguments):
    """One tool call with JSON arguments; every problem becomes an answer."""
    from jsonschema import Draft202012Validator
    try:
        if name not in TOOLS:
            raise ProjectError('BAD_INPUT', f'There is no tool {name}')
        error = next(Draft202012Validator(TOOLS[name]).iter_errors(arguments), None)
        if error:
            place = '.'.join(str(p) for p in error.absolute_path)
            raise ProjectError('BAD_INPUT', f'{place}: {error.message}' if place else error.message)
        box = root if isinstance(root, Toolbox) else Toolbox(root)
        return getattr(box, name)(**arguments)
    except ProjectError as error:
        return {'ok': False, 'error': error.code, 'message': str(error), 'findings': error.findings}
    except Exception as error:  # the agent gets an answer, the log the details
        import traceback
        traceback.print_exc()
        return {'ok': False, 'error': 'INTERNAL', 'message': f'{type(error).__name__}: {error}',
                'findings': []}
