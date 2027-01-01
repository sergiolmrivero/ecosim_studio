"""Routes of specification projects: document, specification, stages, permissions.

A stage runs in a process of its own (``ecosimstudio stage``), so a long job
does not depend on a request, and cancelling ends it with everything it
started. The server module itself never loads the Claude Agent SDK.
"""
import datetime as dt
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import (calibration, checks, code_source, corrections, documents, guard, pdf, revision, spec as specification, trace, values,
               workflow)
from .access import Access
from .checks import empirical
from .project import (HERE, INVENTORY, SPEC, STATE, ProjectError, approved, blocking, digest, finding, is_spec_project, read_json,
                      removed, write_json)
from .projects import StudioError, check_name

HTTP = {'NO_CONSENT': 403, 'BUDGET': 402, 'NOT_READY': 409, 'BUSY': 409, 'CONFLICT': 409,
        'OPEN_ITEMS': 422, 'BAD_INPUT': 422, 'TOO_LARGE': 413, 'UNKNOWN_TYPE': 415, 'NO_CLAUDE': 503,
        'NO_PDF': 503, 'NO_PANDOC': 503, 'SPEC_MISSING': 404, 'NOT_FOUND': 404, 'APPROVAL_REQUIRED': 409, 'STATIC_CHECK_FAILED': 409,
        'NOT_CALIBRATED': 409, 'FILE_MISSING': 404, 'NOT_FINISHED': 409, 'NOT_SOLVED': 422,
        'UNKNOWN_EXECUTION': 404}
RUN_RE = re.compile(r'^[a-z_]+_\d{8}_\d{6}_\d{6}$')
BASE = '/api/projects/<project>'


class Jobs:
    """Processes of stages that this server has started."""

    def __init__(self):
        self.running, self.lock = {}, threading.Lock()
        self.access = Access()  # the key typed in the interface
        self.options = []  # more options of the worker (tests)

    def start(self, root, stage, more_attempts=False):
        problem = workflow.start_problem(root, stage)
        if problem:
            raise ProjectError('NOT_READY', problem)
        run_id = f'{stage}_{dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")}'
        command = [sys.executable, '-m', 'ecosim_studio', 'stage', str(root), stage, '--claude',
                   '--run-id', run_id, *(f'--worker-option={o}' for o in self.options)]
        if more_attempts:
            command.append('--more-attempts')
        with self.lock:
            old = self.running.get(str(root))
            if old and not workflow.lock_of(root):  # the stage has ended, its process almost
                try:
                    old[0].wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            if old and old[0].poll() is None or workflow.lock_of(root):
                raise ProjectError('BUSY', 'Work is already going on in this project')
            process = subprocess.Popen(command, cwd=str(HERE.parent), stdout=subprocess.DEVNULL,
                                       start_new_session=True, env=self.access.environment(stage))
            self.running[str(root)] = (process, run_id, stage)
        path = root / workflow.LOG / f'{run_id}.jsonl'
        for _ in range(100):  # until the stage has taken over
            if path.is_file() or process.poll() is not None:
                break
            time.sleep(0.1)
        return {'id': run_id, 'stage': stage}

    def cancel(self, root, run_id):
        entry = self.running.get(str(root))
        if not entry or entry[1] != run_id or entry[0].poll() is not None:
            raise ProjectError('CONFLICT', 'This job has already ended')
        process = entry[0]
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            if os.name == 'posix':
                os.killpg(process.pid, signal.SIGKILL)  # the group that this server created
            else:
                process.kill()
            process.wait(timeout=5)
        workflow.mark_cancelled(root, entry[2])

    def stop_all(self):
        for root, (process, run_id, _) in list(self.running.items()):
            if process.poll() is None:
                process.terminate()


def _events(path, after=0):
    """Events of a stage with a number above ``after``."""
    if not path.is_file():
        return []
    found = []
    for line in path.read_text(encoding='utf-8').splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue  # the last line is still being written
        if event['n'] > after:
            found.append(event)
    return found


def stream(path, after=0, alive=lambda: True, wait=1800):
    """Server-Sent Events of a stage until it ends; one text for each event."""
    end = time.time() + wait
    last_sign = time.time()
    while time.time() < end:
        events = _events(path, after)
        for event in events:
            after = event['n']
            yield f'id: {after}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n'
            if event['kind'] == 'end':
                return
        if not events and not alive():
            yield 'data: {"kind": "end", "text": "", "state": "interrupted"}\n\n'
            return
        if time.time() - last_sign > 15:
            last_sign = time.time()
            yield ': still working\n\n'
        time.sleep(0.3)


