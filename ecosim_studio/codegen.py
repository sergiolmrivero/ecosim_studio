"""Generation of the agents/ and spaces/ code skeletons from model + scenarios.

For every agent type in model.json a DiscreteEventAgent subclass is written
to agents/<type>.py, and for every space type a Space subclass to
spaces/<type>.py, plus the two package __init__.py files EcoSimpy imports
(``importlib.import_module("agents")`` / ``("spaces")``).

The skeletons run as they are: every variable of agents_init / spaces_init
is created by EcoSimpy before the first step, so the observers already
record them. The step()/update() bodies list the variables and the
scenario parameters as a starting point for the model equations.

All the text of the generated files (code lines, comments, docstrings,
messages) is in codegen_templates.json, next to this module; this module
only computes the values (names, variables, spaces) that fill it, so a text
can be changed in the JSON file without changing the code. The file is read
again whenever it changes. Its format is described in its "_about" entry.

When model.json or scenarios.json is saved, ``pending_changes`` lists the
project files whose generated code is now different, so the user can be
asked, file by file, whether to rewrite them (``sync``). The generation last
offered and the code last written for each file are kept in
.studio_codegen.json, so a file the user declined (or edited by hand) is
asked about again only when the model or scenarios change it again.
"""
import datetime as dt
import difflib
import hashlib
import json
import keyword
import re
import shutil
from pathlib import Path
from string import Template

TEMPLATES_FILE = Path(__file__).resolve().parent / 'codegen_templates.json'
MANIFEST = '.studio_codegen.json'
PATH_RE = re.compile(r'^(agents|spaces)/[a-z0-9_]+\.py$')
FILE_KINDS = ('agent', 'space', 'init')
# strftime directives -> regex, to find the generation date in a file
DATE_PARTS = {'%Y': r'\d{4}', '%y': r'\d{2}', '%m': r'\d{2}', '%d': r'\d{2}',
              '%H': r'\d{2}', '%M': r'\d{2}', '%S': r'\d{2}', '%%': '%'}


class TemplateError(ValueError):
    """codegen_templates.json is missing an entry or uses an unknown ${name}."""


# ----------------------------------------------------------------------
# templates file
# ----------------------------------------------------------------------

_cache = {'mtime': None, 'path': None, 'templates': None}


def load_templates(path=None):
    """The parsed templates file, read again when it changes on disk."""
    path = Path(path or TEMPLATES_FILE)
    try:
        mtime = path.stat().st_mtime_ns
    except OSError as error:
        raise TemplateError(f'Cannot read {path}: {error}')
    if _cache['path'] == path and _cache['mtime'] == mtime:
        return _cache['templates']
    try:
        templates = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise TemplateError(f'{path.name} is not valid JSON: {error}')
    _check_templates(templates, path.name)
    templates['_stamp_re'] = _stamp_regex(templates)
    _cache.update(path=path, mtime=mtime, templates=templates)
    return templates


def _check_templates(t, name):
    for key in ('header', 'stamp', 'date_format', 'variable', 'files'):
        if key not in t:
            raise TemplateError(f'{name}: missing entry "{key}"')
    for key in ('stochastic', 'deterministic', 'observed_mark'):
        if key not in t['variable']:
            raise TemplateError(f'{name}: missing entry "variable.{key}"')
    for kind in FILE_KINDS:
        spec = t['files'].get(kind)
        if not isinstance(spec, dict) or not isinstance(spec.get('lines'), list):
            raise TemplateError(f'{name}: missing list "files.{kind}.lines"')
    if '${date}' not in t['stamp']:
        raise TemplateError(f'{name}: "stamp" must contain ${{date}}')


def _stamp_regex(t):
    """Regex of the stamp line with any date, to ignore the date in hashes."""
    date = re.sub(r'%.', lambda m: DATE_PARTS.get(m.group(0), re.escape(m.group(0))),
                  re.escape(t['date_format']).replace(r'\%', '%'))
    before, after = t['stamp'].split('${date}', 1)
    return re.compile(f'({re.escape(before)}){date}({re.escape(after)})')


# ----------------------------------------------------------------------
# rendering: lines with ${name}, blocks of items, optional lines
# ----------------------------------------------------------------------

def _fill(text, values, where):
    try:
        return Template(text).substitute(values)
    except KeyError as error:
        names = ', '.join(sorted(k for k, v in values.items() if not isinstance(v, list)))
        raise TemplateError(f'{where}: unknown ${{{error.args[0]}}} in "{text}" '
                            f'(available: {names})')
    except ValueError as error:
        raise TemplateError(f'{where}: invalid "$" in "{text}" ({error}); write $$ for a $')


