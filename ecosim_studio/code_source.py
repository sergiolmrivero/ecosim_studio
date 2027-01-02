"""A specification from the code of an imported model.

An imported model has code but no document. ``create`` copies its Python files and one model and
one scenarios file to ``docs/source/`` of a new project, where they take the place of the document;
the stages are then the same. The imported project is never changed: code that is later generated
from the specification belongs to the new project.

``scan`` lists what the program can find without understanding it: functions with their lines,
agent types, spaces, phases and values. Saying what a function means is the work of the document
reader. The lists are compared with its results, so that no function and no value is lost unnoticed.
"""
import ast
import json
import os
import shutil
from pathlib import Path

from .project import STATE, ProjectError, digest, finding, is_spec_project, now, read_json, write_json

MARK = f'{STATE}/code_source.json'  # which project, model file and scenarios file were copied
SOURCE = 'docs/source'
SUFFIXES = {'.py', '.json'}
LEFT_OUT = {'tests', 'test'}  # besides projects.SKIP_DIRS
MAX_BYTES = 5 * 1024 * 1024
# items of the inventory that say what a function does
TELLING = ('equation', 'definition', 'parameter_value', 'table', 'list')


def facts(root):
    """{'project', 'model', 'scenarios', 'copied_at'}, or None if the project has another source."""
    return read_json(Path(root) / MARK)


# ----------------------------------------------------------------------
# copying
# ----------------------------------------------------------------------

def _python_files(root):
    from .projects import SKIP_DIRS
    found = []
    for folder, folders, names in os.walk(root):
        folders[:] = sorted(d for d in folders if d not in SKIP_DIRS | LEFT_OUT and not d.startswith('.'))
        for name in sorted(names):
            path = Path(folder) / name
            if name.endswith('.py') and not name.startswith('.') and not path.is_symlink():
                found.append(path.relative_to(root).as_posix())
    return found


def create(project, target, model=None, scenarios=None):
    """Make the project ``target`` from the code of ``project`` (a projects.Project)."""
    from .projects import StudioError
    root, target = project.path.resolve(), Path(target)
    if is_spec_project(root):
        raise ProjectError('BAD_INPUT', 'This project already works with a specification')
    chosen = {}
    for kind, name in (('models', model), ('scenarios', scenarios)):
        name = name or next(iter(project.list_json(kind)), None)
        if name is None:
            raise ProjectError('BAD_INPUT', 'A model file and a scenarios file are needed')
        try:  # a file that cannot be read is reported before anything is copied
            chosen[kind] = (project.read_model if kind == 'models' else project.read_scenarios)(name)['file']
        except StudioError as error:
            raise ProjectError('BAD_INPUT', str(error)) from None
    code = _python_files(root)
    if not any(_functions((root / p).read_bytes())[0] for p in code):
        raise ProjectError('BAD_INPUT', 'This project has no Python code from which a specification could be written')
    files = [*chosen.values(), *code]
    if sum((root / p).stat().st_size for p in files) > MAX_BYTES:
        raise ProjectError('TOO_LARGE', 'The code and the two files are larger than 5 MB')
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ProjectError('BAD_INPUT', f'The folder {target} is not empty')
    for folder in ('docs/extraction', 'models', 'scenarios', 'papers', STATE):
        (target / folder).mkdir(parents=True)
    for path in files:
        copy = target / SOURCE / path
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / path, copy)
    write_json(target / MARK, {'project': project.name, 'model': f'{SOURCE}/{chosen["models"]}',
                               'scenarios': f'{SOURCE}/{chosen["scenarios"]}', 'copied_at': now()})


# ----------------------------------------------------------------------
# reading
# ----------------------------------------------------------------------

def _is_empty(node):
    """A function without a rule: nothing but a text, pass, ... or NotImplementedError."""
    return all(isinstance(s, ast.Pass) or isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)
               or isinstance(s, ast.Raise) and 'NotImplementedError' in ast.dump(s) for s in node.body)


def _functions(data):
    """([{'name', 'line_start', 'line_end'}], None), or ([], why Python cannot read the file)."""
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError) as error:
        return [], f'line {getattr(error, "lineno", None) or 1}: {getattr(error, "msg", error)}'
    found = []

    def look(body, prefix):
        for node in body:
            if isinstance(node, ast.ClassDef):
                look(node.body, f'{prefix}{node.name}.')
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not _is_empty(node):
                    start = min([node.lineno, *(d.lineno for d in node.decorator_list)])
                    found.append({'name': prefix + node.name, 'line_start': start, 'line_end': node.end_lineno})
            elif isinstance(node, (ast.If, ast.Try)):  # e.g. a function defined only if a package is there
                look([*node.body, *node.orelse], prefix)
    look(tree.body, '')
    return found, None


def _definition(path, clean):
    from .projects import StudioError
    try:
        return clean(json.loads(path.read_text(encoding='utf-8')))
    except (OSError, ValueError, StudioError) as error:
        raise ProjectError('BAD_INPUT', f'{path.name} cannot be read: {error}') from None


