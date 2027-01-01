"""The nine stages of a specification project: order, conditions, attempts, state.

Only this module decides what comes next. A stage consists of work of the
program, jobs of Claude agents, and checks made by the program. There are two
ways to do the jobs:

* ``Worker``: each job is a process of claude_worker.py (the application);
* ``ClaudeCode``: the task is printed, the user's own Claude Code session gives
  it to the subagent, and then the same command is started again.

Both use the same files and the same checks.
"""
import contextlib
import datetime as dt
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

from . import (calibration, checks, code_source, documents, generate, guard, pdf, revision, spec as specification,
               validation)
from .project import (APPROVALS, HERE, INVENTORY, SPEC, STAGES, STATE, ProjectError, approved, blocking,
                      digest, finding, now, read_json, record_approval, removed, schema_findings, write_json)
from .spec import Spec, effective_state, require_approved
from .tools import Toolbox

WORKFLOW, PROGRESS = f'{STATE}/workflow.json', f'{STATE}/progress.json'
LOCK, LOG = f'{STATE}/lock.json', f'{STATE}/log'
JOBS, HANDOFF = f'{STATE}/jobs', f'{STATE}/handoff'
CHECKED = f'{STATE}/base/checked.json'
ATTEMPTS, ROUNDS = 3, 9
DEFAULT_BUDGET = 5.0
MODELS = json.loads((HERE / 'claude' / 'models.json').read_text(encoding='utf-8'))
LABELS = {'intake': 'Read the document', 'formalize': 'Write the specification',
          'check': 'Check the economics', 'approve': 'Approve the specification',
          'generate_config': 'Generate the configuration', 'generate_code': 'Generate the code',
          'calibrate': 'Calibrate', 'verify': 'Verify', 'run_analyse': 'Run and analyse'}
CONSENT = ('The model document and the files of this project will be sent to Claude, a service of '
           'Anthropic, over the internet. Do not continue if you may not share the document. Under '
           'Anthropic\'s commercial terms, API data are not used to train models by default and are '
           'normally deleted after 30 days. Please check the current terms for your account.')


# ----------------------------------------------------------------------
# state
# ----------------------------------------------------------------------

def _new(root):
    return {'schema_version': '1.0', 'project': Path(root).resolve().name,
            'stages': [{'stage': s, 'state': 'pending'} for s in STAGES]}


def load(root):
    return read_json(Path(root) / WORKFLOW) or _new(root)


def _progress(root):
    """Messages and findings of each stage, attempts, decisions already worked in."""
    return {'stages': {}, 'attempts': {}, 'applied': [], 'pending': None,
            **(read_json(Path(root) / PROGRESS) or {})}


def _update(root, stage=None, **changes):
    state = load(root)
    entry = next((s for s in state['stages'] if s['stage'] == stage), state)
    for key, value in changes.items():
        if value is None and key != 'job':
            entry.pop(key, None)
        else:
            entry[key] = value
    write_json(Path(root) / WORKFLOW, state)
    return state


def _file_digest(root, *paths):
    return digest({p: digest((Path(root) / p).read_bytes()) for p in paths
                   if (Path(root) / p).is_file()})


def _spec_without_settling(data):
    """The specification without questions, confirmations and approval."""
    def clean(value):
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items() if k != 'provenance'}
        return [clean(v) for v in value] if isinstance(value, list) else value
    return clean({k: v for k, v in data.items() if k not in ('issues', 'approval', '$schema')})


def inputs(root, stage):
    """{name: hash} of what a stage depends on; a difference makes it out of date."""
    root = Path(root)
    if stage == 'intake':
        return documents.sources(root)
    if stage == 'formalize':
        inventory = read_json(root / INVENTORY) or {}
        return {'inventory': _inventory_digest(inventory, ('used_in', 'user_check'))}
    data = read_json(root / SPEC)
    if data is None:
        return {}
    if stage == 'check':
        return {'specification': digest(_spec_without_settling(data))}
    whole = {'specification': specification.content_hash(data)}
    if stage == 'approve':
        return whole
    try:
        spec = Spec(data)
        if stage == 'generate_config':
            return {'configuration': digest([generate.model_json(spec), generate.scenarios_json(spec)])}
        if stage == 'calibrate':
            return {'values': digest(_values(spec))}
        code = digest([generate.fixed_files(spec), generate.skeletons(spec),
                       [e['cases'] for e in spec.coded_equations()]])
    except (KeyError, TypeError):
        return whole
    if stage == 'generate_code':
        return {'structure and equations': code}
    return {**whole, 'configuration': _file_digest(root, *generate.CONFIG_FILES),
            'code': _file_digest(root, *(p for p in generate.code_files(root)
                                         if not p.startswith('tests/')))}


def _inventory_digest(inventory, without):
    items = [{k: v for k, v in i.items() if k not in without} for i in inventory.get('items', [])]
    differences = [{k: v for k, v in d.items() if k != 'issue'}
                   for d in inventory.get('differences', [])]
    return digest([items, differences] if differences else items)


def _values(spec):
    """What a calibration depends on: values, numbers of agents, balance sheets, steady state."""
    return [[[v['id'], v['initial'], v.get('bounds'), v.get('balance_sheet'), v['nature'],
              v['kind']] for v in spec.data['variables']],
            [[a['id'], a['population']['value']] for a in spec.data['agents']],
            [[i['id'], i['kind']] for i in spec.data['instruments']],
            [[s['id'], [[c['variable'], c['value'], c.get('from_period')]
                        for c in s.get('changes', [])]] for s in spec.data['scenarios']],
            [[e['id'], e['inputs'], e['cases']] for e in spec.data['equations']
             if e['kind'] == 'steady_state']]


def _to_work_in(root, data):
    """Questions with an answer of the user that is not worked into the specification yet."""
    applied = _progress(root)['applied']
    return [i['id'] for i in data['issues'] if i['status'] == 'decided' and i['id'] not in applied]