def _line(text, values, where):
    """One template line; None when it is optional (?) and a value is empty."""
    if text.startswith('?'):
        text = text[1:]
        for match in Template.pattern.finditer(text):
            name = match.group('named') or match.group('braced')
            if name and values.get(name) in ('', None):
                return None
    return _fill(text, values, where)


def _block_name(line):
    match = re.fullmatch(r'\$\{(\w+)\}|\$(\w+)', line)
    return match and (match.group(1) or match.group(2))


def _render(lines, values, blocks, where, separator):
    out = []
    for i, text in enumerate(lines):
        name = _block_name(text)
        if name and isinstance(values.get(name), list):
            out += _render_block(blocks.get(name, {}), values, values[name],
                                 f'{where}.blocks.{name}', separator)
            continue
        line = _line(text, values, f'{where}[{i}]')
        if line is not None:
            out.append(line)
    return out


def _render_block(spec, values, items, where, separator):
    if not items:
        return _render(spec.get('empty', []), values, {}, f'{where}.empty', separator)
    item_spec = spec.get('item', ['${name}'])
    rendered = []
    for item in items:
        context = {**values, **item}
        lines = item_spec
        if isinstance(item_spec, dict):
            variant = item.get('variant', 'default')
            if variant not in item_spec:
                raise TemplateError(f'{where}.item: missing variant "{variant}"')
            lines = item_spec[variant]
        rendered.append(_render(lines, context, {}, f'{where}.item', separator))
    out = []
    joiner = spec.get('separator', separator)
    for i, text in enumerate(spec.get('lines', ['${items}'])):
        if _block_name(text) == 'items':
            out += [line for lines in rendered for line in lines]
            continue
        inline = joiner.join(' '.join(lines) for lines in rendered)
        line = _line(text, {**values, 'items': inline}, f'{where}.lines[{i}]')
        if line is not None:
            out.append(line)
    return out


def render_file(kind, values, templates=None):
    """Source of one generated file: files.<kind> of the templates, filled with values.

    ``values`` holds the strings of the file and, for each block, a list of
    item dicts. header, stamp and model_name are added here.
    """
    t = templates or load_templates()
    spec = t['files'][kind]
    date = dt.datetime.now().strftime(t['date_format'])
    common = {'header': t['header'], 'stamp': Template(t['stamp']).safe_substitute(date=date),
              'date': date}
    lines = _render(spec['lines'], {**common, **values}, spec.get('blocks', {}),
                    f'files.{kind}', t.get('list_separator', ', '))
    return '\n'.join(lines) + '\n'


# ----------------------------------------------------------------------
# values of the generated files
# ----------------------------------------------------------------------

def module_name(class_name):
    """CamelCase -> snake_case module name that is a valid identifier."""
    name = re.sub(r'(?<!^)(?=[A-Z][a-z])', '_', class_name).lower()
    name = re.sub(r'\W', '_', name)
    if not name or name[0].isdigit() or keyword.iskeyword(name):
        name = f'm_{name}'
    if name in ('agents', 'spaces', 'agent', 'space'):
        name = f'{name}_model'
    return name


def describe_dist(dist):
    """Text of a var_dist: 'uniform(low=0.0, high=1.0)' for a description,
    the expression itself for an expression (old format)."""
    if isinstance(dist, dict) and 'distribution' in dist:
        parameters = dist.get('parameters')
        if isinstance(parameters, dict):
            args = ', '.join(f'{k}={v!r}' for k, v in parameters.items())
        elif isinstance(parameters, (list, tuple)):
            args = ', '.join(repr(v) for v in parameters)
        else:
            args = ''
        return f"{dist['distribution']}({args})"
    return str(dist)


def _describe(var, t):
    if var.get('var_type') == 'stochastic':
        return _fill(t['variable']['stochastic'], {'dist': describe_dist(var.get('var_dist'))},
                     'variable.stochastic')
    return _fill(t['variable']['deterministic'], {'value': repr(var.get('var_value'))},
                 'variable.deterministic')


def _union_vars(scenarios, section, keys):
    """Variables of an entity across all scenarios: {var: (def, [scenarios])}."""
    found = {}
    for scenario_name, scenario in scenarios.get('scenarios', {}).items():
        entities = scenario.get(section, {})
        for key in keys:
            for var_name, var in entities.get(key, {}).items():
                entry = found.setdefault(var_name, [var, []])
                if scenario_name not in entry[1]:
                    entry[1].append(scenario_name)
    return found


def _scenario_vars(scenarios):
    names = {}
    for scenario in scenarios.get('scenarios', {}).values():
        for var_name, var in scenario.get('scenario_variables', {}).get('Scenario', {}).items():
            names.setdefault(var_name, var)
        for param, value in scenario.get('scenario_parameters', {}).items():
            names.setdefault(param, {'var_type': 'parameter', 'var_value': value})
    return names


