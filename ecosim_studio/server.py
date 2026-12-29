"""HTTP server of EcoSimStudio: static web app + JSON API (standard library only).

Listens on 127.0.0.1 by default: the API reads and writes files of the
workspace and starts simulations, so it is meant for local use.
"""
import json
import mimetypes
import re
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__, codegen, migrate
from .projects import DISTRIBUTIONS, StudioError, Workspace, convert_var_dists, test_distribution
from .results import Executions

STATIC = Path(__file__).resolve().parent / 'static'
ROUTES = []


def route(method, pattern):
    regex = re.compile('^' + re.sub(r'<(\w+)>', r'(?P<\1>[^/]+)', pattern) + '$')

    def decorator(func):
        ROUTES.append((method, regex, func))
        return func
    return decorator


class Studio:
    def __init__(self, workspace_dir):
        self.workspace = Workspace(workspace_dir)
        self.executions = Executions(self.workspace)


# ----------------------------------------------------------------------
# projects
# ----------------------------------------------------------------------

@route('GET', '/api/projects')
def list_projects(studio, q, body):
    return {'workspace': str(studio.workspace.root),
            'projects': studio.workspace.list_projects()}


@route('POST', '/api/projects')
def create_project(studio, q, body):
    project = studio.workspace.create_project(
        body.get('name'), body.get('agent_type') or 'Agent',
        body.get('space_type') or 'Market')
    return project.info()


@route('POST', '/api/projects/import')
def import_project(studio, q, body):
    project = studio.workspace.import_project(
        body.get('path', ''), body.get('name') or None, body.get('mode', 'copy'))
    return project.info()


@route('GET', '/api/projects/<project>')
def project_info(studio, q, body, project):
    return studio.workspace.project(project).info()


@route('DELETE', '/api/projects/<project>')
def delete_project(studio, q, body, project):
    """Delete a workspace project's folder, or unregister a linked project.

    Body: {"executions": true} also deletes the project's executions (default).
    """
    if studio.executions.running(project):
        raise StudioError('Cancel the running executions of this project before deleting it')
    result = studio.workspace.delete_project(project)
    if body.get('executions', True):
        studio.workspace.delete_executions(project)
    result['deleted_executions'] = bool(body.get('executions', True))
    return result


@route('POST', '/api/projects/<project>/export')
def export_project(studio, q, body, project):
    path = studio.workspace.project(project).export(
        body.get('path', ''), body.get('name') or None, bool(body.get('include_outputs')))
    return {'path': path}


@route('DELETE', '/api/projects/<project>/link')
def remove_link(studio, q, body, project):
    studio.workspace.remove_link(project)
    return {'ok': True}


# ----------------------------------------------------------------------
# conversion of projects written for the former framework
# ----------------------------------------------------------------------

@route('GET', '/api/projects/<project>/migration')
def migration_plan(studio, q, body, project):
    return migrate.plan(studio.workspace.project(project).path)


@route('POST', '/api/projects/<project>/migration')
def migration_apply(studio, q, body, project):
    """Convert the project. Body: token of the plan, mentions (paths of texts)."""
    path = _idle_project(studio, project)
    try:
        result = migrate.apply(path, body.get('token'), body.get('mentions') or [])
    except migrate.MigrationError as error:
        raise StudioError(str(error))
    return {**result, 'import_error': migrate.check_imports(path)}


@route('POST', '/api/projects/<project>/migration/restore')
def migration_restore(studio, q, body, project):
    try:
        return migrate.restore(_idle_project(studio, project), body.get('backup', ''))
    except migrate.MigrationError as error:
        raise StudioError(str(error))


def _idle_project(studio, project):
    path = studio.workspace.project(project).path
    if studio.executions.running(project):
        raise StudioError('Wait for the running executions of this project, or cancel them')
    return path


# ----------------------------------------------------------------------
# model and scenarios
# ----------------------------------------------------------------------

@route('GET', '/api/projects/<project>/model')
def read_model(studio, q, body, project):
    return studio.workspace.project(project).read_model(q.get('file', 'model.json'))


@route('PUT', '/api/projects/<project>/model')
def save_model(studio, q, body, project):
    p = studio.workspace.project(project)
    path = p.save_model(body.get('file'), body.get('data'))
    return {'saved': path, **p.read_model(body.get('file'))}


@route('GET', '/api/projects/<project>/scenarios')
def read_scenarios(studio, q, body, project):
    return studio.workspace.project(project).read_scenarios(q.get('file', 'scenarios.json'))