def scan(root, files):
    """What the code and the two files contain. ``files``: {path: hash} of those in use."""
    from .projects import clean_model, clean_scenarios
    root, known = Path(root), facts(root)
    for path in (known['model'], known['scenarios']):
        if path not in files:
            raise ProjectError('MAIN_FILE', f'{path} is needed: it says which agents and values the model has')
    model = _definition(root / known['model'], clean_model)
    scenarios = _definition(root / known['scenarios'], clean_scenarios)['scenarios']
    functions, unreadable = [], []
    for path in (p for p in files if p.endswith('.py')):
        found, problem = _functions((root / path).read_bytes())
        functions += [{'file': path, **f} for f in found]
        if problem:
            unreadable.append({'file': path, 'problem': problem})
    first = next(iter(scenarios.values()), {})
    return {'main': known['model'], 'read_files': dict(files), 'included_files': [], 'macros': {}, 'equations': [],
            'code': {'scenarios_file': known['scenarios'], 'functions': functions, 'unreadable': unreadable,
                     'agents': [{'name': name, 'class_name': a.get('agent_type', name), 'number': a['no_of_agents']}
                                for name, a in model['agents'].items()],
                     'spaces': [{'name': name, 'class_name': s.get('space_type', name)}
                                for name, s in model['spaces'].items()],
                     'schedule': model['schedule'], 'scenarios': list(scenarios),
                     'values': [{'part': part, 'owner': owner, 'name': name,
                                 **{k: v[k] for k in ('var_type', 'var_value', 'var_dist') if k in v}}
                                for part in ('scenario_variables', 'spaces_init', 'agents_init')
                                for owner, variables in first.get(part, {}).items()
                                for name, v in variables.items()]}}


# ----------------------------------------------------------------------
# comparing with the work of the document reader
# ----------------------------------------------------------------------

def file_findings(data):
    return [finding('IN-04', 'warning', f'Python cannot read {u["file"]}, {u["problem"]}. Its functions are not '
                    'counted, so compare it yourself', technical=u['file'])
            for u in data.get('code', {}).get('unreadable', [])]


def check_functions(data, located):
    """IN-11: every function of the code is explained. ``located``: [(file, first line, last line, item)].

    An item counts for a function if it begins inside it; one that covers a whole class says nothing
    about each of its functions.
    """
    places, left = {}, {}
    for file, start, _, item in located:
        if item['type'] in TELLING:
            places.setdefault(file, []).append(start)
    for f in data['code']['functions']:
        if not any(f['line_start'] <= line <= f['line_end'] for line in places.get(f['file'], ())):
            left.setdefault(f['file'], []).append(f'{f["name"]} (line {f["line_start"]})')
    return [finding('IN-11', 'blocking', f'{len(names)} functions of {file} are not in the inventory: '
                    + ', '.join(names), technical=file) for file, names in left.items()]


def check_specification(root, data):
    """IN-12: agents, numbers and parameters of the two files are in the specification, or the user is asked.

    The names of the code need not fit the format of the specification; the name in the code then
    stands in ``aliases``. What a question names is left to the user.
    """
    code, findings = scan(root, _in_use(root))['code'], []
    asked = {name for i in data['issues'] for name in i['items']}
    numbers = {}
    for a in code['agents']:  # two names may share a class
        if a['number']:
            numbers[a['class_name']] = numbers.get(a['class_name'], 0) + a['number']
    have = {a['class_name']: a for a in data['agents']}
    for name, number in numbers.items():
        if name in asked:
            continue
        if name not in have:
            findings.append(finding('IN-12', 'blocking', f'The agent type {name} of the model file is not in the '
                                    'specification, and no question names it'))
        elif have[name]['population']['value'] != number:
            findings.append(finding('IN-12', 'blocking', f'The model file has {number} agents of the type {name}, the '
                                    f'specification {have[name]["population"]["value"]}', [have[name]['id']]))
    variables = {}
    for v in data['variables']:
        for name in {v['code_name'], *v.get('aliases', [])}:
            variables.setdefault(name, []).append(v)
    for value in code['values']:
        name, found = value['name'], variables.get(value['name'], [])
        if name in asked:
            continue
        if not found:
            if value['part'] == 'scenario_variables':
                findings.append(finding('IN-12', 'blocking', f'The parameter {name} of the scenarios file is not in '
                                        'the specification, and no question names it'))
            continue
        number = value.get('var_value')
        if value.get('var_type') != 'deterministic' or isinstance(number, bool) or not isinstance(number, (int, float)):
            continue
        constants = [v['initial'].get('value') for v in found if v['initial']['type'] == 'constant']
        # the same name may belong to several owners, each with a value of its own
        if len(constants) == len(found) and not any(_equal(number, c) for c in constants):
            findings.append(finding('IN-12', 'blocking', f'{name} is {number} in the scenarios file, but '
                                    f'{constants[0]} in the specification', [v['id'] for v in found]))
    return findings


def _equal(a, b):
    return isinstance(b, (int, float)) and abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))


def _in_use(root):
    from . import documents
    return documents.sources(root)


def task(data):
    """What the document reader is told at the intake stage."""
    code = data['code']
    return (f'Build the inventory of the model whose Python code is in {SOURCE}/. There is no other document. Use the '
            f'skill read-code-model. In each location "document" is {data["main"]}, "format" is "code" and "file" is '
            f'the file with the lines. Values: {code["scenarios_file"]}. The program has listed {len(code["functions"])} '
            'functions with their lines, agent types, spaces, schedule and values in docs/extraction/scan.json, under '
            '"code"')