def _current(root, stage, entry):
    """Does a finished stage still belong to its inputs?"""
    if stage == 'check' and _to_work_in(root, read_json(Path(root) / SPEC) or {'issues': []}):
        return False
    known = entry.get('inputs_hash')
    if known == inputs(root, stage):
        return True
    if stage == 'formalize':  # version 0.3 included the check of the user
        old = _inventory_digest(read_json(Path(root) / INVENTORY) or {}, ('used_in',))
        return known == {'inventory': old}
    # version 0.3 kept the hash of the whole specification for these two stages
    return stage in ('generate_config', 'calibrate') and list(known or {}) == ['specification'] \
        and known == inputs(root, 'approve')


def still_valid(root, stages):
    """These finished stages are not affected by a change that the program has worked in itself."""
    state = load(root)
    for entry in state['stages']:
        if entry['stage'] in stages and entry['state'] == 'done':
            entry['inputs_hash'] = inputs(root, entry['stage'])
    write_json(Path(root) / WORKFLOW, state)


def finished(root):
    """Stages that are done and up to date now."""
    return [s['stage'] for s in status(root)['stages'] if s['state'] == 'done']


def _alive(pid):
    if os.name == 'nt':  # there os.kill would send Ctrl+C
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return False
        running = ctypes.windll.kernel32.WaitForSingleObject(handle, 0) == 0x102  # not ended
        ctypes.windll.kernel32.CloseHandle(handle)
        return running
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def lock_of(root):
    """The program or session that is working in the project, or None."""
    lock = read_json(Path(root) / LOCK)
    if lock and lock['mode'] == 'studio' and not _alive(lock['pid']):
        return None
    return lock


def _snapshot_of_work(root):
    """State, progress and lock that belong together.

    A job writes its lock before "running" and removes it after the final state, so the lock must
    be the same before and after the state was read; otherwise a job began or ended meanwhile.
    """
    for _ in range(20):
        lock = lock_of(root)
        state, progress = load(root), _progress(root)
        if lock_of(root) == lock:
            break
    return state, progress, lock


def _without_removed(root, details):
    """The messages of the reading, without those about files that the user has removed since."""
    gone, reading = removed(root), details.get('intake', {})
    if not gone or not reading.get('findings'):
        return details
    main = (read_json(Path(root) / documents.SCAN) or {}).get('main')
    left = [] if main in gone else [
        f for f in reading['findings'] if not any(p in f['message'] for p in gone)]
    return {**details, 'intake': {**reading, 'findings': left}}


def _present(root):
    """(state, progress, lock, next stage): the state of all stages, compared with the files."""
    state, progress, lock = _snapshot_of_work(root)
    following = None
    for entry in state['stages']:
        stage, before = entry['stage'], entry['state']
        if before == 'running' and not lock:
            entry['state'] = 'failed'
            progress['stages'][stage] = {'message': 'The work was interrupted. What was finished is '
                                         'kept; start the stage again to continue', 'findings': []}
        elif before == 'done' and not _current(root, stage, entry):
            entry['state'] = 'stale'
        if stage == 'approve' and (root / SPEC).is_file():
            data = read_json(root / SPEC)
            if effective_state(data) != 'approved' and entry['state'] == 'done':
                entry['state'] = 'stale'
        if following is None and entry['state'] != 'done':
            following = stage
    return state, progress, lock, following


def status(root):
    """State of all stages, compared with the files, and what to do next. Writes nothing."""
    root = Path(root)
    state, progress, lock, following = _present(root)
    return {**state, 'next': following, 'lock': lock,
            'details': _without_removed(root, progress['stages']), 'labels': LABELS, 'consent_text': CONSENT,
            'models': MODELS, 'model': progress.get('model') or MODELS['default'],
            'approvals_needed': approvals_needed(root, following), 'conflicts': _conflicts(root)}


def _conflicts(root):
    """Functions with a version of the user and a new one: [{'path', 'unit'}]."""
    data = read_json(root / SPEC)
    try:
        if not data or not (root / generate.MANIFEST).is_file() or effective_state(data) != 'approved':
            return []
        return [{'path': c['path'], 'unit': c['unit']} for c in revision.to_decide(root, Spec(data))]
    except (KeyError, TypeError, SyntaxError):
        return []


def approvals_needed(root, following=None):
    """What the user can allow now: [{'action', 'text', 'content'}]. ``following``: the next stage, if known."""
    root, found = Path(root), []
    folder = root / calibration.REQUESTS
    for path in sorted(folder.glob('*.json')) if folder.is_dir() else ():
        data = read_json(path)
        if not approved(root, 'calibration', data):
            sweep = isinstance(data, dict) and calibration.is_sweep(data)
            found.append({'action': 'calibration', 'request': path.relative_to(root).as_posix(),
                          'text': f'Parameter sweep {path.stem}' if sweep else
                          f'Calibration request {path.name}', 'content': data,
                          'notes': _notes(root, data)})
    for result in calibration.results_to_accept(root):
        found.append({'action': 'calibration_result', 'text': 'Accept the steady state that the program '
                      'has calculated', 'content': result['content'], 'values': result['values'],
                      'notes': [f['message'] for f in result['checks']]})
    data = read_json(root / SPEC)
    try:
        if data and effective_state(data) == 'approved' and generate.code_files(root) and \
                not generate.unfinished(root):
            modules = validation.imported_modules(root, Spec(data))
            if not approved(root, 'first_run', modules):
                found.append({'action': 'first_run', 'text': 'Run the generated code. It uses these '
                              f'Python modules: {", ".join(modules)}', 'content': modules})
            elif (following or _present(root)[3]) == 'run_analyse':
                size = Toolbox(root).run_size()
                if size['to_allow']:
                    found.append({'action': 'large_run', 'content': size['content'], 'text':
                                  f'Run all scenarios: {size["runs"]} runs, about {size["seconds"] / 60:.0f} minutes',
                                  'notes': [f'The results need about {size["bytes"] / 1e9:.1f} GB on the disk']
                                  if size['bytes'] else []})
    except SyntaxError:
        pass
    return found


def _notes(root, request):
    """What the user should know before allowing a calibration request."""
    try:
        findings = calibration.check_request(root, request)
        if calibration.is_sweep(request) and not blocking(findings):
            return Toolbox(root).sweep_plan(request)['notes']
        return [f['message'] for f in findings if f['code'] == 'CA-10']
    except ProjectError:
        return []