def browse(text, projects):
    """Folders inside a folder (names only), to choose one for an import or an export.

    A path that does not exist, for example half a path that somebody typed, opens
    the nearest folder above it.
    """
    home = Path.home()
    folder = Path(text.strip()).expanduser() if text.strip() else home
    if not folder.is_absolute():
        folder = home
    folder = folder.resolve()
    while not folder.is_dir() and folder != folder.parent:
        folder = folder.parent
    found = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    if entry.name.startswith('.') or not entry.is_dir():
                        continue
                    path = folder / entry.name
                    found.append({'name': entry.name, 'path': str(path), 'model':
                                  (path / 'config.json').is_file() or (path / 'models').is_dir()})
                except OSError:
                    continue  # e.g. a folder of another user
    except OSError:
        raise ProjectError('BAD_INPUT', f'You may not open the folder {folder}') from None
    drives = os.listdrives() if os.name == 'nt' else ['/']
    return {'path': str(folder), 'parent': str(folder.parent) if folder != folder.parent else None,
            'folders': sorted(found, key=lambda f: f['name'].casefold()),
            'places': [{'name': 'Home', 'path': str(home)},
                       {'name': 'Projects of EcoSimStudio', 'path': str(projects)},
                       *({'name': 'Computer' if d == '/' else d, 'path': d} for d in drives)]}


