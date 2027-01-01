"""Phases of a PhaseSchedule: are their agents, spaces and functions in the model and in the code?

The code of the project is read, not executed, so the check works while it is being written. It
follows the rules of ABMEcoSim (``normalize_phases`` and ``PhaseSchedule.check_model``), which
stop a run at its start, and also finds functions that need arguments, which stop it later.
"""
import ast
from pathlib import Path

import ABMEcoSim

KEYS = ('id', 'agents', 'space', 'order', 'parallel')
ORDERS = ('random', 'listed')
MOST = 999  # PhaseSchedule: priorities from -1000 to -2
NOT_CALLABLE = {'property', 'cached_property'}


class Code:
    """Classes of a project folder and their methods, also the inherited ones."""

    def __init__(self, root):
        self.classes, self.broken = {}, []
        root = Path(root)
        for package in ('agents', 'spaces', 'utils'):
            for path in sorted((root / package).rglob('*.py')):
                try:
                    tree = ast.parse(path.read_text(encoding='utf-8'))
                except (OSError, ValueError, SyntaxError):
                    self.broken.append(path.relative_to(root).as_posix())
                    continue
                for node in tree.body:
                    if isinstance(node, ast.ClassDef):
                        self.classes.setdefault(node.name, []).append((package, path, node))

    def find(self, name, package, path=None):
        """The class of this name: of the same file, else of the same package, else of any."""
        found = self.classes.get(name, [])
        return min(found, key=lambda c: (c[1] != path, c[0] != package), default=None)

    def methods(self, name, package):
        """({method: {'callable', 'arguments', 'own'}}, is every base class known), or None without the class."""
        start = self.find(name, package)
        if start is None or start[0] != package:
            return None
        found, complete, seen = {}, True, set()

        def add(entry):
            nonlocal complete
            place, path, node = entry
            if (path, node.name) in seen:
                return
            seen.add((path, node.name))
            for item in node.body:
                for method, facts in _members(item):
                    found.setdefault(method, facts)
            for base in node.bases:
                base_name = getattr(base, 'attr', getattr(base, 'id', ''))
                inner = self.find(base_name, place, path)
                if inner and inner[2] is not node:
                    add(inner)
                elif isinstance(framework := getattr(ABMEcoSim, base_name, None), type):
                    for method in dir(framework):
                        if callable(getattr(framework, method)):
                            found.setdefault(method, {'callable': True, 'arguments': False, 'own': False})
                elif base_name != 'object':
                    complete = False
        add(start)
        return found, complete


def _members(item):
    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
        marks = {getattr(d, 'attr', getattr(d, 'id', '')) for d in item.decorator_list}
        positional = [*item.args.posonlyargs, *item.args.args]
        needed = len(positional) - len(item.args.defaults) - ('staticmethod' not in marks)
        yield item.name, {
            'callable': not marks & (NOT_CALLABLE | {'setter', 'deleter'}),
            'arguments': needed > 0 or None in item.args.kw_defaults, 'own': True}
    elif isinstance(item, ast.Assign):  # e.g. produce = make
        for target in item.targets:
            if isinstance(target, ast.Name):
                yield target.id, {'callable': not isinstance(item.value, ast.Constant),
                                  'arguments': False, 'own': True}


def _entries(model, section, key):
    """{name: class} of the agents or spaces of a model that may be incomplete."""
    entries = model.get(section)
    return {name: d.get(key) or name for name, d in entries.items() if isinstance(d, dict)} \
        if isinstance(entries, dict) else {}


