"""Static checks ST-03 to ST-10: configuration and code are read, never run."""
import ast
import difflib
import re
from pathlib import Path

from . import generate
from .project import ProjectError, finding, read_json, schema_findings
from .spec import RESERVED, Spec, load

ALLOWED = {'math', 'statistics', 'random', 'itertools', 'functools', 'collections', 'dataclasses',
           'typing', 'enum', 'csv', 'json', 'datetime', 'pathlib', 'bisect', 'heapq', 'operator',
           'fractions', 'decimal', 'numpy', 'pandas', 'ABMEcoSim', 'agents', 'spaces', 'utils',
           'unittest', 'sys', '__future__'}
REFUSED_CALLS = {'eval', 'exec', 'compile', '__import__', 'open', 'input', 'breakpoint',
                 'globals', 'locals', 'vars', 'setattr', 'delattr', 'getattr'}
# generated behavior may only use sys in tests, to find the model
MATH_ONLY = {'math', 'numpy', 'agents', 'utils', '__future__'}
FINANCIAL_ACCESS = 'spaces/ledger.py'


def check_configuration(root, spec=None):
    """ST-01 to ST-04 for model.json and scenarios.json."""
    root = Path(root)
    spec = spec or Spec(load(root))
    findings, data = [], {}
    for name, relative in zip(('abmecosim-model', 'abmecosim-scenarios'), generate.CONFIG_FILES):
        try:
            data[name] = read_json(root / relative)
        except ValueError as error:
            findings.append(finding('ST-01', 'blocking', f'{relative} is not valid JSON: {error}'))
            continue
        if data[name] is None:
            raise ProjectError('FILE_MISSING', f'{relative} does not exist yet')
        findings += schema_findings(name, data[name])
    if findings:
        return findings
    model, scenarios = data['abmecosim-model'], data['abmecosim-scenarios']
    wanted = generate.model_json(spec)
    for part in ('agents', 'spaces'):
        for name, entry in wanted[part].items():
            have = model[part].get(name)
            if have is None:
                findings.append(finding('ST-03', 'blocking', f'{name} is missing in model.json'))
                continue
            for key in ('agent_type', 'space_type', 'no_of_agents'):
                if entry.get(key) != have.get(key):
                    findings.append(finding('ST-03', 'blocking', f'{name}: the specification says '
                                            f'{entry.get(key)}, model.json says {have.get(key)}',
                                            technical=key))
        for name in model[part].keys() - wanted[part].keys():
            findings.append(finding('ST-03', 'blocking', f'{name} is in model.json, but not in the '
                                    'specification'))
    if model['schedule'] != wanted['schedule']:
        findings.append(finding('ST-10', 'blocking', 'The order of events in model.json differs from '
                                'the specification', technical='schedule'))
    target, missing = generate.scenarios_json(spec, scenarios)
    for variable in missing:
        findings.append(finding('ST-03', 'blocking', f'{spec.variables[variable]["description"]} has '
                                'no value yet. It must be calibrated first', [variable]))
    wrong = _differences(target['scenarios'], scenarios['scenarios'], ())
    findings += [finding('ST-03', 'blocking', text) for text in wrong[:50]]
    return findings


def _differences(wanted, have, place):
    if isinstance(wanted, dict) and isinstance(have, dict):
        found = []
        for key in [*wanted, *(k for k in have if k not in wanted)]:
            here = (*place, key)
            if key not in have:
                found.append(f'scenarios.json lacks {" > ".join(here)}')
            elif key not in wanted:
                found.append(f'scenarios.json has {" > ".join(here)}, which the specification does '
                             'not define')
            elif key != 'description':
                found += _differences(wanted[key], have[key], here)
        return found
    if wanted != have:
        return [f'{" > ".join(place)}: the specification says {wanted}, scenarios.json says {have}']
    return []


# ----------------------------------------------------------------------
# code
# ----------------------------------------------------------------------

