"""Projects: discovery, creation, import and the model/scenario files.

A project is an ABMEcoSim model directory:

    <project>/
        config.json          paths used by ABMEcoSim (rewritten per execution)
        models/*.json        model definitions (model.json, ...)
        scenarios/*.json     scenario definitions (scenarios.json, ...)
        agents/              python package with the agent classes
        spaces/              python package with the space classes

Model and scenario files are not limited to ``models/`` and ``scenarios/``:
any JSON file in a subdirectory of the project (up to MAX_DEPTH levels,
skipping SKIP_DIRS) is found and classified by its content (a model has
``agents`` and ``schedule``/``spaces``; a scenarios file has ``scenarios``).
Files are identified by their POSIX path relative to the project, e.g.
``models/model.json`` or ``experiments/v2/model.json``. A bare file name
(``model.json``) still means the file in ``models/`` or ``scenarios/``.
A folder without ``models/`` and ``scenarios/`` is a project as long as it
holds at least one model file and one scenarios file.

Projects live in the studio workspace (``<workspace>/projects/<name>``) or
are registered from another folder (``<workspace>/projects.json``), so an
existing model can be edited in place.

Model and scenario files are always read through ABMEcoSim's normalization
(old list format or new dict format) and written in the new dict format.
"""
import ast
import datetime as dt
import inspect
import json
import os
import re
import shutil
from pathlib import Path

import numpy as np

from ABMEcoSim import normalize_model_defs, normalize_scenarios_defs, probDistributions

from .project import SPEC, is_spec_project

NAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$')
JSON_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\.json$')
# one folder or file name of a relative path: no separators, control chars or leading dot
SEGMENT_RE = re.compile(r'^[^/\\\x00-\x1f.][^/\\\x00-\x1f]{0,119}$')
KINDS = ('models', 'scenarios')
DEFAULT_DIRS = {'models': 'models', 'scenarios': 'scenarios'}
SKIP_DIRS = {'__pycache__', '.git', '.ipynb_checkpoints', 'runs', 'results', 'analisys',
             '.studio_backups', 'skeleton', 'node_modules', 'venv', '.venv', 'env',
             'executions', 'site-packages'}
MAX_DEPTH = 5
MAX_JSON_BYTES = 20 * 1024 * 1024
# copies of a project (import, export) keep the model and its data files as they
# are; the run outputs of the project root are copied only on request
COPY_IGNORE = shutil.ignore_patterns(
    '__pycache__', '*.pyc', '.git', '.ipynb_checkpoints', '.studio_backups', 'venv', '.venv')
OUTPUT_DIRS = ('runs', 'results', 'analisys')


class StudioError(Exception):
    """An error reported to the user (HTTP 400)."""


def check_name(name, what='nome'):
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise StudioError(f'Invalid {what}: use letters, numbers, _ . - (up to 80 characters)')
    return name


def check_json_name(name):
    if not isinstance(name, str) or not JSON_RE.match(name):
        raise StudioError('Invalid file name: use letters, numbers, _ . - and the .json extension')
    return name