def allow(root, action, content, person):
    """The user allows one of the actions of ``approvals_needed`` or a large run."""
    if action not in ('calibration', 'calibration_result', 'first_run', 'large_run', 'replace_function', 'missing_file'):
        raise ProjectError('BAD_INPUT', f'There is no approval of the kind {action}')
    record_approval(root, action, content, person)


def consent(root, person):
    """The user agrees that the document is sent to Claude."""
    record_approval(root, 'consent', documents.sources(root), person)
    _update(root, consent={'document_sent_to_claude': True, 'given_at': now()})


def set_options(root, budget=None, model=None):
    if budget is not None:
        if not isinstance(budget, (int, float)) or not 0 < budget <= 10000:
            raise ProjectError('BAD_INPUT', 'The budget must be a positive amount in USD')
        state = load(root)
        _update(root, budget={**state.get('budget', {}), 'limit_usd': float(budget)})
    if model is not None:
        if model not in [m['id'] for m in MODELS['choices']]:
            raise ProjectError('BAD_INPUT', f'Unknown Claude model: {model}')
        progress = _progress(root)
        progress['model'] = model
        write_json(Path(root) / PROGRESS, progress)


def consent_given(root):
    """Consent holds for the files that the user knew; a new document needs a new one."""
    return bool(load(root).get('consent', {}).get('document_sent_to_claude')) and \
        any(documents.sources(root).items() <= entry['content'].items() for entry in
            (read_json(Path(root) / APPROVALS) or {}).get('consent', {}).values())


def remove_files(root, paths):
    """Leave files of the document out. A stage that did not use them stays valid."""
    valid = {'intake'} & set(finished(root))
    again = documents.remove(root, paths, bool(valid))
    if valid and not again:
        still_valid(root, valid)


def restore_files(root, paths):
    valid = {'intake'} & set(finished(root))
    if documents.restore(root, paths) and valid:
        still_valid(root, valid)


# ----------------------------------------------------------------------
# handovers
# ----------------------------------------------------------------------

def _snapshot(root):
    """{path: hash} of the files that agents may write."""
    root, found = Path(root), {}
    for folder in ('docs', 'agents', 'spaces', 'tests', 'analisys', 'calibration',
                   'results/reports', 'results/verification'):
        for path in (root / folder).rglob('*'):
            if path.is_file() and '__pycache__' not in path.parts:
                found[path.relative_to(root).as_posix()] = digest(path.read_bytes())
    return found


def complete_handover(root, job):
    """Add what the program knows: identity of the job and hashes. Returns findings."""
    path = Path(root) / HANDOFF / f'{job["job"]}.json'
    try:
        data = read_json(path)
    except ValueError as error:
        return [finding('ST-01', 'blocking', f'The handover is not valid JSON: {error}')]
    if not isinstance(data, dict):
        return [finding('ST-01', 'blocking', f'The handover {HANDOFF}/{job["job"]}.json is missing')]
    after = _snapshot(root)
    data.update(schema_version='1.0', job=job['job'], stage=job['stage'], role=job['role'],
                attempt=job['attempt'], inputs=job['inputs'],
                outputs=[{'path': p, 'sha256': h} for p, h in sorted(after.items())
                         if job['before'].get(p) != h])
    findings = schema_findings('handoff', data)
    if not findings:
        write_json(path, data)
    return findings


def current_job(root):
    pending = _progress(root)['pending']
    return read_json(Path(root) / JOBS / f'{pending["job"]}.json') if pending else None


def handover_problem(root):
    """For the hook at the end of an agent: what is still missing, or None."""
    job = current_job(root)
    if not job:
        return None
    findings = complete_handover(root, job)
    if findings:
        return (f'Write {HANDOFF}/{job["job"]}.json before you stop. Problems: '
                + '; '.join(f['message'] for f in findings[:5]))
    return None


def _failed_handover(root, job, message):
    """Written by the program when an agent could not write its own."""
    write_json(Path(root) / HANDOFF / f'{job["job"]}.json', {
        'result': 'failed', 'summary': message, 'findings': [
            finding('JOB-01', 'blocking', message)], 'next': {'to': 'user'},
        'remaining_items': job['items']})
    complete_handover(root, job)


# ----------------------------------------------------------------------
# ways to do a job
# ----------------------------------------------------------------------

class Pause(Exception):
    """The stage waits: for the user, or for the user's Claude Code session."""

    def __init__(self, message, findings=(), state='needs_user'):
        super().__init__(message)
        self.findings, self.state = list(findings), state


class Worker:
    """Runs a job in a process of claude_worker.py and passes its events on."""
    mode = 'studio'

    def __init__(self, extra=()):
        self.extra, self.process = list(extra), None

    def run(self, context, job):
        command = [sys.executable, '-m', 'ecosim_studio.claude_worker', '--project',
                   str(context.root), '--job', job['job'], *self.extra]
        self.process = subprocess.Popen(command, cwd=str(HERE.parent), stdout=subprocess.PIPE,
                                        text=True, encoding='utf-8')
        result, cost, last = {}, 0, None
        try:
            for line in self.process.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get('kind') == 'result':
                    result = event
                cost = event.get('cost_usd') or cost  # estimates, and at the end the sum of the SDK
                context.tell(event.get('text', ''), kind=event.get('kind', 'progress'),
                             job=job['job'], cost_usd=event.get('cost_usd'), group=job['group'])
                if event.get('kind') == 'file' and job['items'] and job['stage'] == 'generate_code':
                    done = self._written(context.root, job)
                    if done != last:
                        last = done
                        context.tell('', kind='count', done=done, of=len(job['items']), group=job['group'])
            self.process.wait()
            self.process = None
        finally:
            context.spend(cost)  # also if the job was cancelled or the process died
            context.tell('', kind='spent',
                         spent_usd=load(context.root)['budget']['estimated_spent_usd'])
        problem = result.get('error') or (None if result else
                                          'The Claude agent ended without an answer')
        if problem:
            raise JobFailed(problem, result.get('reason', 'failed'))

    @staticmethod
    def _written(root, job):
        """How many functions of a job exist now, for the progress panel."""
        left = set(generate.unfinished(root))
        try:
            left |= set(revision.unwritten(root, require_approved(root)))
        except (ProjectError, SyntaxError):
            pass
        return sum(i not in left for i in job['items'])

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=6)
            except subprocess.TimeoutExpired:
                self.process.kill()