def check_code(root, spec=None, paths=None):
    """ST-02 and ST-04 to ST-10 for the generated code."""
    root = Path(root)
    spec = spec or Spec(load(root))
    findings, trees = [], {}
    fixed = generate.fixed_files(spec)
    files = generate.code_files(root)
    for path in files:
        text = (root / path).read_text(encoding='utf-8')
        try:
            trees[path] = ast.parse(text)
        except SyntaxError as error:
            findings.append(finding('ST-07', 'blocking', f'{path} contains a writing error and cannot '
                                    'be read by Python', technical=f'{path}:{error.lineno}: {error.msg}'))
            continue
        if path in fixed:
            if text != fixed[path]:
                code = 'ST-10' if path == generate.MODEL_DATA else 'ST-09'
                findings.append(finding(code, 'blocking', f'{path} is a fixed part of the model, but '
                                        'it differs from the specification or from its template',
                                        technical=path))
        else:
            findings += _allowed(path, trees[path])
    for path in fixed:
        if path not in files:
            findings.append(finding('ST-04', 'blocking', f'The fixed part {path} is missing'))
    findings += _classes(spec, trees)
    findings += _equations(spec, trees)
    for a in spec.data['agents']:
        path = f'agents/{a["id"]}.py'
        if path in trees:
            findings += _names_in_agent(spec, a, path, trees[path])
    for path, tree in trees.items():
        if path not in fixed and path != FINANCIAL_ACCESS and not path.startswith('tests/'):
            findings += _financial(spec, path, tree)
    if paths:
        findings = [f for f in findings if any(p in f.get('technical', '') + f['message']
                                               for p in paths)]
    return findings


def _at(path, node):
    return f'{path}:{getattr(node, "lineno", 1)}'


def _allowed(path, tree):
    """ST-07: imports and calls."""
    findings = []
    allowed = MATH_ONLY if path.startswith('agents/equations/') else ALLOWED
    if not path.startswith('tests/'):
        allowed = allowed - {'sys', 'unittest', 'csv', 'json', 'pathlib'}
    for node in ast.walk(tree):
        modules = []
        if isinstance(node, ast.Import):
            modules = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = [node.module or '']
            if node.level:
                modules = ['agents']
        for module in modules:
            if module.split('.')[0] not in allowed:
                findings.append(finding('ST-07', 'blocking', f'{path} uses the module "{module}", '
                                        'which model code may not use', technical=_at(path, node)))
        name = None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            name = node.func.id if node.func.id in REFUSED_CALLS else None
        elif isinstance(node, ast.Attribute):
            hidden = node.attr.startswith('__') and node.attr != '__init__'
            loads = node.attr in ('load', 'loadtxt', 'save', 'tofile', 'fromfile', 'ctypeslib',
                                  'read_pickle', 'to_pickle', 'f2py', 'create_var')
            name = node.attr if hidden or loads else None
        elif isinstance(node, ast.Name) and node.id.startswith('__') and node.id != '__name__' \
                and node.id not in ('__file__', '__all__'):
            name = node.id
        if name and not (path.startswith('tests/') and name in ('open', 'getattr')):
            findings.append(finding('ST-07', 'blocking', f'{path} uses "{name}", which model code may '
                                    'not use', technical=_at(path, node)))
    return findings