def register(route):
    def root_of(studio, project):
        root = studio.workspace.project_path(project)
        if not is_spec_project(root):
            raise ProjectError('NOT_FOUND', 'This project was not made from a model document')
        return root

    def idle(root):
        if (workflow.lock_of(root) or {}).get('mode'):
            raise ProjectError('BUSY', 'Wait until the current work has ended, or cancel it')

    def claude_problem(studio):
        from . import claude_worker
        return None if studio.jobs.options else claude_worker.available(studio.jobs.access)

    def key_state(studio, note=None):
        problem = claude_problem(studio)
        return {**studio.jobs.access.state(), 'claude_problem': problem, 'note': note}

    @route('GET', '/api/claude-key')
    def read_key(studio, q, body):
        return key_state(studio)

    @route('POST', '/api/claude-key')
    def set_key(studio, q, body):
        return key_state(studio, studio.jobs.access.set(body.get('key') if isinstance(body, dict) else None))

    @route('DELETE', '/api/claude-key')
    def forget_key(studio, q, body):
        studio.jobs.access.forget()
        return key_state(studio)

    @route('GET', f'{BASE}/claude-code')
    def claude_code(studio, q, body, project):
        from . import claude_setup
        return claude_setup.state(root_of(studio, project))

    @route('POST', f'{BASE}/claude-code')
    def prepare_claude_code(studio, q, body, project):
        from . import claude_setup
        root = root_of(studio, project)
        idle(root)
        version = claude_setup.claude_version()
        if version and version < claude_setup.MINIMUM:
            raise ProjectError('BAD_INPUT', 'Your Claude Code is too old for the checks of EcoSimStudio. '
                                            'Update it with: claude update')
        claude_setup.setup(root, write=True)
        return claude_setup.state(root)

    @route('GET', '/api/folders')
    def folders(studio, q, body):
        return browse(q.get('path', ''), studio.workspace.projects_dir)

    @route('POST', '/api/projects/document')
    def create(studio, q, body):
        """A new, empty project for a model document."""
        name = check_name(body.get('name'))
        studio.workspace._check_free(name)
        path = studio.workspace.projects_dir / name
        for folder in ('docs/source', 'docs/extraction', 'models', 'scenarios', 'papers', STATE):
            (path / folder).mkdir(parents=True)
        return studio.workspace.project(name).info()

    @route('POST', f'{BASE}/specification-from-code')
    def from_code(studio, q, body, project):
        """A new project for the specification of an imported model, which stays as it is."""
        source, name = studio.workspace.project(project), check_name(body.get('name'))
        studio.workspace._check_free(name)
        code_source.create(source, studio.workspace.projects_dir / name, body.get('model'), body.get('scenarios'))
        return studio.workspace.project(name).info()

    @route('POST', f'{BASE}/documents')
    def upload(studio, q, body, project):
        root = root_of(studio, project)
        idle(root)
        if not isinstance(body, bytes) or not body:
            raise ProjectError('BAD_INPUT', 'The file is empty')
        return {'files': documents.store(root, q.get('name', ''), body)}

    def chosen(body):
        files = body.get('files')
        if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
            raise ProjectError('BAD_INPUT', 'No file was chosen')
        return files

    @route('POST', f'{BASE}/documents/remove')
    def remove_files(studio, q, body, project):
        """The files stay on the disk; they are only not used any more."""
        root = root_of(studio, project)
        idle(root)
        workflow.remove_files(root, chosen(body))
        return state(studio, q, body, project)

    @route('POST', f'{BASE}/documents/restore')
    def restore_files(studio, q, body, project):
        root = root_of(studio, project)
        idle(root)
        workflow.restore_files(root, chosen(body))
        return state(studio, q, body, project)

    @route('GET', f'{BASE}/documents/pages/<page>')
    def page(studio, q, body, project, page):
        """Image of a page, e.g. 3.png, as the document reader saw it."""
        path = root_of(studio, project) / pdf.PAGES / page
        if not re.fullmatch(r'\d{1,4}\.png', page) or not path.is_file():
            raise ProjectError('NOT_FOUND', 'There is no image of this page')
        return 'image/png', path.read_bytes(), None

    @route('GET', f'{BASE}/inventory')
    def inventory(studio, q, body, project):
        root = root_of(studio, project)
        data = read_json(root / INVENTORY)
        try:
            findings = documents.check_inventory(root, open_pdf=False) if data else []
        except ProjectError as error:  # e.g. another Word file, which is converted when it is read
            findings = [finding('IN-06', 'blocking', str(error))]
        scanned = (read_json(root / documents.SCAN) or {}).get('pdf', {})
        pages = [] if scanned.get('path') in removed(root) else scanned.get('pages', [])
        return {'inventory': data, 'findings': findings,
                'files': list(documents.sources(root)),
                'links': corrections.links(data, read_json(root / SPEC)),
                'places': {p['page']: p.get('places', {}) for p in pages}}

    @route('POST', f'{BASE}/inventory/accept')
    def accept_items(studio, q, body, project):
        root, items = root_of(studio, project), body.get('items')
        idle(root)
        corrections.accept(root, None if items is None else set(items), str(body.get('name') or ''))
        return inventory(studio, q, body, project)

    @route('PUT', f'{BASE}/inventory/items/<item>')
    def correct_item(studio, q, body, project, item):
        """How an item reads; with the equation of the specification that was made from it."""
        root = root_of(studio, project)
        idle(root)
        corrections.correct(root, item, body.get('before'), body.get('content'),
                            str(body.get('name') or ''), body.get('equation'))
        return inventory(studio, q, body, project)

    @route('GET', f'{BASE}/documents/lines')
    def lines(studio, q, body, project):
        start, end = (int(q[k]) if q.get(k, '').isdigit() else 1 for k in ('from', 'to'))
        return corrections.source_lines(root_of(studio, project), q.get('file', ''), start,
                                        min(max(start, end), start + 200))

    @route('PUT', f'{BASE}/spec/equations/<equation>')
    def change_equation(studio, q, body, project, equation):
        root = root_of(studio, project)
        idle(root)
        corrections.save_equation(root, equation, body.get('before'), body.get('equation') or {},
                                  str(body.get('name') or ''))
        return read_spec(studio, q, body, project)

    @route('POST', f'{BASE}/spec/calculate')
    def calculate(studio, q, body, project):
        root_of(studio, project)
        cases, samples = body.get('cases'), body.get('samples')
        if not isinstance(cases, list) or not isinstance(samples, list):
            raise ProjectError('BAD_INPUT', 'Cases and samples are needed')
        return {'results': corrections.calculate(cases, samples)}

    @route('GET', f'{BASE}/trace/<equation>')
    def trace_equation(studio, q, body, project, equation):
        return trace.trace(root_of(studio, project), equation)

    @route('GET', f'{BASE}/conflicts')
    def conflicts(studio, q, body, project):
        """Functions that the user has edited and the specification changed."""
        root = root_of(studio, project)
        model = specification.require_approved(root)
        return {'conflicts': [{**c, 'version': revision.version_of(c),
                               'my_changes': revision.compare(c['base'], c['mine']),
                               'new_changes': revision.compare(c['base'], c['new'])}
                              for c in revision.conflicts(root, model)]}

    @route('POST', f'{BASE}/conflicts')
    def resolve(studio, q, body, project):
        root = root_of(studio, project)
        idle(root)
        revision.resolve(root, specification.require_approved(root), str(body.get('path')),
                         str(body.get('unit')), body.get('choice'), str(body.get('name') or ''),
                         body.get('version'), str(body.get('text') or ''))
        return conflicts(studio, q, body, project)

    @route('POST', f'{BASE}/drift')
    def drift(studio, q, body, project):
        """For each entry changed outside the application: is the file right, or the specification?"""
        root = root_of(studio, project)
        idle(root)
        take = body.get('take')
        values.resolve_drift(root, take if isinstance(take, list) else [], str(body.get('name') or ''))
        return state(studio, q, body, project)

    @route('GET', f'{BASE}/workflow')
    def state(studio, q, body, project):
        root = root_of(studio, project)
        from . import claude_worker
        lock, problem = workflow.lock_of(root), claude_problem(studio)
        return {**workflow.status(root), 'consent_given': workflow.consent_given(root),
                'claude_problem': problem, 'asks_key': problem == claude_worker.NO_KEY,
                'files': list(documents.sources(root)), 'removed_files': list(removed(root)), 'lock': lock,
                'drift': values.drift(root), 'code_source': code_source.facts(root),
                'job': lock['run'] if lock and lock['mode'] == 'studio' else None}

    @route('POST', f'{BASE}/workflow/options')
    def options(studio, q, body, project):
        workflow.set_options(root_of(studio, project), body.get('budget'), body.get('model'))
        return state(studio, q, body, project)

    @route('POST', f'{BASE}/workflow/release')
    def release(studio, q, body, project):
        workflow.release(root_of(studio, project))
        return state(studio, q, body, project)

    @route('POST', f'{BASE}/approvals')
    def allow(studio, q, body, project):
        """Consent, or permission for an action listed in the state of the workflow."""
        root, person = root_of(studio, project), str(body.get('name') or '')
        action, content = body.get('action'), body.get('content')
        if action == 'consent':
            workflow.consent(root, person)
        elif action == 'missing_file':
            details = workflow.status(root)['details'].get('intake', {}).get('findings', [])
            if content not in [f['message'] for f in details if f['code'] in ('IN-01', 'IN-10')]:
                raise ProjectError('CONFLICT', 'This file is no longer missing')
            workflow.allow(root, action, content, person)
        else:
            needed = [n for n in workflow.approvals_needed(root)
                      if n['action'] == action and n['content'] == content]
            if not needed:
                raise ProjectError('CONFLICT', 'This has changed meanwhile. Look at it again')
            workflow.allow(root, action, content, person)
        return state(studio, q, body, project)

    @route('GET', f'{BASE}/spec')
    def read_spec(studio, q, body, project):
        root = root_of(studio, project)
        data = specification.load(root)
        findings = specification.check(data)
        broken = any(f['code'] == 'ST-01' for f in findings)
        return {'spec': data, 'hash': specification.content_hash(data), 'findings': findings,
                'state': None if broken else specification.effective_state(data),
                'obstacles': [] if broken else specification.approval_obstacles(data),
                'approved_before': (root / specification.APPROVED_COPY).is_file(),
                'to_approve': [] if broken else specification.to_approve(root, data)}

    @route('PUT', f'{BASE}/spec/items/<part>/<item>')
    def change_item(studio, q, body, project, part, item):
        """The user corrects an item; ``before`` is the item as it was shown."""
        root = root_of(studio, project)
        idle(root)
        data = specification.load(root)
        if part not in (*guard.PARTS, 'instruments', 'scenarios'):
            raise ProjectError('BAD_INPUT', f'There is no part {part}')
        place = next((i for i, e in enumerate(data[part]) if e['id'] == item), None)
        if place is None or data[part][place] != body.get('before'):
            raise ProjectError('CONFLICT', 'This item was changed meanwhile. Look at it again')
        new = body.get('item')
        if not isinstance(new, dict) or new.get('id') != item:
            raise ProjectError('BAD_INPUT', 'The identifier must stay the same')
        if part in guard.PARTS:
            new['provenance'] = {**data[part][place]['provenance'], 'status': 'confirmed'}
        data[part][place] = new
        findings = [f for f in specification.check(data) if f['code'] in ('ST-01', 'ST-02')]
        if findings:
            raise ProjectError('BAD_INPUT', 'The item cannot be saved like this', findings)
        write_json(root / SPEC, data)
        return read_spec(studio, q, body, project)

    @route('POST', f'{BASE}/spec/confirm')
    def confirm(studio, q, body, project):
        root = root_of(studio, project)
        idle(root)
        data = specification.load(root)
        items = body.get('items')
        specification.confirm(data, None if items is None else set(items), str(body.get('name') or ''))
        write_json(root / SPEC, data)
        return read_spec(studio, q, body, project)

    @route('POST', f'{BASE}/spec/issues/<issue>/decision')
    def decide(studio, q, body, project, issue):
        root = root_of(studio, project)
        idle(root)
        data = specification.load(root)
        specification.decide(data, issue, body.get('option'), str(body.get('name') or ''),
                             str(body.get('text') or ''))
        write_json(root / SPEC, data)
        return read_spec(studio, q, body, project)

    @route('POST', f'{BASE}/spec/approval')
    def approve(studio, q, body, project):
        root = root_of(studio, project)
        workflow.approve(root, str(body.get('name') or ''), body.get('hash'))
        return state(studio, q, body, project)

    @route('POST', f'{BASE}/jobs')
    def start(studio, q, body, project):
        root, stage = root_of(studio, project), body.get('stage')
        if stage in ('intake', 'formalize', 'check', 'generate_code', 'verify', 'run_analyse'):
            problem = claude_problem(studio)
            if problem:
                raise ProjectError('NO_CLAUDE', problem)
            if not workflow.consent_given(root):
                raise ProjectError('NO_CONSENT', workflow.CONSENT)
        return studio.jobs.start(root, stage, bool(body.get('more_attempts')))

    @route('GET', f'{BASE}/jobs/<job>/events')
    def events(studio, q, body, project, job):
        root = root_of(studio, project)
        path = root / workflow.LOG / f'{job}.jsonl'
        if not RUN_RE.match(job) or not path.is_file():
            raise ProjectError('NOT_FOUND', 'There is no such job')
        after = int(q['after']) if q.get('after', '').isdigit() else 0

        def alive():
            return (workflow.lock_of(root) or {}).get('run') == job
        return ('stream', lambda last: stream(path, max(after, last), alive))

    @route('POST', f'{BASE}/jobs/<job>/cancel')
    def cancel(studio, q, body, project, job):
        root = root_of(studio, project)
        studio.jobs.cancel(root, job)
        return state(studio, q, body, project)

    @route('GET', f'{BASE}/verification')
    def verification(studio, q, body, project):
        report = checks.latest(root_of(studio, project))
        if report is None:
            raise ProjectError('NOT_FOUND', 'The model has not been verified yet')
        return {**report, 'current': 'verify' in workflow.finished(root_of(studio, project))}

    @route('GET', f'{BASE}/verification/tables')
    def tables(studio, q, body, project):
        """Balance sheet and flow matrix of the short run of the last verification."""
        root = root_of(studio, project)
        report = checks.latest(root)
        if not report or not report.get('execution'):
            raise ProjectError('NOT_FOUND', 'The last verification made no run')
        from .tools import Toolbox
        return trace.tables(root, Toolbox(root).execution_dir(report['execution']), q.get('run'))

    @route('GET', f'{BASE}/verification/facts')
    def saved_facts(studio, q, body, project):
        """Runs that can be compared with the stylized facts, and the comparisons made before."""
        root = root_of(studio, project)
        model = read_json(root / SPEC)
        swept = {data.get('execution') for _, data in calibration.sweep.sweeps(root)}
        found = []
        for e in studio.executions.list(project):
            if e['state'] == 'done' and e['id'] not in swept:
                used = read_json(root / 'runs/executions' / e['id'] / 'metadata.json') or {}
                used = (used.get('scenarios') or {}).get('scenarios') or {}
                found.append({'execution': e['id'], 'periods': {
                    name: s['scenario_parameters']['no_of_steps'] for name, s in used.items()}})
        results = [read_json(p) for p in sorted((root / checks.REPORTS).glob('facts_*.json'))]
        known = {e['execution'] for e in found}
        return {'runs': found, 'results': [r for r in results if r and r.get('execution') in known],
                'defined': bool(model and model.get('indicators')), 'needed': empirical.MIN_PERIODS,
                'scenarios': [{k: s.get(k, 0) for k in ('id', 'name', 'burn_in')} for s in (model or {}).get('scenarios', [])]}

    @route('POST', f'{BASE}/verification/facts')
    def compare_facts(studio, q, body, project):
        """Compare one scenario of a finished run with the stylized facts of the business cycle."""
        burn_in = body.get('burn_in')
        if burn_in is not None and (isinstance(burn_in, bool) or not isinstance(burn_in, int) or burn_in < 0):
            raise ProjectError('BAD_INPUT', 'The number of first periods left out must be a whole number, 0 or more')
        return toolbox(studio, project).stylized_facts(str(body.get('execution')), body.get('scenario'), burn_in)

    # parameter sweeps -----------------------------------------------------

    def toolbox(studio, project):
        """The tools of a project; its runs belong to this server, as those of the Execution tab."""
        from .tools import Toolbox
        box = Toolbox(root_of(studio, project))
        box.executions, box.project = studio.executions, studio.workspace.project(project)
        return box

    def sweep_request(root, body):
        """A complete request from the fields of the form."""
        part = body.get('sweep')
        if not isinstance(part, dict):
            raise ProjectError('BAD_INPUT', 'The description of the sweep is missing')
        model = specification.require_approved(root)
        request = {'schema_version': '1.0', 'document': 'request', 'spec_hash': specification.content_hash(model.data),
                   'scenario': str(body.get('scenario')), 'output': 'scenarios/scenarios.json',
                   'routines': [{**part, 'routine': 'parameter_sweep'}]}
        problems = blocking(calibration.check_request(root, request, model))
        if problems:
            raise ProjectError('BAD_INPUT', 'The sweep has errors', problems)
        return request

    @route('GET', f'{BASE}/sweeps')
    def sweeps(studio, q, body, project):
        """Sweeps that were run, requests that wait, and what can be varied and measured."""
        root, found, used = root_of(studio, project), [], set()
        for folder, data in calibration.sweep.sweeps(root):
            used.add(digest(data['request']))
            try:
                state_now = studio.executions.status(project, data.get('execution'), log_lines=0)['state']
            except StudioError:
                state_now = 'deleted'
            found.append({'name': Path(folder).name.rsplit('_', 3)[0], 'execution': data.get('execution'),
                          'state': state_now, 'results': state_now == 'done' or 'report' in data, 'points': len(data['points']),
                          'runs': len(data['points']) * data['request']['routines'][0]['runs_per_point']})
        waiting = []
        for path in sorted((root / calibration.REQUESTS).glob('*.json')):
            data = read_json(path)
            if isinstance(data, dict) and calibration.is_sweep(data) and digest(data) not in used:
                waiting.append({'request': path.relative_to(root).as_posix(), 'name': path.stem,
                                'approved': approved(root, 'calibration', data)})
        model = read_json(root / SPEC)  # a new project has none
        ready = bool(model) and specification.effective_state(model) == 'approved'
        return {'sweeps': found, 'requests': waiting,
                'choices': calibration.sweep.choices(specification.Spec(model)) if ready else None}

    @route('POST', f'{BASE}/sweeps/plan')
    def plan_sweep(studio, q, body, project):
        """How many runs, how long, and what to know, before the user allows it."""
        box = toolbox(studio, project)
        plan = box.sweep_plan(sweep_request(box.root, body))
        return {k: plan[k] for k in ('runs', 'estimated_seconds', 'notes', 'findings')} | {'ok': not blocking(plan['findings'])}

    @route('POST', f'{BASE}/sweeps')
    def start_sweep(studio, q, body, project):
        """Start a sweep that the user has described, or a request that waits. Starting it is the permission."""
        box, person = toolbox(studio, project), str(body.get('name') or '')
        idle(box.root)
        if not person.strip():
            raise ProjectError('BAD_INPUT', 'An approval needs the name of the person')
        relative = body.get('request')
        if relative is None:
            request = sweep_request(box.root, body)
            box.run_obstacles()
            label = re.sub(r'[^A-Za-z0-9_-]+', '_', str(body.get('label') or '')).strip('_')[:40] or 'sweep'
            number, folder = 1, box.root / calibration.REQUESTS
            while (folder / f'{label}_{number}.json').exists():
                number += 1
            relative = f'{calibration.REQUESTS}/{label}_{number}.json'
            write_json(box.root / relative, request)
        calibration.approve(box.root, relative, person)
        return box.run_calibration(relative)

    @route('GET', f'{BASE}/sweeps/<execution>')
    def sweep_result(studio, q, body, project, execution):
        return toolbox(studio, project).sweep_results(execution)

    @route('GET', f'{BASE}/sweeps/<execution>/csv')
    def sweep_csv(studio, q, body, project, execution):
        box = toolbox(studio, project)
        path = box.root / box.sweep_results(execution)['path']
        return 'text/csv; charset=utf-8', path.read_bytes(), f'{project}_{path.parent.name}.csv'