def check(root, model):
    """Findings of every PhaseSchedule of ``model``, and the functions to choose from.

    A finding has the schedule, the number of its phase from 0 (or None), a level ('error' stops a
    run, 'warning' could not be verified) and a message.
    """
    model = model if isinstance(model, dict) else {}
    code = Code(root)
    spaces = _entries(model, 'spaces', 'space_type')
    types = list(dict.fromkeys(_entries(model, 'agents', 'agent_type').values()))
    agent_methods = {t: code.methods(t, 'agents') for t in types if isinstance(t, str)}
    space_methods = {s: code.methods(c, 'spaces') for s, c in spaces.items() if isinstance(c, str)}
    findings = []
    schedules = model.get('schedule')
    for name, schedule in (schedules if isinstance(schedules, dict) else {}).items():
        if not isinstance(schedule, dict) or schedule.get('schedule_type') != 'PhaseSchedule':
            continue

        def report(number, message, level='error'):
            findings.append({'schedule': name, 'phase': number, 'level': level, 'message': message})

        phases = schedule.get('phases')
        if not isinstance(phases, list) or not phases:
            report(None, 'The schedule needs at least one phase')
            continue
        if len(phases) > MOST:
            report(None, f'The schedule can have at most {MOST} phases')
        for file in code.broken:
            report(None, f'The file {file} has an error and could not be read, so its classes are not known', 'warning')
        for number, phase in enumerate(phases):
            _check_phase(phase, spaces, agent_methods, space_methods,
                         lambda message, level='error', n=number: report(n, message, level))
    return {'findings': findings,
            'functions': {'agents': {t: _choices(m) for t, m in agent_methods.items()},
                          'spaces': {s: _choices(m) for s, m in space_methods.items()}}}


def _choices(methods):
    """Functions of the project that can be a phase."""
    return sorted(m for m, facts in (methods[0] if methods else {}).items()
                  if facts['own'] and facts['callable'] and not facts['arguments'] and not m.startswith('_')
                  and not m.startswith('commit_')
                  and m not in ('run_phase', 'prepare_run', 'start_run', 'end_period'))


def _check_phase(phase, spaces, agent_methods, space_methods, report):
    if not isinstance(phase, dict):
        report('A phase must be an object with id and agents or space')
        return
    unknown = [k for k in phase if k not in KEYS]
    if unknown:
        report(f'Unknown keys in this phase: {", ".join(unknown)}')
    name = phase.get('id')
    valid = isinstance(name, str) and name.isidentifier()
    if not valid:
        report('Choose the function of this phase' if name in (None, '') else
               f'"{name}" cannot be the name of a function')
    if ('agents' in phase) == ('space' in phase):
        report('A phase needs either agents or a space')
        return
    if 'space' in phase:
        if 'order' in phase or 'parallel' in phase:
            report('The order and parallel options are only for phases of agents')
        space = phase['space']
        if not isinstance(space, str) or space not in spaces:
            report(f'The model has no space {space}' if space else 'Choose the space of this phase')
            return
        methods = space_methods.get(space)
        if methods is None:
            report(f'The class {spaces[space]} is not in the code in spaces/')
            return
        runner = methods[0].get('run_phase')
        if runner is None:
            if methods[1]:
                report(f'The class {spaces[space]} must be a PhasedSpace')
            else:
                report(f'It could not be verified that {spaces[space]} is a PhasedSpace', 'warning')
        elif valid and not runner['own']:  # a class with its own run_phase may do without the method
            _check_method(name, spaces[space], methods, report)
        return
    types = [phase['agents']] if isinstance(phase['agents'], str) else phase['agents']
    if not isinstance(types, list) or not types:
        report('Choose the agents of this phase')
        return
    if len(set(map(str, types))) != len(types):
        report('An agent type is repeated in this phase')
    if phase.get('order', 'random') not in ORDERS:
        report('The order must be random or listed')
    parallel = phase.get('parallel', False)
    if not isinstance(parallel, bool):
        report('The parallel option must be true or false')
    for agent_type in dict.fromkeys(map(str, types)):
        if agent_type not in agent_methods:
            report(f'The model has no agent type {agent_type}')
            continue
        methods = agent_methods[agent_type]
        if methods is None:
            report(f'The class {agent_type} is not in the code in agents/')
        elif valid:
            _check_method(name, agent_type, methods, report)
            commit = methods[0].get(f'commit_{name}')
            if commit and commit['callable'] and not parallel:
                report(f'{agent_type} has the function commit_{name}, which is only called in a parallel phase')


def _check_method(name, class_name, methods, report):
    facts = methods[0].get(name)
    if facts is None:
        if methods[1]:
            report(f'The class {class_name} has no function {name}')
        else:
            report(f'The function {name} was not found in {class_name}, which has a base class from '
                   'outside the project', 'warning')
    elif not facts['callable']:
        report(f'{class_name}.{name} is a value, not a function that can be called')
    elif facts['arguments']:
        report(f'The function {class_name}.{name} needs arguments, but a phase calls it without any')
