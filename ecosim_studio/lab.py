"""JupyterLab for the Notebook tab: one server for each open project.

JupyterLab is optional. It runs as a separate process with the same Python as the Studio, serves
only the folder ``notebooks/`` of the project, listens on this computer only and needs a secret
token. Notebooks can run any code, so the tab is not offered when the Studio itself can be reached
from other computers.

``python -m ecosim_studio.lab ...`` is that process. It ends when its standard input closes, which
happens whenever the Studio ends, also after a crash.
"""
import importlib
import importlib.util
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .projects import StudioError
from .results import APP_DIR, clean_environment

FOLDER, NOTEBOOK = 'notebooks', 'run_scenarios.ipynb'
REQUIREMENT = 'jupyterlab>=4.4,<5'
START_SECONDS = 60
TEMPLATE = Path(__file__).resolve().parent / 'notebook_template.json'


def installed():
    importlib.invalidate_caches()  # it may have been installed since the Studio started
    return all(importlib.util.find_spec(name) for name in ('jupyterlab', 'ipykernel', 'matplotlib'))


def install_command():
    python = f'"{sys.executable}"' if ' ' in sys.executable else sys.executable
    return ' '.join([python, '-m', 'pip', 'install', f'"{REQUIREMENT}"', 'ipykernel', 'matplotlib'])


def write_notebook(project_path, name):
    """The notebook of a project. One that exists is never changed."""
    path = Path(project_path) / FOLDER / NOTEBOOK
    if not path.exists():
        cells = json.loads(TEMPLATE.read_text(encoding='utf-8'))['cells']
        content = {
            'cells': [{'cell_type': c['type'], 'id': f'studio-{n}', 'metadata': {},
                       **({'execution_count': None, 'outputs': []} if c['type'] == 'code' else {}),
                       'source': '\n'.join(c['lines']).replace('{{project}}', name).splitlines(keepends=True)}
                      for n, c in enumerate(cells, 1)],
            'metadata': {'kernelspec': {'display_name': 'Python 3', 'language': 'python', 'name': 'python3'},
                         'language_info': {'name': 'python'}},
            'nbformat': 4, 'nbformat_minor': 5}
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(content, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    return path


def notebook_environment(workspace, name, **more):
    """Environment in which ``ecosim_studio.notebook.Model()`` finds the project."""
    paths = [str(APP_DIR), *filter(None, [os.environ.get('PYTHONPATH')])]
    return clean_environment(ECOSIMSTUDIO_WORKSPACE=str(workspace.root), ECOSIMSTUDIO_PROJECT=name,
                             PYTHONPATH=os.pathsep.join(paths), **more)


class _Server:
    """A JupyterLab process."""

    def __init__(self, workspace, project, studio_port):
        self.token = secrets.token_urlsafe(24)
        self.private = tempfile.mkdtemp(prefix='ecosimstudio_')
        self.log = Path(self.private) / 'log.txt'
        # before the kernels of the user: their "python3" can be another Python, without ABMEcoSim
        kernel = Path(self.private) / 'kernels' / 'python3'
        kernel.mkdir(parents=True)
        (kernel / 'kernel.json').write_text(json.dumps({
            'argv': [sys.executable, '-m', 'ipykernel_launcher', '-f', '{connection_file}'],
            'display_name': 'Python 3 (EcoSimStudio)', 'language': 'python'}), encoding='utf-8')
        with socket.socket() as free:
            free.bind(('127.0.0.1', 0))
            self.port = free.getsockname()[1]
        port = studio_port or '*'
        frame = f"frame-ancestors 'self' http://127.0.0.1:{port} http://localhost:{port}"
        jupyter_path = os.pathsep.join(filter(None, [self.private, os.environ.get('JUPYTER_PATH')]))
        # the token is in the environment, because other users can read the arguments of a process
        env = notebook_environment(workspace, project.name, JUPYTER_TOKEN=self.token, JUPYTER_PATH=jupyter_path)
        with open(self.log, 'w', encoding='utf-8') as log:
            self.process = subprocess.Popen(
                [sys.executable, '-m', 'ecosim_studio.lab', '--no-browser', '--ServerApp.ip=127.0.0.1',
                 f'--ServerApp.port={self.port}', '--ServerApp.port_retries=0',
                 f'--ServerApp.root_dir={Path(project.path) / FOLDER}', '--LabApp.news_url=None',
                 '--LabApp.check_for_updates_class=jupyterlab.NeverCheckForUpdate',
                 f'--ServerApp.tornado_settings={ {"headers": {"Content-Security-Policy": frame}} }'],
                cwd=str(APP_DIR), env=env, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True)  # Ctrl+C in the terminal is for the Studio, which then stops it

    def alive(self):
        return self.process.poll() is None

    def wait(self):
        """Until it answers; StudioError if it does not."""
        end = time.monotonic() + START_SECONDS
        while time.monotonic() < end and self.alive():
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{self.port}/api', timeout=2):
                    return
            except (urllib.error.URLError, OSError):
                time.sleep(0.1)
        lines = self.log.read_text(encoding='utf-8', errors='replace').strip().splitlines()
        self.stop()
        raise StudioError(f'JupyterLab did not start: {lines[-1] if lines else "it gave no reason"}')

    def stop(self):
        if self.process.stdin and not self.process.stdin.closed:
            self.process.stdin.close()  # it then ends its kernels and itself
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        shutil.rmtree(self.private, ignore_errors=True)


class Notebooks:
    """The JupyterLab servers of the Studio."""

    def __init__(self, workspace):
        self.workspace = workspace
        self.local = True  # False if the Studio can be reached from other computers
        self.studio_port = None  # only its pages may show JupyterLab in a frame
        self.servers = {}
        self.lock = threading.Lock()

    def open(self, name):
        """Start JupyterLab for a project, or find the one that runs: what the tab needs to show it."""
        project = self.workspace.project(name)
        if not self.local:
            return {'state': 'not_local'}
        if not installed():
            return {'state': 'missing', 'command': install_command()}
        with self.lock:
            server = self.servers.get(name)
            if server and not server.alive():
                self.servers.pop(name).stop()
                server = None
            path = write_notebook(project.path, name)
            if server is None:
                server = _Server(self.workspace, project, self.studio_port)
                server.wait()
                self.servers[name] = server
        return {'state': 'running', 'port': server.port, 'token': server.token,
                'notebook': path.name, 'file': str(path)}

    def stop(self, name):
        with self.lock:
            server = self.servers.pop(name, None)
        if server:
            server.stop()

    def stop_all(self):
        for name in list(self.servers):
            self.stop(name)


def main():
    def wait_for_studio():
        sys.stdin.buffer.read()  # returns when the Studio closes it or ends
        if os.name == 'nt':
            os._exit(0)
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=wait_for_studio, daemon=True).start()
    from jupyterlab.labapp import main as lab
    return lab()


if __name__ == '__main__':
    sys.exit(main())