@route('PUT', '/api/projects/<project>/scenarios')
def save_scenarios(studio, q, body, project):
    p = studio.workspace.project(project)
    path = p.save_scenarios(body.get('file'), body.get('data'))
    return {'saved': path, **p.read_scenarios(body.get('file'))}


@route('GET', '/api/distributions')
def list_distributions(studio, q, body):
    return {'distributions': DISTRIBUTIONS}


@route('POST', '/api/distribution')
def distribution_test(studio, q, body):
    return test_distribution(body.get('dist'))


@route('POST', '/api/distribution/convert')
def distribution_convert(studio, q, body):
    return convert_var_dists(body.get('data'))


# ----------------------------------------------------------------------
# code
# ----------------------------------------------------------------------

def _generated(studio, project, body):
    p = studio.workspace.project(project)
    model = p.read_model(body.get('model_file', 'model.json'))['data']
    scenarios = p.read_scenarios(body.get('scenarios_file', 'scenarios.json'))['data']
    return p, codegen.generate(model, scenarios)


@route('POST', '/api/projects/<project>/codegen')
def codegen_preview(studio, q, body, project):
    p, files = _generated(studio, project, body)
    existing = set(p.list_code())
    return {'files': [{'path': path, 'source': source, 'exists': path in existing}
                      for path, source in files.items()]}


@route('POST', '/api/projects/<project>/codegen/write')
def codegen_write(studio, q, body, project):
    p, files = _generated(studio, project, body)
    selected = body.get('paths')
    if selected:
        files = {k: v for k, v in files.items() if k in selected}
    target = body.get('target', 'skeleton')
    if target not in ('skeleton', 'project'):
        raise StudioError('target deve ser skeleton ou project')
    return codegen.write_files(p.path, files, target, bool(body.get('overwrite')))


@route('POST', '/api/projects/<project>/codegen/changes')
def codegen_changes(studio, q, body, project):
    """Files of agents/ and spaces/ that the saved model/scenarios would change."""
    p, files = _generated(studio, project, body)
    return {'files': codegen.pending_changes(p.path, files)}


@route('POST', '/api/projects/<project>/codegen/sync')
def codegen_sync(studio, q, body, project):
    """Rewrite the files the user accepted; remember the ones kept."""
    p, files = _generated(studio, project, body)
    try:
        return codegen.sync(p.path, files, body.get('rewrite') or [], body.get('keep') or [])
    except ValueError as error:
        raise StudioError(str(error))


@route('GET', '/api/projects/<project>/code')
def read_code(studio, q, body, project):
    p = studio.workspace.project(project)
    return {'path': q.get('path'), 'source': p.read_code(q.get('path', ''))}


# ----------------------------------------------------------------------
# executions and dashboard data
# ----------------------------------------------------------------------

@route('POST', '/api/projects/<project>/executions')
def start_execution(studio, q, body, project):
    p = studio.workspace.project(project)
    try:
        seed = int(body.get('seed', 42))
    except (TypeError, ValueError):
        raise StudioError('A semente deve ser um inteiro')
    problem = migrate.run_problem(p.path)
    if problem:
        raise StudioError(problem)
    exec_id = studio.executions.start(p, body.get('model_file', 'model.json'),
                                      body.get('scenarios_file', 'scenarios.json'),
                                      seed, body.get('label', ''))
    return studio.executions.status(project, exec_id)


@route('GET', '/api/projects/<project>/executions')
def list_executions(studio, q, body, project):
    studio.workspace.project(project)
    return {'executions': studio.executions.list(project)}


@route('GET', '/api/projects/<project>/executions/<exec_id>')
def execution_status(studio, q, body, project, exec_id):
    return studio.executions.status(project, exec_id)


@route('PATCH', '/api/projects/<project>/executions/<exec_id>')
def execution_label(studio, q, body, project, exec_id):
    studio.executions.label(project, exec_id, body.get('label', ''))
    return studio.executions.status(project, exec_id, log_lines=0)


@route('POST', '/api/projects/<project>/executions/<exec_id>/cancel')
def cancel_execution(studio, q, body, project, exec_id):
    studio.executions.cancel(project, exec_id)
    return studio.executions.status(project, exec_id)


@route('DELETE', '/api/projects/<project>/executions/<exec_id>')
def delete_execution(studio, q, body, project, exec_id):
    studio.executions.delete(project, exec_id)
    return {'ok': True}


@route('GET', '/api/projects/<project>/executions/<exec_id>/summary')
def execution_summary(studio, q, body, project, exec_id):
    return studio.executions.summary(project, exec_id)