class ClaudeCode:
    """The user's own Claude Code session does the job between two calls."""
    mode = 'claude_code'

    def run(self, context, job):
        raise Pause(f'Give this task to the subagent {job["role"]}. When it has finished, run the '
                    f'same command again.\n\n{job["prompt"]}', state='running')

    def stop(self):
        pass


class NoClaude:
    """Only the program: stages stop where an agent would have to work."""
    mode = 'studio'

    def run(self, context, job):
        raise Pause('This step needs a Claude agent, or your own work on the files: '
                    + (', '.join(job['items'][:20]) or LABELS[job['stage']]), job['findings'])

    def stop(self):
        pass


class JobFailed(Exception):
    def __init__(self, message, reason='failed'):
        super().__init__(message)
        self.reason = reason


# ----------------------------------------------------------------------
# running a stage
# ----------------------------------------------------------------------

class Context:
    """One call of a stage: files, events, attempts, jobs."""

    def __init__(self, root, stage, agent, run_id, echo):
        self.root, self.stage, self.agent, self.echo = Path(root), stage, agent, echo
        self.log = self.root / LOG / f'{run_id}.jsonl'
        self.count = 0

    def tell(self, text, kind='progress', **more):
        self.count += 1
        event = {'n': self.count, 'time': now(), 'stage': self.stage, 'kind': kind, 'text': text,
                 **{k: v for k, v in more.items() if v is not None}}
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log, 'a', encoding='utf-8') as file:
            file.write(json.dumps(event, ensure_ascii=False) + '\n')
        self.echo(event)

    def spend(self, amount):
        budget = load(self.root).get('budget', {})
        budget['estimated_spent_usd'] = round(budget.get('estimated_spent_usd', 0) + amount, 6)
        _update(self.root, budget=budget)

    def budget_left(self):
        budget = load(self.root).get('budget', {})
        return budget.get('limit_usd', DEFAULT_BUDGET) - budget.get('estimated_spent_usd', 0)

    # attempts ---------------------------------------------------------------

    def tried(self, findings):
        """Count one more attempt for each finding; the findings tried too often."""
        progress = _progress(self.root)
        counts = progress['attempts'].setdefault(self.stage, {})
        for f in findings:
            key = f'{f["code"]} {",".join(sorted(f["items"])) or f["message"][:80]}'
            counts[key] = counts.get(key, 0) + 1
            f['tries'] = counts[key]
        write_json(self.root / PROGRESS, progress)
        return [f for f in findings if f.pop('tries') >= ATTEMPTS]

    def attempt(self):
        counts = _progress(self.root)['attempts'].get(self.stage, {})
        return min(ATTEMPTS, 1 + max(counts.values(), default=0))

    # jobs -------------------------------------------------------------------

    def job(self, key, role, task, items=(), findings=(), stage=None):
        """Let an agent do a task; returns its handover."""
        pending = _progress(self.root)['pending']
        if pending and pending['key'] == key and pending['stage'] == self.stage:
            job = current_job(self.root)  # done meanwhile in Claude Code
            problem = handover_problem(self.root)
            if problem:
                raise Pause(f'The subagent {role} has not finished. {problem}', state='running')
        else:
            job = self._new_job(key, role, task, list(items), list(findings), stage or self.stage)
            if self.agent.mode == 'studio' and isinstance(self.agent, Worker):
                if not consent_given(self.root):
                    self._forget()
                    raise ProjectError('NO_CONSENT', 'Before a Claude agent starts you must agree '
                                       'that the document is sent to Claude')
                if job['budget_usd'] <= 0:
                    self._forget()
                    raise ProjectError('BUDGET', 'The budget of this project is used up. Raise it to '
                                       'continue; everything finished is kept')
            self.tell(f'{role.replace("-", " ").capitalize()} starts', job=job['job'])
            try:
                self.agent.run(self, job)
            except JobFailed as error:
                _failed_handover(self.root, job, str(error))
                self._forget()
                raise
            except Pause as pause:
                if pause.state != 'running':
                    self._forget()
                raise
            problem = handover_problem(self.root)
            if problem:
                _failed_handover(self.root, job, 'The Claude agent ended without a valid handover')
                self._forget()
                raise JobFailed(f'The Claude agent ended without a valid handover. {problem}')
        self._forget()
        handover = read_json(self.root / HANDOFF / f'{job["job"]}.json')
        self.tell(handover['summary'], kind='summary', job=job['job'])
        return handover

    def _forget(self):
        progress = _progress(self.root)
        progress['pending'] = None
        write_json(self.root / PROGRESS, progress)

    def _new_job(self, key, role, task, items, findings, stage):
        moment = dt.datetime.now()
        while (self.root / JOBS / f'{(name := moment.strftime("%Y%m%d_%H%M%S_") + stage)}.json').exists():
            moment += dt.timedelta(seconds=1)
        progress = _progress(self.root)
        job = {'job': name, 'stage': stage, 'role': role, 'group': key, 'attempt': self.attempt(), 'items': items,
               'findings': findings, 'inputs': {k: v for k, v in inputs(self.root, stage).items()},
               'before': _snapshot(self.root), 'budget_usd': round(self.budget_left(), 4),
               'model': progress.get('model') or MODELS['default']}
        parts = [f'Job {name}. Stage: {LABELS[stage]}. Task: {task}']
        if items:
            parts.append('Items of this job, in this order:\n' + '\n'.join(f'- {i}' for i in items))
        if findings:
            parts.append('Findings of the checks. Find the cause of each and correct it:\n' + '\n'.join(
                f'- {f["code"]}: {f["message"]}' + (f' [{", ".join(f["items"])}]' if f['items'] else '')
                + (f' ({f["technical"][:400]})' if f.get('technical') else '') for f in findings[:40]))
        if stage in FORMATS:
            parts.append('File formats (JSON Schema), to read before you write:\n' + '\n'.join(
                f'- {HERE / "schemas" / name}.schema.json' for name in (*FORMATS[stage], 'common')))
        parts.append(f'At the end write {HANDOFF}/{name}.json with: result ("done", "needs_user" or '
                     '"failed"), summary, completed_items, remaining_items, findings, issues_raised, '
                     'next ({"to": ...}). The program adds the hashes and the other fields.')
        if stage == 'generate_code' and not findings:  # the others are not affected (GEN-06)
            job['finished'] = {p: [n for n in names if f'{p}: {n}' not in items]
                               for p, names in generate.written_units(self.root).items()}
        job['prompt'] = '\n\n'.join(parts)
        write_json(self.root / JOBS / f'{name}.json', job)
        progress['pending'] = {'stage': self.stage, 'key': key, 'job': name}
        write_json(self.root / PROGRESS, progress)
        (self.root / HANDOFF).mkdir(parents=True, exist_ok=True)
        _update(self.root, self.stage, job=name)
        return job

    def repair(self, key, role, task, check, items=lambda: [], findings=None):
        """Job, check, and again with the findings, at most three times for each."""
        for _ in range(ROUNDS):
            handover = self.job(key, role, task, items(), findings or [])
            if handover['result'] == 'failed':
                raise JobFailed(handover['summary'])
            findings = blocking(check())
            if handover['result'] == 'needs_user':
                raise Pause(handover['summary'], handover.get('findings') or findings)
            if not findings:
                return handover
            for f in findings:
                self.tell(f['message'], kind='finding')
            hopeless = self.tried(findings)
            if hopeless:
                raise Pause(f'Three attempts did not correct this: {hopeless[0]["message"]}. You can '
                            'change the specification, edit the files yourself, or allow three more '
                            'attempts', findings)
        raise Pause('Nine rounds of correction were not enough. Please look at the findings', findings)


