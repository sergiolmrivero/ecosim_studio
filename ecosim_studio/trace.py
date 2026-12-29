"""From an equation to its function, callers, tests, results and place in the document."""
import ast
import csv
import re
from pathlib import Path

from . import checks, corrections, generate, guard
from .checks import runs
from .project import INVENTORY, ProjectError, read_json
from .spec import Spec, load


def _sources(root, folder):
    for path in generate.code_files(root):
        if path.startswith(folder):
            source = (Path(root) / path).read_text(encoding='utf-8')
            try:
                yield path, source, generate.units(source)
            except SyntaxError:
                continue


def trace(root, name):
    """Everything about one equation."""
    root, data = Path(root), load(root)
    spec = Spec(data)
    equation = spec.equations.get(name)
    if equation is None:
        raise ProjectError('NOT_FOUND', f'There is no equation {name}')
    code, callers, tests = None, [], []
    for path, source, nodes in _sources(root, 'agents/'):
        for unit, node in nodes.items():
            place = {'path': path, 'unit': unit, 'line': node.lineno}
            if path.startswith('agents/equations/'):
                if generate.equation_of(node) == name:
                    code = {**place, 'source': generate.segment(source, node),
                            'written': not generate.is_stub(node),
                            'edited': unit in guard.edited_functions(root, path, source)}
            elif name in generate.used_items(spec, path, unit, node):
                callers.append(place)
    if code:
        code['outdated'] = any((p, u['name']) == (code['path'], code['unit'])
                               for p, u, _ in generate.changed_units(root, spec))
    for path, source, nodes in _sources(root, 'tests/'):
        for unit, node in nodes.items():
            if re.search(rf'^\s*Equation:\s*{re.escape(name)}\s*$', ast.get_docstring(node) or '', re.M):
                tests.append({'path': path, 'unit': unit, 'source': generate.segment(source, node)})
    inventory = read_json(root / INVENTORY)
    origin = next((i for i, e in corrections.links(inventory, data).items() if e == name), None)
    report = checks.latest(root)
    unit_group = next((g for g in (report or {}).get('groups', []) if g['group'] == 'unit'), None)
    findings = [f for g in (report or {}).get('groups', []) for f in g.get('findings', [])
                if name in f['items']]
    from . import workflow
    current = 'verify' in workflow.finished(root)
    return {'equation': equation, 'code': code, 'callers': callers, 'tests': tests, 'origin': origin,
            'findings': findings, 'tested': bool(unit_group and unit_group['result'] != 'not_run'),
            'current': current}


def tables(root, folder, run=None):
    """Balance sheet and flow matrix of a run: {'runs', 'run', 'tables': [{'name', 'rows'}]}."""
    paths = runs.table_paths(folder)
    if not paths:
        raise ProjectError('NOT_FOUND', 'This run has no accounting tables')
    run = run if run in paths else next(iter(paths))
    found = []
    for path in paths[run]:
        with open(path, encoding='utf-8', newline='') as file:
            found.append({'name': path.stem, 'rows': list(csv.reader(file))[:200]})
    return {'runs': list(paths), 'run': run, 'tables': found}