def _variable_items(variables, t):
    mark = t['variable']['observed_mark']
    return [{'name': name, 'description': _describe(var, t),
             'observed': mark if var.get('observed') else ''}
            for name, (var, _) in variables.items()]


def _split(variables):
    """Observed variables are the model state; the others are parameters."""
    observed = [n for n, (v, _) in variables.items() if v.get('observed')]
    params = [n for n, (v, _) in variables.items() if not v.get('observed')]
    return observed, params


def agent_code(agent_type, prefixes, model, scenarios, templates=None):
    t = templates or load_templates()
    keys = [agent_type] + [p for p in prefixes if p != agent_type]
    variables = _union_vars(scenarios, 'agents_init', keys)
    observed, params = _split(variables)
    spaces = []
    for prefix in prefixes:
        for space, active in model['agents'][prefix].get('agent_spaces', {}).items():
            if active and space not in spaces:
                spaces.append(space)
    space_items = [{'space': s, 'space_repr': repr(s), 'var': module_name(s)} for s in spaces]
    return render_file('agent', {
        'agent_type': agent_type, 'model_name': model.get('model_name', ''),
        'populations': t.get('list_separator', ', ').join(prefixes),
        'variables': _variable_items(variables, t),
        'space_lookups': space_items,
        'scenario_variables': [{'name': n, 'description': _describe(v, t)}
                               for n, v in _scenario_vars(scenarios).items()],
        'parameters': [{'name': n} for n in params],
        'observed': [{'name': n} for n in observed],
        'inform_methods': space_items,
    }, t)


def space_code(space_type, space_names, model, scenarios, templates=None):
    t = templates or load_templates()
    sep = t.get('list_separator', ', ')
    keys = [space_type] + [n for n in space_names if n != space_type]
    variables = _union_vars(scenarios, 'spaces_init', keys)
    observed, params = _split(variables)
    agent_types = sorted({a.get('agent_type', p) for p, a in model['agents'].items()
                          if any(s in a.get('agent_spaces', {}) for s in space_names)})
    agent_vars = {at: _split(_union_vars(scenarios, 'agents_init', [at]))[0] for at in agent_types}
    observed_items = []
    for name in observed:
        source = _matching_agent_var(name, agent_vars)
        if source:
            observed_items.append({'name': name, 'variant': 'aggregated',
                                   'agents_var': module_name(source[0]) + 's',
                                   'source_repr': repr(source[1])})
        else:
            observed_items.append({'name': name, 'variant': 'default'})
    return render_file('space', {
        'space_type': space_type, 'model_name': model.get('model_name', ''),
        'instances': sep.join(space_names),
        'variables': _variable_items(variables, t),
        'agent_groups': [{'agent_type': at, 'agent_type_repr': repr(at),
                          'var': module_name(at) + 's',
                          'observed_vars': sep.join(agent_vars[at])} for at in agent_types],
        'parameters': [{'name': n} for n in params],
        'observed': observed_items,
    }, t)


def _matching_agent_var(space_var, agent_vars):
    """Agent variable a space variable likely aggregates: Y_t <- Y_it, D <- D_i."""
    base = re.sub(r'_t$', '', space_var)
    candidates = [f'{base}_it', f'{base}_i', base]
    for agent_type, variables in agent_vars.items():
        for candidate in candidates:
            if candidate in variables:
                return agent_type, candidate
    return None


def init_code(package, classes, model_name, templates=None):
    return render_file('init', {
        'package': package, 'model_name': model_name, 'all_repr': repr(sorted(classes)),
        'imports': [{'module': module_name(c), 'class_name': c} for c in classes],
    }, templates)


def generate(model, scenarios):
    """Return {relative path: source} for the agents and spaces packages."""
    t = load_templates()
    agent_types = {}
    for prefix, agent in model.get('agents', {}).items():
        agent_types.setdefault(agent.get('agent_type', prefix), []).append(prefix)
    space_types = {}
    for name, space in model.get('spaces', {}).items():
        space_types.setdefault(space.get('space_type', name), []).append(name)
    files = {}
    for agent_type, prefixes in agent_types.items():
        files[f'agents/{module_name(agent_type)}.py'] = agent_code(
            agent_type, prefixes, model, scenarios, t)
    for space_type, names in space_types.items():
        files[f'spaces/{module_name(space_type)}.py'] = space_code(
            space_type, names, model, scenarios, t)
    name = model.get('model_name', '')
    files['agents/__init__.py'] = init_code('agents', list(agent_types), name, t)
    files['spaces/__init__.py'] = init_code('spaces', list(space_types), name, t)
    # an edit of the templates must not write broken code to agents/ or spaces/
    for path, source in files.items():
        try:
            compile(source, path, 'exec')
        except SyntaxError as error:
            raise TemplateError(f'{TEMPLATES_FILE.name} produces invalid Python in {path}, '
                                f'line {error.lineno}: {error.msg}: {(error.text or "").rstrip()}')
    return files