@route('GET', '/api/projects/<project>/executions/<exec_id>/series')
def execution_series(studio, q, body, project, exec_id):
    variables = [v for v in q.get('vars', '').split(',') if v]
    return studio.executions.series(project, exec_id, q.get('observer'),
                                    q.get('stat', 'mean'), variables, q.get('scenario'))


@route('GET', '/api/projects/<project>/executions/<exec_id>/distribution')
def execution_distribution(studio, q, body, project, exec_id):
    return studio.executions.distribution(
        project, exec_id, q.get('observer'), q.get('var'), q.get('step'),
        q.get('scenario'), q.get('run'), q.get('bins', 25))


@route('GET', '/api/projects/<project>/executions/<exec_id>/csv')
def execution_csv(studio, q, body, project, exec_id):
    text = studio.executions.csv(project, exec_id, q.get('observer'),
                                 q.get('stat', 'mean'), q.get('raw') == '1')
    name = f"{project}_{exec_id}_{q.get('observer')}_{'raw' if q.get('raw') == '1' else q.get('stat', 'mean')}.csv"
    return ('text/csv; charset=utf-8', text.encode('utf-8'), name)


# ----------------------------------------------------------------------
# HTTP handler
# ----------------------------------------------------------------------

def make_handler(studio):
    class Handler(BaseHTTPRequestHandler):
        server_version = f'EcoSimStudio/{__version__}'

        def log_message(self, fmt, *args):
            if not self.path.startswith('/api/') or '/executions/' not in self.path:
                super().log_message(fmt, *args)

        def _send(self, status, content_type, payload, filename=None):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(payload)))
            self.send_header('Cache-Control', 'no-store')
            if filename:
                self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(payload)

        def _json(self, status, data):
            self._send(status, 'application/json; charset=utf-8',
                       json.dumps(data, ensure_ascii=False, allow_nan=False).encode('utf-8'))

        def _static(self, path):
            relative = 'index.html' if path in ('/', '/index.html') else path[len('/static/'):]
            target = (STATIC / unquote(relative)).resolve()
            if STATIC not in target.parents or not target.is_file():
                return self._json(404, {'error': 'Not found'})
            ctype = mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
            if ctype.startswith('text/') or ctype in ('application/javascript',):
                ctype += '; charset=utf-8'
            self._send(200, ctype, target.read_bytes())

        def _dispatch(self, method):
            url = urlparse(self.path)
            if method == 'GET' and not url.path.startswith('/api/'):
                if url.path == '/' or url.path.startswith('/static/'):
                    return self._static(url.path)
                return self._json(404, {'error': 'Not found'})
            query = {k: v[-1] for k, v in parse_qs(url.query).items()}
            body = {}
            if method != 'GET' and self.headers.get('Origin') not in (
                    None, f'http://{self.headers.get("Host")}'):
                # only the studio page itself may change files or start runs
                return self._json(403, {'error': 'Origin not allowed'})
            length = int(self.headers.get('Content-Length') or 0)
            if length:
                try:
                    body = json.loads(self.rfile.read(length).decode('utf-8'))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    return self._json(400, {'error': 'Invalid JSON body'})
            for route_method, regex, func in ROUTES:
                match = regex.match(url.path)
                if match and route_method == method:
                    try:
                        params = {k: unquote(v) for k, v in match.groupdict().items()}
                        result = func(studio, query, body, **params)
                    except StudioError as error:
                        return self._json(400, {'error': str(error)})
                    except Exception as error:
                        traceback.print_exc()
                        return self._json(500, {'error': f'{type(error).__name__}: {error}'})
                    if isinstance(result, tuple):
                        return self._send(200, result[0], result[1], result[2])
                    return self._json(200, result)
            return self._json(404, {'error': f'Route not found: {method} {url.path}'})

        def do_GET(self):
            self._dispatch('GET')

        def do_POST(self):
            self._dispatch('POST')

        def do_PUT(self):
            self._dispatch('PUT')

        def do_PATCH(self):
            self._dispatch('PATCH')

        def do_DELETE(self):
            self._dispatch('DELETE')

    return Handler


def serve(workspace_dir, host='127.0.0.1', port=8765):
    studio = Studio(workspace_dir)
    httpd = ThreadingHTTPServer((host, port), make_handler(studio))
    print(f'EcoSimStudio em http://{host}:{port}  (workspace: {studio.workspace.root})')
    print('Ctrl+C para encerrar.')
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return studio