def imported_modules(root, spec):
    """Modules outside the model that generated code imports, shown before the first run."""
    found = set()
    for path in generate.code_files(root):
        for node in ast.walk(ast.parse((Path(root) / path).read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                found |= {a.name.split('.')[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                found.add(node.module.split('.')[0])
    return sorted(found - {'agents', 'spaces', 'utils'})


def _classes(spec, trees):
    """ST-04: each type and matching rule exists as a class."""
    findings = []
    have = {}
    for path, tree in trees.items():
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                have.setdefault(path.split('/')[0], set()).add(node.name)
    for folder, items in (('agents', spec.data['agents']), ('spaces', spec.data['markets'])):
        for item in items:
            if item['class_name'] not in have.get(folder, ()):
                findings.append(finding('ST-04', 'blocking', f'There is no code for {item["id"]} '
                                        f'(class {item["class_name"]})', [item['id']]))
    rules = trees.get('spaces/matching.py')
    known = set()
    for node in ast.walk(rules) if rules else ():
        if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') == 'RULES':
            known = {k.value for k in node.value.keys}
    for m in spec.data['markets']:
        if m['matching']['rule'] not in known:
            findings.append(finding('ST-04', 'blocking', f'{m["space_name"]}: the matching rule '
                                    f'"{m["matching"]["rule"]}" is not available in this version. '
                                    f'Available: {", ".join(sorted(known))}', [m['id']]))
    return findings


def _equations(spec, trees):
    """ST-05 (each equation once, with its inputs) and ST-06 (pure functions)."""
    findings, found = [], {}
    for path, tree in trees.items():
        if not path.startswith('agents/equations/') or path.endswith(('base.py', '__init__.py')):
            continue
        for cls in tree.body:
            if not isinstance(cls, ast.ClassDef):
                if isinstance(cls, ast.FunctionDef):
                    findings.append(finding('ST-05', 'blocking', f'"{cls.name}" is not part of an '
                                            'equation class', technical=_at(path, cls)))
                continue
            for node in cls.body:
                if not isinstance(node, ast.FunctionDef):
                    continue
                equation = generate.equation_of(node)
                if equation not in spec.equations:
                    findings.append(finding('ST-05', 'blocking', f'The function "{node.name}" names '
                                            f'no known equation ({equation or "no Equation: line"})',
                                            technical=_at(path, node)))
                    continue
                found.setdefault(equation, []).append((path, node))
                owner = Path(path).stem
                if equation != f'{owner}.{node.name}':
                    findings.append(finding('ST-05', 'blocking', f'{equation} is in the wrong place: '
                                            f'{owner}.{node.name}', [equation],
                                            technical=_at(path, node)))
                findings += _pure(spec.equations[equation], path, node)
    for equation, item in ((e['id'], e) for e in spec.coded_equations()):
        places = found.get(equation, [])
        if not places:
            findings.append(finding('ST-05', 'blocking', f'"{item["name"]}" has no function yet',
                                    [equation]))
        elif len(places) > 1:
            findings.append(finding('ST-05', 'blocking', f'"{item["name"]}" is written '
                                    f'{len(places)} times', [equation],
                                    technical=', '.join(_at(p, n) for p, n in places)))
        elif generate.is_stub(places[0][1]):
            findings.append(finding('ST-05', 'blocking', f'"{item["name"]}" is not written yet',
                                    [equation], technical=_at(*places[0])))
    return findings


def _pure(equation, path, node):
    findings = []

    def report(text, where):
        findings.append(finding('ST-06', 'blocking', f'The function of "{equation["name"]}" {text}. '
                                'It must depend only on its inputs', [equation['id']],
                                technical=_at(path, where)))
    arguments = [a.arg for a in node.args.args]
    if arguments != [i['name'] for i in equation['inputs']] or node.args.vararg or node.args.kwarg \
            or node.args.kwonlyargs or node.args.defaults:
        report('has other inputs than the specification', node)
    if [getattr(d, 'id', '') for d in node.decorator_list] != ['staticmethod']:
        report('is not a plain function (staticmethod)', node)
    for child in ast.walk(node):
        if isinstance(child, (ast.Global, ast.Nonlocal, ast.Yield, ast.YieldFrom, ast.Await)):
            report('keeps or shares a state', child)
        elif isinstance(child, ast.Attribute) and child.attr in ('floor', 'ceil'):
            report('rounds with Python\'s own function, which the last digit can mislead; '
                   'use utils.rounding', child)
        elif isinstance(child, ast.Attribute) and (
                child.attr in ('random', 'default_rng') or
                getattr(child.value, 'id', '') not in ('math', 'np', 'numpy', *arguments)
                and isinstance(child.value, ast.Name)):
            report(f'uses "{ast.unparse(child)}"', child)
        elif isinstance(child, (ast.Attribute, ast.Subscript)) and \
                isinstance(child.ctx, (ast.Store, ast.Del)):
            report('changes one of its inputs', child)
        elif isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) and \
                getattr(child.func.value, 'id', '') in arguments:
            report('calls a method of one of its inputs', child)
    return findings


def _names_in_agent(spec, agent, path, tree):
    """ST-08: names of variables; also missing phase methods."""
    findings = []
    variables = {v['code_name'] for v in spec.variables_of(agent['id'])}
    model = {v['code_name'] for v in spec.variables_of('model')} | {'no_of_steps', 'no_of_runs'}
    recorded = spec.records(agent['id'])
    lengths = spec.history()
    history = {v['code_name']: lengths.get(v['id'], 0) for v in spec.variables_of(agent['id'])}
    cls = next((n for n in tree.body if isinstance(n, ast.ClassDef)
                and n.name == agent['class_name']), None)
    if cls is None:
        return []
    methods = {n.name for n in cls.body if isinstance(n, ast.FunctionDef)}
    known = variables | methods | (RESERVED - {'model'})

    def unknown(name, options, node, whose):
        close = difflib.get_close_matches(name, options, 1)
        hint = f' Did you mean "{close[0]}"?' if close else ''
        findings.append(finding('ST-08', 'blocking', f'{whose} the variable "{name}", which the model '
                                f'does not define.{hint}', [agent['id']], technical=_at(path, node)))
    who = f'{agent["class_name"]} uses'
    for node in ast.walk(cls):
        if isinstance(node, ast.Attribute):
            text = ast.unparse(node.value)
            if text == 'self' and node.attr not in known and not node.attr.startswith('_'):
                unknown(node.attr, variables, node, who)
            elif text in ('self.economy', 'self.active_scenario'):
                if node.attr not in model:
                    unknown(node.attr, model, node, who)
                elif isinstance(node.ctx, (ast.Store, ast.Del)) and node.attr not in recorded:
                    findings.append(finding('ST-08', 'blocking', f'{agent["class_name"]} changes '
                                            f'"{node.attr}", a value of the whole economy',
                                            technical=_at(path, node)))
            elif isinstance(node.ctx, ast.Store) and text != 'self':
                findings.append(finding('ST-08', 'blocking', f'{agent["class_name"]} changes a value '
                                        f'of another part ({ast.unparse(node)})',
                                        technical=_at(path, node)))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and \
                ast.unparse(node.func.value) == 'self' and node.args and \
                all(isinstance(a, ast.Constant) for a in node.args):
            values = [a.value for a in node.args]
            if node.func.attr in ('past', 'past_values'):
                lag = values[-1] if len(values) > 1 else 1
                if values[0] not in variables:
                    unknown(values[0], variables, node, who)
                elif node.func.attr == 'past' and history[values[0]] < lag:
                    findings.append(finding('ST-08', 'blocking', f'{agent["class_name"]} needs '
                                            f'"{values[0]}" of {lag} periods ago, but the '
                                            f'specification keeps {history[values[0]]}',
                                            technical=_at(path, node)))
            elif node.func.attr == 'total' and len(values) > 1:
                theirs = {v['code_name'] for v in spec.variables_of(values[0])}
                if values[0] not in spec.agents or values[1] not in theirs:
                    unknown(f'{values[0]}.{values[1]}', theirs, node, who)
            elif node.func.attr == 'market' and values[0] not in spec.markets:
                unknown(values[0], spec.markets, node, who)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and \
                node.func.attr in ('settle', 'lend', 'repay', 'write_off') and node.args and isinstance(node.args[0], ast.Constant) \
                and node.args[0].value not in spec.transactions:
            unknown(node.args[0].value, spec.transactions, node, who)
        if isinstance(node, ast.Call) and re.search(r'\brandom\b.*seed|default_rng|Random$',
                                                    ast.unparse(node.func)):
            findings.append(finding('ST-08', 'blocking', f'{agent["class_name"]} starts its own random '
                                    'numbers, so results could not be repeated',
                                    technical=_at(path, node)))
    nodes = {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}
    for phase, _ in generate.agent_phases(spec, agent['id']):
        if phase['id'] not in nodes or generate.is_stub(nodes[phase['id']]):
            findings.append(finding('ST-04', 'blocking', f'{agent["class_name"]} has no behavior for '
                                    f'event {phase["order"]} ({phase["id"]}) yet', [phase['id']],
                                    technical=path))
    if 'traded' in nodes and generate.is_stub(nodes['traded']):
        findings.append(finding('ST-04', 'blocking', f'{agent["class_name"]} does not note its trades '
                                'yet', [agent['id']], technical=path))
    if 'grants' in nodes and generate.is_stub(nodes['grants']):
        findings.append(finding('ST-04', 'blocking', f'{agent["class_name"]} does not decide on loans '
                                'yet', [agent['id']], technical=path))
    findings += _formulas(agent, path, cls)
    return findings


def _formulas(agent, path, cls):
    """Warning for calculations of the model inside an agent class."""
    findings = []
    for node in ast.walk(cls):
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mult, ast.Div, ast.Pow)) and \
                'self.economy' in ast.unparse(node):
            findings.append(finding('ST-05', 'warning', f'{agent["class_name"]} calculates '
                                    f'"{ast.unparse(node)}" itself. A rule of the model should be an '
                                    'equation of the specification', [agent['id']],
                                    technical=_at(path, node)))
    return findings


def _financial(spec, path, tree):
    """ST-09: financial stocks are changed only by the ledger."""
    stocks = {}
    for v in spec.data['variables']:
        account = spec.account(v)
        if account and spec.instruments[account['instrument']]['kind'] == 'financial':
            stocks[v['code_name']] = v
    findings = []
    for node in ast.walk(tree):
        name = None
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del)):
            name = node.attr
        if name in stocks:
            findings.append(finding('ST-09', 'blocking', f'{path} changes "{name}" directly. Only a '
                                    'payment may change it, so that both sides are recorded',
                                    [stocks[name]['id']], technical=_at(path, node)))
    return findings