def write_files(project_path, files, target='skeleton', overwrite=False):
    """Write generated files.

    target='skeleton' writes to <project>/skeleton/ (never touches the model
    code). target='project' writes to agents/ and spaces/; existing files are
    kept unless overwrite=True, in which case they are first copied to
    .studio_backups/.
    """
    project_path = Path(project_path)
    base = project_path / 'skeleton' if target == 'skeleton' else project_path
    stamp = dt.datetime.now().strftime('%Y%m%d_%H%M%S')
    written, skipped, backups = [], [], []
    manifest = _read_manifest(project_path) if target == 'project' else None
    for relative, source in files.items():
        if not PATH_RE.match(relative):
            raise ValueError(f'Path not allowed: {relative}')
        path = base / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and target == 'project':
            if not overwrite:
                skipped.append(relative)
                continue
            backup = project_path / '.studio_backups' / f'{stamp}_{relative.replace("/", "_")}'
            backup.parent.mkdir(exist_ok=True)
            shutil.copy2(path, backup)
            backups.append(str(backup.relative_to(project_path)))
        path.write_text(source, encoding='utf-8')
        written.append(str(path.relative_to(project_path)))
        if manifest is not None:
            manifest[relative] = {'generated': _hash(source), 'written': _hash(source)}
    if manifest is not None and written:
        _write_manifest(project_path, manifest)
    return {'written': written, 'skipped': skipped, 'backups': backups,
            'folder': str(base)}


# ----------------------------------------------------------------------
# keeping agents/ and spaces/ in step with model.json and scenarios.json
# ----------------------------------------------------------------------

def _hash(source):
    """Hash of a source, ignoring the generation date in its docstring."""
    stamp = load_templates()['_stamp_re']
    normalized = stamp.sub(r'\1<date>\2', source.replace('\r\n', '\n'))
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest()


def _read_manifest(project_path):
    path = Path(project_path) / MANIFEST
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_manifest(project_path, manifest):
    path = Path(project_path) / MANIFEST
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding='utf-8')
    tmp.replace(path)


def pending_changes(project_path, files):
    """Generated files that differ from the project's agents/ and spaces/.

    Returns one entry per file to ask about:
      path     relative path (agents/x.py, spaces/x.py)
      status   'new' (missing in the project) or 'changed'
      edited   the project file was changed by hand since Studio last wrote
               it (or Studio never wrote it): rewriting replaces that code
      diff     unified diff project -> generated ('' for new files)
      source   the generated code

    A file is not listed when the project already has the generated code,
    or when this same generation was already offered and declined (or the
    file was edited after it was written): only a new change in the model
    or scenarios makes it pending again.
    """
    project_path = Path(project_path)
    manifest = _read_manifest(project_path)
    pending = []
    for relative, source in files.items():
        if not PATH_RE.match(relative):
            raise ValueError(f'Path not allowed: {relative}')
        path = project_path / relative
        generated = _hash(source)
        if not path.is_file():
            pending.append({'path': relative, 'status': 'new', 'edited': False,
                            'diff': '', 'source': source})
            continue
        current = path.read_text(encoding='utf-8')
        if _hash(current) == generated:
            continue
        entry = manifest.get(relative, {})
        if entry.get('generated') == generated:
            continue  # already offered: declined, or rewritten and then edited
        diff = ''.join(difflib.unified_diff(
            current.splitlines(keepends=True), source.splitlines(keepends=True),
            fromfile=f'{relative} (project)', tofile=f'{relative} (generated)'))
        pending.append({'path': relative, 'status': 'changed',
                        'edited': entry.get('written') != _hash(current),
                        'diff': diff, 'source': source})
    return pending


def sync(project_path, files, rewrite=(), keep=()):
    """Apply the user's answers to pending_changes.

    Files in ``rewrite`` are written to agents/ and spaces/ (existing ones
    first backed up to .studio_backups/). Files in ``keep`` are left as they
    are, and their current generation is remembered so they are not offered
    again until the model or scenarios change them once more.
    """
    project_path = Path(project_path)
    unknown = (set(rewrite) | set(keep)) - set(files)
    if unknown:
        raise ValueError(f'Not generated from this model: {", ".join(sorted(unknown))}')
    result = write_files(project_path, {p: files[p] for p in rewrite},
                         target='project', overwrite=True)
    if keep:
        manifest = _read_manifest(project_path)
        for relative in keep:
            manifest.setdefault(relative, {})['generated'] = _hash(files[relative])
        _write_manifest(project_path, manifest)
    result['kept'] = sorted(keep)
    return result