class Workspace:
    """The studio workspace: projects and their executions."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.projects_dir = self.root / 'projects'
        self.executions_dir = self.root / 'executions'
        self.registry_file = self.root / 'projects.json'
        for folder in (self.projects_dir, self.executions_dir):
            folder.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # registry
    # ------------------------------------------------------------------

    def _registry(self):
        if self.registry_file.is_file():
            return json.loads(self.registry_file.read_text(encoding='utf-8'))
        return {'external': {}}

    def _save_registry(self, registry):
        self.registry_file.write_text(json.dumps(registry, indent=2), encoding='utf-8')

    def list_projects(self):
        projects = []
        for folder in sorted(self.projects_dir.iterdir()):
            if is_project(folder):
                projects.append({'name': folder.name, 'path': str(folder), 'external': False})
        for name, path in sorted(self._registry().get('external', {}).items()):
            projects.append({'name': name, 'path': path, 'external': True,
                             'missing': not is_project(Path(path))})
        return projects

    def project_path(self, name):
        check_name(name, 'project')
        external = self._registry().get('external', {})
        path = Path(external[name]) if name in external else self.projects_dir / name
        if not is_project(path):
            raise StudioError(f'Project {name} not found')
        return path

    def project(self, name):
        return Project(name, self.project_path(name))

    # ------------------------------------------------------------------
    # creation and import
    # ------------------------------------------------------------------

    def _check_free(self, name):
        check_name(name, 'project')
        if (self.projects_dir / name).exists() or name in self._registry().get('external', {}):
            raise StudioError(f'A project named {name} already exists')

    def create_project(self, name, agent_type='Agent', space_type='Market'):
        """Create a new runnable project with one agent type and one space."""
        self._check_free(name)
        check_name(agent_type, 'agent type')
        check_name(space_type, 'space type')
        path = self.projects_dir / name
        for sub in ('models', 'scenarios', 'agents', 'spaces', 'runs', 'results', 'analisys'):
            (path / sub).mkdir(parents=True)
        write_config(path)
        model = default_model(name, agent_type, space_type)
        scenarios = default_scenarios(agent_type, space_type)
        project = Project(name, path)
        project.save_model('model.json', model)
        project.save_scenarios('scenarios.json', scenarios)
        from . import codegen
        files = codegen.generate(project.read_model('model.json')['data'],
                                 project.read_scenarios('scenarios.json')['data'])
        codegen.write_files(path, files, target='project', overwrite=True)
        return project

    def import_project(self, source, name=None, mode='copy'):
        """Copy a model directory into the workspace, or register it in place."""
        source = Path(source).expanduser().resolve()
        if not is_project(source):
            raise StudioError(f'{source} does not appear to be an ABMEcoSim project '
                              '(no model or scenario files were found)')
        name = name or source.name
        self._check_free(name)
        if mode == 'copy':
            target = self.projects_dir / name
            copy_project(source, target)
            for sub in OUTPUT_DIRS:
                (target / sub).mkdir(exist_ok=True)
        elif mode == 'link':
            registry = self._registry()
            registry.setdefault('external', {})[name] = str(source)
            self._save_registry(registry)
        else:
            raise StudioError('mode must be copy or link')
        return self.project(name)

    def remove_link(self, name):
        registry = self._registry()
        if name not in registry.get('external', {}):
            raise StudioError('Only registered (linked) projects can be removed by the application')
        del registry['external'][name]
        self._save_registry(registry)

    def delete_project(self, name):
        """Remove a project from the workspace.

        A project of the workspace (created or copied) has its folder deleted.
        A registered (linked) project is only unregistered: its folder, which
        lives outside the workspace, is never touched.
        """
        check_name(name, 'project')
        registry = self._registry()
        external = registry.get('external', {})
        if name in external:
            path = external.pop(name)
            self._save_registry(registry)
            return {'name': name, 'path': path, 'deleted_folder': False}
        path = self.projects_dir / name
        if path.is_symlink():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
        else:
            raise StudioError(f'Project {name} not found')
        return {'name': name, 'path': str(path), 'deleted_folder': True}

    def delete_executions(self, project_name):
        folder = self.executions_dir / check_name(project_name, 'project')
        if folder.is_dir():
            shutil.rmtree(folder)

    def executions_of(self, project_name):
        folder = self.executions_dir / check_name(project_name, 'project')
        try:
            path = self.project_path(project_name)
        except StudioError:
            path = None
        if path and is_spec_project(path):  # shared with Claude Code
            folder = Path(path) / 'runs' / 'executions'
        folder.mkdir(parents=True, exist_ok=True)
        return folder


def definition_kind(data):
    """'models', 'scenarios' or None, from the content of a JSON file."""
    if not isinstance(data, dict):
        return None
    if 'scenarios' in data:
        return 'scenarios'
    if 'agents' in data and ('schedule' in data or 'spaces' in data):
        return 'models'
    return None


def scan_definitions(path):
    """Model and scenario files of a project folder, as relative POSIX paths.

    Every JSON file is listed by its content: as a model when it looks like
    a model, as scenarios when it looks like scenarios, and not at all
    otherwise. In ``models/`` and ``scenarios/`` a file that cannot be parsed
    (a broken JSON) is still listed by its folder, so it can be opened and
    fixed; elsewhere it is skipped.
    """
    root = Path(path)
    found = {kind: [] for kind in KINDS}
    if not root.is_dir():
        return found
    resolved_root = root.resolve()
    # the code that a specification is written from has a model and scenarios too, which are not those of the project
    skipped = {('calibration', 'sweeps'), *([('docs', 'source')] if is_spec_project(root) else [])}
    for dirpath, dirnames, filenames in os.walk(root):
        relative_dir = Path(dirpath).relative_to(root)
        depth = len(relative_dir.parts)
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith('.')
                             and (*relative_dir.parts, d) not in skipped) if depth < MAX_DEPTH else []
        legacy = next((kind for kind in KINDS
                       if relative_dir.parts == (DEFAULT_DIRS[kind],)), None)
        for name in sorted(filenames):
            if not name.endswith('.json') or name.startswith('.'):
                continue
            relative = (relative_dir / name).as_posix()
            if relative == SPEC:  # the specification also has 'scenarios', in another format
                continue
            file = Path(dirpath) / name
            try:
                if resolved_root not in file.resolve().parents \
                        or file.stat().st_size > MAX_JSON_BYTES:
                    continue
                text = file.read_text(encoding='utf-8')
            except (OSError, UnicodeDecodeError):
                continue
            try:
                kind = definition_kind(json.loads(text))
            except ValueError:
                kind = legacy  # broken JSON: listed by its folder, to be fixed
            if kind:
                found[kind].append(relative)
    for kind in KINDS:  # files of the default folder first, then by path
        prefix = DEFAULT_DIRS[kind] + '/'
        found[kind].sort(key=lambda p: (not p.startswith(prefix), p.count('/'), p))
    return found


def is_project(path):
    path = Path(path)
    if not path.is_dir():
        return False
    if (path / 'models').is_dir() and (path / 'scenarios').is_dir() or is_spec_project(path):
        return True
    found = scan_definitions(path)
    return bool(found['models']) and bool(found['scenarios'])


def write_config(path):
    path = Path(path)
    paths = {'app': path, 'runs': path / 'runs', 'results': path / 'results',
             'analisys': path / 'analisys', 'models': path / 'models',
             'scenarios': path / 'scenarios'}
    config = {'Description': 'Configuration file for ABMEcoSim simulation',
              'Version': '0.0.2', 'License': 'GPL-3.0',
              'paths': {k: str(v) + '/' for k, v in paths.items()}}
    (path / 'config.json').write_text(json.dumps(config, indent=4), encoding='utf-8')


def copy_project(source, target, include_outputs=False):
    """Copy a project folder to ``target`` (which must not exist).

    Leaves out COPY_IGNORE and, unless ``include_outputs``, the contents of
    the OUTPUT_DIRS of the project root (the empty folders are kept). Data
    files elsewhere (CSV, parquet, ...) are copied. The paths of
    ``config.json`` that pointed into ``source`` are moved to ``target``.
    """
    source, target = Path(source).resolve(), Path(target).resolve()
    if source == target or source in target.parents:
        raise StudioError('The copy cannot be inside the project folder')

    def ignore(folder, names):
        skip = set(COPY_IGNORE(folder, names))
        if not include_outputs and Path(folder).resolve() == source:
            skip.update(n for n in names if n in OUTPUT_DIRS)
        return skip

    # symlinks are followed, so the copy stands on its own
    shutil.copytree(source, target, ignore=ignore, ignore_dangling_symlinks=True)
    for sub in OUTPUT_DIRS:
        if (source / sub).is_dir():
            (target / sub).mkdir(exist_ok=True)
    retarget_config(target, source)


def retarget_config(target, source):
    """Point the paths of ``target/config.json`` that were inside ``source`` to ``target``."""
    target, source = Path(target), str(Path(source))
    file = target / 'config.json'
    if not file.is_file():
        write_config(target)
        return
    try:
        config = json.loads(file.read_text(encoding='utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return
    paths = config.get('paths') if isinstance(config, dict) else None
    if not isinstance(paths, dict):
        return
    for key, value in paths.items():
        if isinstance(value, str) and (value.rstrip('/\\') == source
                                       or value.startswith(source + '/')
                                       or value.startswith(source + os.sep)):
            paths[key] = str(target) + value[len(source):]
    file.write_text(json.dumps(config, indent=4), encoding='utf-8')


# ----------------------------------------------------------------------
# clean (new format) definitions
# ----------------------------------------------------------------------

def clean_model(data):
    """Normalize a model definition and drop the name fields repeated in keys."""
    model = normalize_model_defs(data)
    if not isinstance(model, dict):
        raise StudioError('The model must be a JSON object')
    model['schedule'] = {name: {k: v for k, v in d.items() if k != 'schedule_name'}
                         for name, d in model['schedule'].items()}
    model['spaces'] = {name: {k: v for k, v in d.items() if k != 'space_name'}
                       for name, d in model['spaces'].items()}
    model['agents'] = {name: {k: v for k, v in d.items() if k != 'agent_prefix'}
                       for name, d in model['agents'].items()}
    for name, agent in model['agents'].items():
        try:
            agent['no_of_agents'] = int(agent.get('no_of_agents', 0))
        except (TypeError, ValueError):
            raise StudioError(f'no_of_agents of {name} must be a whole number')
    return model


def _clean_vars(entities):
    return {entity: {var: {k: v for k, v in d.items() if k != 'var_name'}
                     for var, d in variables.items()}
            for entity, variables in entities.items()}


def clean_scenarios(data):
    """Normalize a scenarios definition and drop the repeated var_name fields."""
    try:
        scenarios = normalize_scenarios_defs(data)
    except ValueError as error:  # a timed change that is not well formed
        raise StudioError(f'The scenario file is not valid: {error}') from None
    if not isinstance(scenarios, dict):
        raise StudioError('The scenario file must be a JSON object')
    for scenario in scenarios['scenarios'].values():
        for key in ('scenario_variables', 'spaces_init', 'agents_init'):
            scenario[key] = _clean_vars(scenario[key])
    return scenarios


def source_format(data, list_keys):
    """'old' when any of the given top-level entries is still a list."""
    return 'old' if any(isinstance(data.get(k), list) for k in list_keys) else 'new'


class Project:
    def __init__(self, name, path):
        self.name = name
        self.path = Path(path)

    def export(self, destination, name=None, include_outputs=False):
        """Copy the project to ``<destination>/<name>``; returns the new path.

        The copy leaves out caches, ``.git``, virtual environments and
        ``.studio_backups/``, and, unless ``include_outputs``, the contents of
        ``runs/``, ``results/`` and ``analisys/`` (the empty folders are kept).
        The absolute paths of ``config.json`` are moved to the new folder.
        """
        if not isinstance(destination, str) or not destination.strip():
            raise StudioError('Specify the destination folder')
        parent = Path(destination.strip()).expanduser()
        if not parent.is_absolute():
            raise StudioError('The destination folder must be an absolute path')
        parent = parent.resolve()
        if not parent.is_dir():
            raise StudioError(f'Destination folder {parent} does not exist')
        target = parent / check_name(name or self.name, 'name')
        if target.exists():
            raise StudioError(f'{target} already exists')
        source = self.path.resolve()
        if source == target or source in target.parents:
            raise StudioError('The destination cannot be inside the project')

        copy_project(source, target, include_outputs)
        return str(target)

    def info(self):
        found = scan_definitions(self.path)
        return {'name': self.name, 'path': str(self.path),
                'models': found['models'], 'scenarios': found['scenarios'],
                'default_dirs': dict(DEFAULT_DIRS), 'code': self.list_code(),
                'from_document': is_spec_project(self.path)}

    def list_json(self, kind):
        """Relative paths of the model ('models') or scenario ('scenarios') files."""
        return scan_definitions(self.path)[kind]

    def resolve(self, kind, filename):
        """Normalize a file reference to a relative POSIX path inside the project.

        A bare name refers to the default folder (``models/``, ``scenarios/``),
        unless only a file of that name at the project root exists.
        """
        if kind not in KINDS:
            raise StudioError(f'Invalid file type: {kind}')
        if not isinstance(filename, str) or not filename.strip():
            raise StudioError('Specify the file (.json)')
        name = filename.strip().replace('\\', '/')
        if name.startswith('/') or re.match(r'^[A-Za-z]:', name):
            raise StudioError('Use a project-relative path, for example models/model.json')
        parts = [p for p in name.split('/') if p not in ('', '.')]
        if not parts:
            raise StudioError('Specify the file (.json)')
        if len(parts) == 1:
            in_default = self.path / DEFAULT_DIRS[kind] / parts[0]
            if in_default.is_file() or not (self.path / parts[0]).is_file():
                parts.insert(0, DEFAULT_DIRS[kind])
        for part in parts:
            if not SEGMENT_RE.match(part):
                raise StudioError(f'Invalid path: {filename}')
        if not parts[-1].endswith('.json'):
            raise StudioError('Invalid file name: use the .json extension')
        if any(part in SKIP_DIRS for part in parts[:-1]):
            raise StudioError(f'Directory not allowed for models/scenarios: {filename}')
        relative = '/'.join(parts)
        root = self.path.resolve()
        if root not in (root / relative).resolve().parents:
            raise StudioError('File outside the project')
        return relative

    def list_code(self):
        files = []
        more = ('utils', 'tests') if is_spec_project(self.path) else ()
        for sub in ('agents', 'spaces', 'skeleton', *more):
            folder = self.path / sub
            if folder.is_dir():
                files += sorted(str(p.relative_to(self.path)) for p in folder.rglob('*.py')
                                if '__pycache__' not in p.parts)
        return files

    def read_code(self, relative):
        target = (self.path / relative).resolve()
        if self.path.resolve() not in target.parents or target.suffix != '.py':
            raise StudioError('File outside the project')
        return target.read_text(encoding='utf-8')

    def file_path(self, kind, filename):
        """Absolute path of an existing model/scenarios file (StudioError if missing)."""
        path = self.path / self.resolve(kind, filename)
        if not path.is_file():
            raise StudioError(f'{self.resolve(kind, filename)} does not exist in the project')
        return path

    def _read(self, kind, filename):
        relative = self.resolve(kind, filename)
        path = self.file_path(kind, relative)
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise StudioError(f'{relative} is not valid JSON: {error}')
        if not isinstance(raw, dict):
            raise StudioError(f'{relative} must contain a JSON object')
        return relative, raw

    def _write(self, kind, filename, data):
        relative = self.resolve(kind, filename)
        path = self.path / relative
        if path.exists():
            backups = self.path / '.studio_backups'
            backups.mkdir(exist_ok=True)
            stamp = dt.datetime.now().strftime('%Y%m%d_%H%M%S')
            shutil.copy2(path, backups / f'{stamp}_{kind}_{relative.replace("/", "__")}')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        return str(path)

    def read_model(self, filename):
        relative, raw = self._read('models', filename)
        return {'file': relative,
                'format': source_format(raw, ('schedule', 'spaces', 'agents',
                                              'simulation_parameters')),
                'data': clean_model(raw)}

    def save_model(self, filename, data):
        return self._write('models', filename, clean_model(data))

    def read_scenarios(self, filename):
        relative, raw = self._read('scenarios', filename)
        fmt = 'old' if isinstance(raw.get('scenarios'), list) else 'new'
        return {'file': relative, 'format': fmt, 'data': clean_scenarios(raw)}

    def save_scenarios(self, filename, data):
        return self._write('scenarios', filename, clean_scenarios(data))


# ----------------------------------------------------------------------
# defaults for a new project
# ----------------------------------------------------------------------

def default_model(name, agent_type, space_type):
    return {
        'simulation_name': name[:12],
        'model_name': name,
        'simulation_parameters': {},
        'schedule': {'MySchedule': {'schedule_type': 'MixedSchedule'}},
        'spaces': {space_type: {'space_type': space_type, 'has_observer': True}},
        'agents': {agent_type: {'agent_type': agent_type,
                                'agent_spaces': {space_type: True},
                                'no_of_agents': 50, 'has_observer': True}},
    }


def default_scenarios(agent_type, space_type):
    return {'scenarios': {'Scenario1': {
        'scenario_type': 'Scenario',
        'scenario_parameters': {'no_of_runs': 3, 'reset_each_run': True,
                                'step_unit': 'step', 'step_interval': 1,
                                'no_of_steps': 50},
        'scenario_variables': {'Scenario': {
            'growth_rate': {'var_type': 'deterministic', 'var_value': 0.01}}},
        'spaces_init': {space_type: {
            'Y_t': {'var_type': 'deterministic', 'var_value': 0.0, 'observed': True}}},
        'agents_init': {agent_type: {
            'Y_it': {'var_type': 'stochastic',
                     'var_dist': {'distribution': 'uniform',
                                  'parameters': {'low': 5.0, 'high': 15.0}},
                     'var_value': 10.0, 'observed': True}}},
    }}}


# ----------------------------------------------------------------------
# distribution test
# ----------------------------------------------------------------------

# Distributions offered in the scenario forms. ABMEcoSim draws a
# var_dist described as {"distribution": name, "parameters": {...}} with the
# function of that name in ABMEcoSim.probDistributions, without evaluating
# code; the parameters have the names of numpy's np.random functions. Each
# entry gives the initial values of the parameters of a new variable. A
# var_dist string (old format) is still evaluated by ABMEcoSim with eval, and
# the forms keep it as a custom expression.
DISTRIBUTIONS = [
    {'key': 'normal', 'group': 'Continuous', 'label': 'Normal (Gaussian)',
     'parameters': {'loc': 0.0, 'scale': 1.0},
     'help': 'loc: mean, scale: standard deviation'},
    {'key': 'uniform', 'group': 'Continuous', 'label': 'Uniform',
     'parameters': {'low': 0.0, 'high': 1.0},
     'help': 'low: minimum (inclusive), high: maximum (exclusive)'},
    {'key': 'exponential', 'group': 'Continuous', 'label': 'Exponential',
     'parameters': {'scale': 1.0},
     'help': 'scale: mean, the inverse of the rate (1/λ)'},
    {'key': 'lognormal', 'group': 'Continuous', 'label': 'Log-normal',
     'parameters': {'mean': 0.0, 'sigma': 1.0},
     'help': 'mean, sigma: mean and standard deviation of the underlying normal'},
    {'key': 'beta', 'group': 'Continuous', 'label': 'Beta',
     'parameters': {'a': 2.0, 'b': 2.0},
     'help': 'a (α > 0), b (β > 0); values in [0, 1], e.g. proportions'},
    {'key': 'gamma', 'group': 'Continuous', 'label': 'Gamma',
     'parameters': {'shape': 2.0, 'scale': 1.0},
     'help': 'shape (k > 0), scale (θ > 0); mean = shape × scale'},
    {'key': 'triangular', 'group': 'Continuous', 'label': 'Triangular',
     'parameters': {'left': 0.0, 'mode': 0.5, 'right': 1.0},
     'help': 'left: minimum, mode: peak, right: maximum'},
    {'key': 'bernoulli', 'group': 'Discrete', 'label': 'Bernoulli (true/false)',
     'parameters': {'p': 0.5},
     'help': 'p: probability of true'},
    {'key': 'binomial', 'group': 'Discrete', 'label': 'Binomial',
     'parameters': {'n': 10, 'p': 0.5},
     'help': 'n: trials, p: probability of success'},
    {'key': 'poisson', 'group': 'Discrete', 'label': 'Poisson',
     'parameters': {'lam': 1.0},
     'help': 'lam: expected number of events (λ)'},
    {'key': 'randint', 'group': 'Discrete', 'label': 'Uniform integers',
     'parameters': {'low': 1, 'high': 7},
     'help': 'low: minimum (inclusive), high: maximum (exclusive)'},
    {'key': 'multinomial', 'group': 'Discrete', 'label': 'Multinomial',
     'parameters': {'n': 10, 'pvals': [0.2, 0.3, 0.5]},
     'help': 'n: trials, pvals: probability of each category (sum 1). '
             'Returns a vector of counts, one per category, not a single number'},
    {'key': 'choice', 'group': 'Discrete', 'label': 'Custom discrete (choice)',
     'parameters': {'a': [1, 2, 3], 'p': [0.2, 0.3, 0.5]},
     'help': 'a: list of values, p: probability of each value (sum 1)'},
]
for _d in DISTRIBUTIONS:  # every name the function takes, in order
    _d['names'] = list(inspect.signature(probDistributions.DISTRIBUTIONS[_d['key']]).parameters)
del _d


def _draw_function(dist):
    """A function drawing one value of var_dist: a description (dict) or an
    expression (string, old format, evaluated with np as ABMEcoSim does)."""
    if isinstance(dist, dict):
        try:
            probDistributions.get_distribution(dist.get('distribution'))
        except (TypeError, ValueError) as error:
            raise StudioError(f'Invalid distribution: {error}')
        parameters = dist.get('parameters')
        if parameters is not None and not isinstance(parameters, (dict, list)):
            raise StudioError("The 'parameters' of a distribution must be an object or a list")
        return lambda: probDistributions.generate_value(dist), dist['distribution']
    if not isinstance(dist, str) or not dist.strip():
        raise StudioError('Specify the distribution, for example '
                          '{"distribution": "uniform", "parameters": {"low": 0, "high": 1}}')
    if len(dist) > 300 or '__' in dist:
        raise StudioError('Distribution expression not allowed')
    namespace = {'__builtins__': {'bool': bool}, 'np': np}
    try:
        code = compile(dist, '<var_dist>', 'eval')
    except SyntaxError as error:
        raise StudioError(f'Error evaluating {dist}: {error}')
    return lambda: eval(code, namespace), dist


def test_distribution(dist, n=2000):
    """Draw n values of a var_dist the way ABMEcoSim does."""
    draw, label = _draw_function(dist)
    try:
        draws = [np.asarray(draw(), dtype=float).ravel() for _ in range(n)]
    except Exception as error:  # the message goes back to the form
        raise StudioError(f'Error drawing {label}: {error}')
    # a vector distribution (multinomial) gives several values per draw
    vector_length = max(d.size for d in draws)
    values = np.concatenate(draws)
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        raise StudioError('The distribution generated no finite values')
    counts, edges = np.histogram(finite, bins=20)
    return {'n': int(n), 'mean': float(finite.mean()), 'std': float(finite.std()),
            'min': float(finite.min()), 'max': float(finite.max()),
            'p05': float(np.percentile(finite, 5)), 'p95': float(np.percentile(finite, 95)),
            'negative_share': float((finite < 0).mean()),
            'counts': counts.tolist(), 'edges': edges.tolist(),
            'vector_length': int(vector_length) if vector_length > 1 else None}


# ----------------------------------------------------------------------
# var_dist conversion: expression (old format) -> description
# ----------------------------------------------------------------------

def _is_np_random(node, name=None):
    """node is np.random.<name> (any name when name is None)"""
    return (isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Attribute) and node.value.attr == 'random'
            and isinstance(node.value.value, ast.Name) and node.value.value.id == 'np'
            and (name is None or node.attr == name))


def _literal(node):
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError):
        raise ValueError(f'parameter {ast.unparse(node)!r} is not a literal value') from None


def parse_var_dist(expression):
    """The description {"distribution", "parameters"} of an expression
    np.random.<distribution>(<literals>) or bool(np.random.random() < p);
    raises ValueError saying why any other expression is not converted."""
    try:
        call = ast.parse(expression.strip(), mode='eval').body
    except SyntaxError as error:
        raise ValueError(f'not a valid expression ({error.msg})') from None
    if not isinstance(call, ast.Call):
        raise ValueError('not a call of a distribution')
    if (isinstance(call.func, ast.Name) and call.func.id == 'bool'
            and len(call.args) == 1 and not call.keywords):
        compare = call.args[0]
        if (isinstance(compare, ast.Compare) and len(compare.ops) == 1
                and isinstance(compare.ops[0], ast.Lt)
                and isinstance(compare.left, ast.Call)
                and _is_np_random(compare.left.func, 'random')
                and not compare.left.args and not compare.left.keywords):
            return {'distribution': 'bernoulli',
                    'parameters': {'p': _literal(compare.comparators[0])}}
    if not _is_np_random(call.func):
        raise ValueError('not a call np.random.<distribution>(...)')
    name = call.func.attr
    if name not in probDistributions.DISTRIBUTIONS:
        raise ValueError(f'np.random.{name} is not a distribution of ABMEcoSim')
    args = [_literal(arg) for arg in call.args]
    kwargs = {kw.arg: _literal(kw.value) for kw in call.keywords}
    if None in kwargs:
        raise ValueError('uses **kwargs')
    try:
        bound = inspect.signature(probDistributions.DISTRIBUTIONS[name]).bind(*args, **kwargs)
    except TypeError as error:
        raise ValueError(f'parameters do not match {name}: {error}') from None
    return {'distribution': name, 'parameters': dict(bound.arguments)}


def _same_draws(expression, description, seeds=range(5)):
    """With the same seeds, expression (eval) and description give the same values."""
    namespace = {'__builtins__': {'bool': bool}, 'np': np}
    state = np.random.get_state()
    try:
        for seed in seeds:
            np.random.seed(seed)
            old = eval(expression, namespace)
            np.random.seed(seed)
            new = probDistributions.generate_value(description)
            if not np.array_equal(old, new) or type(old) is not type(new):
                return False
        return True
    finally:
        np.random.set_state(state)


def convert_var_dists(data):
    """Convert, in a copy of a scenarios definition, every stochastic var_dist
    expression to a description. A conversion is kept only when it draws the
    same values as the expression; other expressions are left as they are.
    Returns {'data', 'converted', 'kept': [{'where', 'expression', 'reason'}]}."""
    if not isinstance(data, dict):
        raise StudioError('Send the scenarios definition (a JSON object)')
    data = clean_scenarios(json.loads(json.dumps(data)))
    converted, kept = 0, []
    for scenario_name, scenario in data['scenarios'].items():
        for section in ('scenario_variables', 'spaces_init', 'agents_init'):
            for entity, variables in scenario.get(section, {}).items():
                for var_name, var in variables.items():
                    expression = var.get('var_dist')
                    if var.get('var_type') != 'stochastic' or not isinstance(expression, str):
                        continue
                    try:
                        description = parse_var_dist(expression)
                        if not _same_draws(expression, description):
                            raise ValueError('the description does not draw the same values')
                    except Exception as error:
                        kept.append({'where': f'{scenario_name}/{section}/{entity}/{var_name}',
                                     'expression': expression, 'reason': str(error)})
                    else:
                        var['var_dist'] = description
                        converted += 1
    return {'data': data, 'converted': converted, 'kept': kept}