@contextlib.contextmanager
def _alone(root):
    """For a moment, no other program can take the project (a lock of the operating system)."""
    path = Path(root) / STATE / 'lock.guard'
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a+b') as guard:
        if os.name == 'nt':
            import msvcrt
            guard.seek(0)
            msvcrt.locking(guard.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                guard.seek(0)
                msvcrt.locking(guard.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(guard, fcntl.LOCK_EX)  # ends when the file is closed
            yield


def _take_lock(root, agent, run_id, stage):
    """Only one program works in a project; of two that start together, one is refused."""
    with _alone(root):
        lock = lock_of(root)
        if lock and not (lock['mode'] == agent.mode == 'claude_code'):
            raise ProjectError('BUSY', f'Work is already going on in this project ('
                               f'{lock["mode"].replace("_", " ")}, since {lock["since"]})')
        write_json(root / LOCK, {'mode': agent.mode, 'pid': os.getpid(), 'since': now(),
                                 'run': run_id, 'stage': stage})


def start_problem(root, stage):
    """Why a stage cannot start now, or None."""
    state = status(root)
    if stage not in STAGES:
        return f'There is no stage {stage}'
    for entry in state['stages'][:STAGES.index(stage)]:
        if entry['state'] != 'done':
            return (f'"{LABELS[stage]}" needs "{LABELS[entry["stage"]]}" first (state: '
                    f'{entry["state"].replace("_", " ")})')
    return None


def run_stage(root, stage, agent=None, run_id=None, echo=lambda event: None, more_attempts=False):
    """Do one stage; returns its final state. Never starts the next one."""
    root, agent = Path(root), agent or NoClaude()
    problem = start_problem(root, stage)
    if problem:
        raise ProjectError('NOT_READY', problem)
    run_id = run_id or f'{stage}_{dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")}'
    _take_lock(root, agent, run_id, stage)
    context = Context(root, stage, agent, run_id, echo)
    progress = _progress(root)
    if more_attempts:
        progress['attempts'].pop(stage, None)
        write_json(root / PROGRESS, progress)
    if progress['pending'] and agent.mode == 'studio':
        context._forget()  # left over from an interrupted job
    _update(root, stage, state='running', stale_items=None, finished_at=None)
    context.tell(LABELS[stage], kind='start')
    state, message, findings = 'failed', '', []
    try:
        message, findings = HANDLERS[stage](context) or ('', [])
        state = 'done'
    except Pause as pause:
        state, message, findings = pause.state, str(pause), pause.findings
    except (ProjectError, JobFailed) as error:
        needs = getattr(error, 'code', '') in ('APPROVAL_REQUIRED', 'NO_CONSENT', 'BUDGET',
                                               'MAIN_FILE', 'NOT_SOLVED', 'NO_PDF', 'NO_PANDOC') or \
            getattr(error, 'reason', '') == 'budget'
        state, message = 'needs_user' if needs else 'failed', str(error)
        findings = getattr(error, 'findings', [])
        if stage == 'generate_code':
            message += _how_far(root)
    except (KeyboardInterrupt, SystemExit):
        agent.stop()
        state, message = 'cancelled', 'Cancelled. What was finished is kept'
    except Exception as error:
        import traceback
        message = f'The program failed: {type(error).__name__}: {error}'
        findings = [finding('JOB-02', 'blocking', message, technical=traceback.format_exc()[-2000:])]
    finally:
        done = {'inputs_hash': inputs(root, stage), 'finished_at': now()} if state == 'done' else {}
        _update(root, stage, state=state, **done)
        progress = _progress(root)
        progress['stages'][stage] = {'message': message, 'findings': findings, 'run': run_id}
        if state == 'done':
            progress['attempts'].pop(stage, None)
        write_json(root / PROGRESS, progress)
        if state != 'running':
            (root / LOCK).unlink(missing_ok=True)
        context.tell(message or LABELS[stage], kind='end', state=state)
    return state


def _how_far(root):
    """What the user keeps when the generation of code stops."""
    left = len(generate.unfinished(root))
    done = sum(len(names) for names in generate.written_units(root).values())
    return f'. {done} functions are written and kept; {left} are still to be written' if left else ''


def mark_cancelled(root, stage):
    """After the process of a stage was stopped from outside."""
    if next(s for s in load(root)['stages'] if s['stage'] == stage)['state'] == 'running':
        _update(root, stage, state='cancelled')
    (Path(root) / LOCK).unlink(missing_ok=True)


def release(root):
    """Take the project over from a Claude Code session that is no longer working."""
    lock = lock_of(root)
    if lock and lock['mode'] == 'studio':
        raise ProjectError('BUSY', 'The application is still working; cancel the job first')
    progress = _progress(root)
    progress['pending'] = None
    write_json(Path(root) / PROGRESS, progress)
    if lock:
        mark_cancelled(root, lock['stage'])


# ----------------------------------------------------------------------
# the stages
# ----------------------------------------------------------------------

def _without_document(root):
    """A specification written by hand needs no document (SPEC-07)."""
    data = read_json(Path(root) / SPEC)
    return data is not None and not data['metadata']['documents'] and not documents.sources(root)


def _is_missing(f):
    """A lost part of the document, which the user may allow."""
    return f['code'] in ('IN-01', 'IN-10') and f['severity'] == 'blocking'


def _intake(context):
    root = context.root
    if _without_document(root):
        return 'This model has no document; the specification was written directly', []
    found = documents.write_scan(root)
    pages = found.get('pdf', {}).get('pages', [])
    if found['equations'] or not pages and 'code' not in found:
        context.tell(f'Files read: {len(found["read_files"])}; displayed equations: '
                     f'{len(found["equations"])}')
    if 'code' in found:
        context.tell(f'Functions in the code: {len(found["code"]["functions"])}')
    if pages:
        context.tell(f'Pages of the PDF: {len(pages)}, of these scanned: '
                     f'{sum(p["scanned"] for p in pages)}; numbered equations found: '
                     f'{sum(len(p["equation_numbers"]) for p in pages)}')
    missing = [f for f in documents.file_findings(found) if _is_missing(f)
               and not approved(root, 'missing_file', f['message'])]
    if missing:
        raise Pause('A part of the document is missing. Add the file, or allow to continue without '
                    'it', missing)
    if 'converted' in found:
        context.tell(f'The document was converted; formulas found: {found["converted"]["formulas_converted"]}')

    def check():
        findings = documents.check_inventory(root)
        return [f for f in findings if not (_is_missing(f) and
                                            approved(root, 'missing_file', f['message']))]
    images = f'images of the {len(pages)} pages are in {pdf.PAGES}/ as 1.png to {len(pages)}.png'
    if 'code' in found:
        task = code_source.task(found)
    elif found['main'].endswith('.pdf'):
        task = (f'Build the inventory of the PDF {found["main"]}; the {images}. The program has listed '
                f'scanned pages, columns and printed equation numbers in {documents.SCAN}')
    else:
        task = (f'Build the inventory of {found["main"]}. The program has listed files, macros and '
                f'displayed equations with their lines in {documents.SCAN}')
        if documents.format_of(found['main']) == 'markdown':
            task += ('. The document is Markdown with LaTeX equations: in each location "format" is "markdown"')
        if 'converted' in found:
            facts = found['converted']
            task += (f'. The document was converted to LaTeX: read {facts["path"]}. In each location "document" '
                     f'is {found["main"]}, "format" is "{facts["format"]}" and "file" is {facts["path"]}. Formulas '
                     f'in the original: {facts["formulas_in_document"]}, converted: {facts["formulas_converted"]}')
        if pages:
            task += (f'. The PDF {found["pdf"]["path"]} is a version of the same document; the {images}. '
                     'Compare the two and list each difference')
    context.repair('read', 'document-reader', task, check)
    return 'The inventory is complete', [f for f in check() if f['severity'] != 'blocking']


def _formalize(context):
    root = context.root
    if _without_document(root):
        return 'The specification was written directly', []

    def check():
        try:
            data = specification.load(root)
        except ProjectError as error:
            return [finding('ST-01', 'blocking', str(error))]
        findings = [f for f in specification.check(data) if f['code'] in ('ST-01', 'ST-02')]
        if findings:
            return findings
        noted = {i for issue in data['issues'] for i in issue['items']}
        for part in ('agents', 'variables', 'equations', 'markets', 'transactions', 'phases'):
            for item in data[part]:
                if item['provenance']['status'] == 'inferred' and item['id'] not in noted:
                    findings.append(finding('CS-21', 'blocking', f'{item["id"]} is not in the '
                                            'document, but no question tells the user about it',
                                            [item['id']]))
        findings += documents.check_questions(read_json(root / INVENTORY) or {'differences': []},
                                              data['issues'])
        findings += documents.check_places(root, data)
        if code_source.facts(root):
            findings += code_source.check_specification(root, data)
        have = documents.sources(root)
        if {d['path']: d['sha256'] for d in data['metadata']['documents']}.items() - have.items():
            findings.append(finding('ST-01', 'blocking', 'metadata.documents does not name the '
                                    'files of docs/source with their hashes. They are: '
                                    + ', '.join(f'{p} {h}' for p, h in have.items())))
        return findings
    context.repair('formalize', 'document-reader', 'Turn the inventory into the draft '
                   'specification docs/model_spec.json. Hashes of the documents: '
                   + ', '.join(f'{p} {h}' for p, h in documents.sources(root).items()), check)
    return 'The draft of the specification is complete', []


def _check(context):
    root = context.root
    decided = _to_work_in(root, specification.load(root))
    if decided:
        def check():
            return [f for f in specification.check(specification.load(root))
                    if f['severity'] == 'blocking' and f['code'] in ('ST-01', 'ST-02', 'CS-19')]
        context.repair('apply', 'document-reader', 'Work the user\'s decisions on these questions '
                       'into the specification. Give changed items the status "decided" and the name '
                       'of the question. Change nothing else', check, lambda: decided)
        progress = _progress(root)
        progress['applied'] += decided
        write_json(root / PROGRESS, progress)
    data = specification.load(root)
    findings, changed = blocking(specification.check(data)), changed_since_check(root, data)
    task = 'Check the specification for errors in the economics, and write a question for each'
    if changed:
        task = ('The specification was checked before. Check only the items of this job, which are new or '
                'changed, and what depends on them. Write a question for each error')
    # answers that keep the specification as it was checked need no second review
    if changed or findings or not decided or not (root / CHECKED).is_file():
        handover = context.job('review', 'model-reviewer', task, changed, findings)
        if handover['result'] == 'failed':
            raise JobFailed(handover['summary'])
    data = specification.load(root)
    write_json(root / CHECKED, data)
    problems = blocking(specification.check(data))
    still_open = [i for i in data['issues'] if i['blocking'] and i['status'] == 'open']
    if still_open or problems:
        raise Pause(('One question' if len(still_open) == 1 else f'{len(still_open)} questions')
                    + ' must be answered' if still_open else
                    'The automatic checks found errors', problems)
    optional = sum(i['status'] == 'open' for i in data['issues'])
    return ('No open question' if not optional else
            f'No question must be answered. Still open: {optional}; without an answer the '
            'specification stays as it is'), [f for f in specification.check(data) if f['severity'] != 'blocking']


def changed_since_check(root, data):
    """Items to look at again; [] if the specification was never checked as a whole."""
    old = read_json(Path(root) / CHECKED)
    if not old:
        return []
    before = Spec(_spec_without_settling(old) | {'issues': []}).items()
    items = Spec(_spec_without_settling(data) | {'issues': []}).items()
    return ([k for k, v in items.items() if before.get(k) != v]
            + [f'{k} (removed)' for k in before if k not in items])


def _approve(context):
    data = specification.load(context.root)
    if effective_state(data) == 'approved':
        return f'Approved by {data["approval"]["approved_by"]}', []
    raise Pause('Please read the specification and approve it', specification.approval_obstacles(data))


def approve(root, person, seen_hash):
    """The user's approval; also sets the state of the stage."""
    problem = start_problem(root, 'approve')
    if problem:
        raise ProjectError('NOT_READY', problem)
    if lock_of(root):
        raise ProjectError('BUSY', 'Wait until the current work has ended')
    last = read_json(Path(root) / specification.APPROVED_COPY)
    if last:
        generate.describe_old_tests(root, Spec(last))
    specification.approve(root, person, seen_hash)
    return run_stage(root, 'approve')


def _generate_config(context):
    from . import values
    changed = values.drift(context.root)
    if changed:
        raise Pause('Model files were changed outside EcoSimStudio. Choose for each entry which version '
                    'is right', [finding('ST-03', 'blocking', c['text']) for c in changed])
    written, missing = generate.write_configuration(context.root)
    findings = [f for f in validation.check_configuration(context.root)
                if not set(f['items']) & set(missing)]
    if blocking(findings):
        raise Pause('The configuration does not agree with the specification', findings)
    context.tell(f'Written: {", ".join(written) or "nothing new"}')
    return ('Values still to be calibrated: ' + ', '.join(missing) if missing else
            'The configuration is complete'), findings


FORMATS = {'intake': ('document-inventory',), 'formalize': ('model-spec', 'document-inventory'),
           'check': ('model-spec',), 'calibrate': ('calibration', 'model-spec')}

GROUPS = (('equations', 'agents/equations/', 'Write the functions of the equations'),
          ('agents', 'agents/', 'Write the behavior of the economic agents'),
          ('markets', 'spaces/', 'Write what is special in the markets'))


def _generate_code(context):
    root = context.root
    spec = require_approved(root)
    result = generate.write_skeleton(root)
    warnings, own = result['findings'], []
    box = Toolbox(root)
    revision.prepare(root, spec)
    for name, prefix, task in GROUPS:
        def items():
            return unwritten() + of_group(generate.to_adapt(root, spec))

        def of_group(units):
            return [u for u in units if (path := u.removeprefix(f'{revision.PROPOSALS}/'))
                    .startswith(prefix)
                    and (name == 'equations' or not path.startswith('agents/equations/'))]

        def unwritten():
            return of_group(generate.unfinished(root) + revision.unwritten(root, spec))

        def check():
            findings = [finding('ST-05', 'blocking', f'Not written yet: {u}', [_item(u)])
                        for u in unwritten()]
            findings += [f for f in validation.check_code(root, spec)
                         if 'not written yet' not in f['message']
                         and (name == 'markets' or f.get('technical', '').startswith(prefix)
                              or set(f['items']) & set(spec.equations))]
            if not blocking(findings):
                try:
                    findings += box.run_tests(None if name == 'markets' else list(spec.equations)
                                              if name == 'equations' else None)['findings']
                except ProjectError as error:
                    findings += error.findings or [finding('UN-07', 'blocking', str(error))]
            findings, about_own = _own_versions(findings, revision.kept_equations(root, spec))
            own[:] = [{**f, 'severity': 'warning', 'message': f'Your own version is kept. {f["message"]}'}
                      for f in about_own]
            return findings
        context.tell(f'{name.capitalize()}: {len(items())} to write', group=name)
        pending = _progress(root)['pending']
        findings = [] if pending and pending['key'] == name else check()
        if pending and pending['key'] == name or blocking(findings) or items():
            real = [f for f in blocking(findings) if not f['message'].startswith('Not written yet')]
            adapt = of_group(generate.to_adapt(root, spec))
            reasons = _reasons(root, spec, prefix)
            context.repair(name, 'code-generator', task + reasons, check, items, real)
            # what the agent looked at and left as it is fits the changed items
            generate.record_use(root, spec, set(adapt) & set(of_group(generate.to_adapt(root, spec))))
            revision.settle(root, spec)
        waiting = [c for c in revision.to_decide(root, spec) if of_group([c['path']])]
        if waiting:
            raise Pause('You have changed ' + ('a function' if len(waiting) == 1 else
                        f'{len(waiting)} functions') + ' that the new specification changes too. '
                        'Compare the versions and choose', [finding(
                            'GEN-05', 'blocking', f'{c["unit"]} in {c["path"]}: '
                            + ('the specification no longer has this part' if c['removed'] else
                               'your version, or the new one?'), c['items']) for c in waiting])
        generate.save_manifest(root, spec)
    guard.keep_edits(root, spec)
    return 'The code is complete and its tests pass', warnings + own


def _own_versions(findings, equations):
    """(other findings, blocking findings that concern only functions of the user)."""
    about = [f for f in blocking(findings) if f['items'] and set(f['items']) <= equations]
    return [f for f in findings if f not in about], about


def _reasons(root, spec, prefix):
    """For functions that exist: which items have changed."""
    lines = [f'- {u["name"]}: {", ".join(u["items"])}' for path, u, removed in
             generate.changed_units(root, spec) if path.startswith(prefix) and not removed]
    if not lines:
        return ''
    return ('. Some functions exist already, but items that they use have changed. Adapt only what '
            'follows from the change; leave a function as it is if nothing follows. A path in '
            f'{revision.PROPOSALS}/ is a new version of a function that the user has edited: write it '
            'there, never into the model. Changed items:\n' + '\n'.join(lines))


def _item(unit):
    """'agents/firm.py: Firm.production' -> 'firm.production'."""
    path, _, name = unit.partition(': ')
    return f'{Path(path).stem}.{name.split(".")[-1]}' if name else unit.split(' ')[0]


def _calibrate(context):
    root = context.root
    spec = require_approved(root)
    done = {read_json(p).get('request_hash') for p in (root / calibration.REPORTS).glob('*.json')
            if read_json(p)['result'] != 'not_solved' and 'sweep_results' not in read_json(p)}

    def open_requests():
        found = []
        for path in sorted((root / calibration.REQUESTS).glob('*.json')):
            if digest(read_json(path)) not in done and not calibration.is_sweep(read_json(path)):
                found.append(path.relative_to(root).as_posix())
        return found
    missing = calibration.missing_values(root, spec)
    if missing and not open_requests():
        def check():
            if not open_requests():
                return [finding('CA-06', 'blocking', 'There is no calibration request yet', missing)]
            return [f for r in open_requests()
                    for f in calibration.check_request(root, read_json(root / r), spec)]
        context.repair('request', 'calibrator', 'Prepare a calibration request for these variables, '
                       f'with a source for each value. spec_hash: '
                       f'{specification.content_hash(spec.data)}', check, lambda: missing)
    reports = []
    for request in open_requests():
        path, report = calibration.run(root, request)
        context.tell(f'{len(report["values"])} values assigned; report: {path}')
        if report['result'] == 'not_solved':
            raise Pause(f'The values of {request} cannot be used', report['checks'])
        reports += report['checks']
    if calibration.results_to_accept(root):
        raise ProjectError('APPROVAL_REQUIRED', 'Look at the calculated steady state and accept it, or '
                           'change the request')
    missing = calibration.missing_values(root, spec)
    if missing:
        raise Pause('These variables still have no value: ' + ', '.join(missing))
    findings = [] if done or reports else calibration.initial_balance(spec)
    if blocking(findings):
        raise Pause('The initial balance sheet does not balance', findings)
    return ('Every variable has a value', reports + findings)


def _verify(context):
    root = context.root
    box = Toolbox(root)
    holder, spec = {}, require_approved(root)

    def check():
        path, report = checks.verify(box, context.tell)
        holder.update(report=report, path=path)
        return [f for g in report['groups'] for f in g.get('findings', [])]
    pending = _progress(root)['pending']
    key = pending['key'] if pending else None

    def stop_for_own(findings):
        """Claude never corrects a function of the user."""
        _, about = _own_versions(findings, revision.kept_equations(root, spec, all_own=True))
        if about:
            raise Pause('A function that you wrote or changed does not agree with its equation. Correct '
                        'the function, or change the equation in the specification', about)
    outdated = generate.outdated_tests(root, spec)
    if key == 'tests' or outdated and key is None:
        handover = context.job('tests', 'verifier', 'These tests describe an equation or a phase that '
                               'has changed since they were written. Calculate their values again from '
                               'the present specification, and correct the tests', outdated)
        if handover['result'] == 'failed':
            raise JobFailed(handover['summary'])
        # what the verifier looked at and left as it is fits the present specification
        generate.record_use(root, spec, set(generate.outdated_tests(root, spec)))
    if key != 'read':
        findings = [] if key == 'repair' else check()
        stop_for_own(findings)
        if key == 'repair' or blocking(findings):
            context.repair('repair', 'code-generator', 'Correct the model code', check,
                           findings=blocking(findings))
    handover = {'findings': []}
    try:
        handover = context.job('read', 'verifier', 'The automatic checks have passed; report: '
                               f'{checks.LATEST}. Read each function next to its equation once, and add '
                               'tests for cases that have none')
    except Pause as pause:
        if not isinstance(context.agent, NoClaude):
            raise pause
    if handover.get('result') == 'failed':
        raise JobFailed(handover['summary'])
    reported = blocking(handover.get('findings') or [])
    findings = check()
    if reported or blocking(findings):
        context.repair('repair', 'code-generator', 'Correct the model code', check,
                       findings=reported + blocking(findings))
        findings = [f for g in holder['report']['groups'] for f in g.get('findings', [])]
    return f'The model passed all checks; report: {holder["path"]}', findings


def _run_analyse(context):
    root = context.root
    box = Toolbox(root)
    pending = _progress(root)['pending']
    if not pending:
        started = box.start_run(None, purpose='analyse')
        execution = started['execution']
        context.tell(f'All scenarios are running; about {started["estimated_seconds"]} seconds')
        try:
            state = box.wait(execution)
        except (KeyboardInterrupt, SystemExit):
            box.cancel_run(execution)
            raise
        if state != 'done':
            problem = box.get_run_status(execution)['findings']
            raise Pause('The run did not finish', problem)
        findings = box.check_accounting(execution)['findings']
        if blocking(findings):
            raise Pause('The accounts of the run do not close; results must not be used', findings)
        context.tell(f'Run {execution} is complete and its accounts close', execution=execution)
    else:
        execution = current_job(root)['items'][0]
    try:
        context.job('report', 'verifier', 'Compare the scenarios of this execution and write '
                    'results/reports/scenarios.md for the economist', [execution])
    except Pause as pause:
        if not isinstance(context.agent, NoClaude):
            raise pause
    return f'Results are in the execution {execution}', []


HANDLERS = {'intake': _intake, 'formalize': _formalize, 'check': _check, 'approve': _approve,
            'generate_config': _generate_config, 'generate_code': _generate_code,
            'calibrate': _calibrate, 'verify': _verify, 'run_analyse': _run_analyse}


def stop_on_signal():
    """A stage started by the application ends in order when it is cancelled."""
    def stop(number, frame):
        raise SystemExit(4)
    signal.signal(signal.SIGTERM, stop)


