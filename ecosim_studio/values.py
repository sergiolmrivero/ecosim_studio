"""Values that the user changes in the Model and Scenarios forms, or in the files themselves.

The specification is the source of populations, values, runs and periods; model.json and
scenarios.json are copies. A change in a form is therefore written to the specification, and
the files are made again from it. Calibrated values are the exception: they live in
scenarios.json, and the specification only notes that the user replaced one. See docs/05,
section 5.
"""
import copy
import json
from pathlib import Path

from . import generate, spec as specification, workflow
from .project import (STATE, ProjectError, backup, blocking, now, read_json, write_json,
                      write_text)
from .spec import Spec

MODEL, SCENARIOS = generate.CONFIG_FILES
LOG = f'{STATE}/log/values.jsonl'
STRUCTURE = ('{place} belongs to the structure of the model. Equations and code depend on it, so it is '
             'changed on the Specification tab')
MISSING = object()


def _clean(relative, data):
    from .projects import StudioError, clean_model, clean_scenarios
    try:
        return (clean_model if relative == MODEL else clean_scenarios)(copy.deepcopy(data))
    except (StudioError, KeyError, TypeError, AttributeError) as error:
        raise ProjectError('BAD_INPUT', f'This is not a valid file: {error}') from None


def differences(old, new, path=()):
    """[(path, old, new)]; an entry of a variable is compared as a whole."""
    whole = any(isinstance(d, dict) and 'var_type' in d for d in (old, new))
    if isinstance(old, dict) and isinstance(new, dict) and not whole:
        return [d for key in [*old, *(k for k in new if k not in old)]
                for d in differences(old.get(key, MISSING), new.get(key, MISSING), (*path, key))]
    return [] if old is not MISSING and new is not MISSING and old == new else [(path, old, new)]


def _get(data, path):
    for key in path:
        data = data.get(key, {}) if isinstance(data, dict) else {}
    return data


def _put(data, path, value):
    for key in path[:-1]:
        data = data.setdefault(key, {})
    if value is MISSING:
        data.pop(path[-1], None)
    else:
        data[path[-1]] = value


def variables(spec):
    """{(section, block, name): id} of the entries of a scenario."""
    found = {}
    for a in spec.data['agents']:
        for v in spec.variables_of(a['id']):
            found['agents_init', a['class_name'], v['code_name']] = v['id']
    for m in spec.data['markets']:
        for v in spec.variables_of(m['id']):
            found['spaces_init', m['space_name'], v['code_name']] = v['id']
    for v in spec.variables_of('model'):
        found['scenario_variables', 'Scenario', v['code_name']] = v['id']
    return found


class _Change:
    """Works the entries of one file into a copy of the specification."""

    def __init__(self, data, person):
        self.data, self.spec, self.person = data, Spec(data), person
        self.names, self.direct = variables(self.spec), []
        self.first = next((s['id'] for s in data['scenarios'] if s.get('baseline')),
                          data['scenarios'][0]['id'])

    def order(self, change):
        """The baseline first: its values hold for the other scenarios."""
        return change[0][0] == 'scenarios' and change[0][1] != self.first

    def apply(self, path, old, new):
        place = ' > '.join(map(str, path))
        if old is MISSING or new is MISSING:
            if path[0] == 'simulation_parameters' and path[1:] == ('parallel_runs',):
                return self.direct.append((path, new))
            raise ProjectError('BAD_INPUT', STRUCTURE.format(place=place))
        if path == ('simulation_parameters', 'parallel_runs'):
            self.direct.append((path, new))
        elif path[0] == 'agents' and path[2:] == ('no_of_agents',):
            self.population(path[1], new)
        elif path[0] == 'scenarios' and path[2] == 'scenario_parameters':
            self.parameter(path[1], path[3], new, place)
        elif path[0] == 'scenarios' and path[2:] in self.names:
            self.variable(path, self.names[path[2:]], old, new, place)
        else:
            raise ProjectError('BAD_INPUT', STRUCTURE.format(place=place))

    def population(self, prefix, number):
        agent = next(a for a in self.data['agents'] if a['prefix'] == prefix)
        if number < 1:
            raise ProjectError('BAD_INPUT', f'{agent["class_name"]}: at least one is needed')
        population = agent['population']
        for v in self.data['variables']:  # the number of agents as a parameter of equations
            if population.get('symbol') and v['symbol'] == population['symbol'] and \
                    v['initial'].get('value') == population['value']:
                v['initial']['value'] = number
                self.confirm(v)
        population['value'] = number
        self.confirm(population)

    def parameter(self, scenario, name, value, place):
        s = next(s for s in self.data['scenarios'] if s['id'] == scenario)
        kind = {'no_of_runs': 'runs', 'no_of_steps': 'periods'}.get(name)
        if kind:
            if not isinstance(value, int) or value < 1:
                raise ProjectError('BAD_INPUT', f'The number of {kind} must be a whole number, at least 1')
            s[kind] = value
            return
        if name.startswith(generate.CHANGE):
            owner, code, period = name[len(generate.CHANGE):].split('__')
            for change in s.get('changes', []):
                if change['variable'] == f'{owner}.{code}' and str(change.get('from_period')) == period:
                    change['value'] = {'type': 'constant', 'value': value}
                    return
        raise ProjectError('BAD_INPUT', STRUCTURE.format(place=place))

    def variable(self, path, name, old, new, place):
        v = self.spec.variables[name]
        if any(old.get(k) != new.get(k) for k in {*old, *new} - {'var_type', 'var_value', 'var_dist'}):
            raise ProjectError('BAD_INPUT', STRUCTURE.format(place=f'{place} (what is recorded)'))
        if new.get('var_type') == 'stochastic':
            if not isinstance(new.get('var_dist'), dict):
                raise ProjectError('BAD_INPUT', f'{v["description"]}: choose a distribution from the '
                                   'list. Expressions are not used in this project')
            value = {'type': 'distribution', 'dist': new['var_dist']}
        elif isinstance(new.get('var_value'), (int, float)):
            value = {'type': 'constant', 'value': new['var_value']}
        else:
            raise ProjectError('BAD_INPUT', f'{v["description"]} needs a number')
        initial, scenario = v['initial'], next(s for s in self.data['scenarios'] if s['id'] == path[1])
        if initial['type'] == 'calibrated':
            if value['type'] == 'constant' and not specification.in_bounds(value['value'],
                                                                            v.get('bounds', {})):
                raise ProjectError('BAD_INPUT', f'{v["description"]} would be outside its limits')
            self.direct.append((path, generate.variable_json(v, value)))
            initial['override'] = {'scenario': path[1], 'value': value, 'previous': _source(old),
                                   'at': now(), **({'by': self.person} if self.person else {})}
            return
        changes = scenario.setdefault('changes', [])
        entry = next((c for c in changes if c['variable'] == name and not c.get('from_period')), None)
        if path[1] != self.first or entry:
            if entry:
                changes.remove(entry)
            if path[1] == self.first or value != self.plain(initial):
                changes.append({'variable': name, 'value': value})
        elif initial['type'] == 'computed' and value['type'] == 'constant':
            initial['placeholder'] = value['value']
        else:
            before = initial.get('value')
            v['initial'] = value
            for a in self.data['agents']:
                p = a['population']
                if p.get('symbol') == v['symbol'] and p['value'] == before and v['kind'] == 'parameter':
                    p['value'] = value.get('value')
                    self.confirm(p)
        self.confirm(v)

    @staticmethod
    def plain(initial):
        return {'type': 'constant', 'value': initial['placeholder']} if initial['type'] == 'computed' \
            else initial

    @staticmethod
    def confirm(item):
        if 'provenance' in item:
            item['provenance']['status'] = 'confirmed'


def _source(entry):
    if entry.get('var_type') == 'stochastic':
        return {'type': 'distribution', 'dist': entry['var_dist']}
    return {'type': 'constant', 'value': entry.get('var_value')}


def save(root, relative, data, person=''):
    """Save a form. Returns what changed: [{'place', 'old', 'new'}]."""
    root = Path(root)
    if relative not in generate.CONFIG_FILES:
        raise ProjectError('BAD_INPUT', f'This project uses only {MODEL} and {SCENARIOS}')
    present = specification.load(root)
    if specification.effective_state(present) != 'approved':
        raise ProjectError('APPROVAL_REQUIRED', 'The specification has changes that are not approved yet. '
                           'Approve it first, or change the value there')
    disk = read_json(root / relative)
    if disk is None:
        raise ProjectError('FILE_MISSING', f'{relative} does not exist yet')
    old, new = _clean(relative, disk), _clean(relative, data)
    found = differences(old, new)
    if not found:
        return []
    updated = copy.deepcopy(present)
    change = _Change(updated, person.strip())
    for path, before, after in sorted(found, key=change.order):
        change.apply(path, before, after)
    problems = blocking(specification.check(updated))
    if problems:
        raise ProjectError('BAD_INPUT', f'This value cannot be used: {problems[0]["message"]}', problems)
    for path, value in change.direct:
        _put(disk, path, value)
    spec = Spec(updated)
    made = generate.model_json(spec) if relative == MODEL else generate.scenarios_json(spec, disk)[0]
    if relative == MODEL:
        made['simulation_parameters'] = disk.get('simulation_parameters', {})
    for path, _, after in found:
        have = _get(made, path)
        if isinstance(after, dict) and 'var_type' in after and have.get('var_type') == after['var_type']:
            have, after = _source(have), _source(after)  # the form keeps an unused value or distribution
        if after is not MISSING and have != after:
            raise ProjectError('BAD_INPUT', STRUCTURE.format(place=' > '.join(map(str, path))))
    valid = workflow.finished(root)
    if change.direct:
        backup(root, relative, 'config')
        write_json(root / relative, disk)
    specification.save_approved(root, present, updated)
    generate.write_configuration(root)
    generate.refresh_texts(root, spec)
    if 'check' in valid:
        write_json(root / workflow.CHECKED, updated)
    workflow.still_valid(root, {'check', 'approve', 'generate_config'} & set(valid))
    listed = [{'place': ' > '.join(map(str, p)), 'old': _shown(a), 'new': _shown(b)} for p, a, b in found]
    _note(root, relative, listed, person)
    return listed


def _shown(value):
    return None if value is MISSING else value


def _note(root, relative, changes, person):
    path = Path(root) / LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a', encoding='utf-8') as file:
        for change in changes:
            file.write(json.dumps({'time': now(), 'by': person, 'file': relative, **change},
                                  ensure_ascii=False) + '\n')


# ----------------------------------------------------------------------
# files changed outside the application
# ----------------------------------------------------------------------

def drift(root):
    """Entries that differ from what the program wrote: [{'file', 'path', 'place', 'known',
    'found', 'text'}]. ``path`` is None if the file cannot be read."""
    root, found = Path(root), []
    for relative in generate.CONFIG_FILES:
        base = read_json(root / generate.BASE / relative)
        if base is None:
            continue
        try:
            disk = read_json(root / relative)
        except ValueError as error:
            disk, problem = None, f'{relative} is not valid JSON: {error}'
        else:
            problem = f'{relative} is missing'
        if not isinstance(disk, dict):
            found.append({'file': relative, 'path': None, 'place': '', 'known': None, 'found': None,
                          'text': problem})
            continue
        for path, a, b in differences(base, disk):
            found.append({'file': relative, 'path': list(path), 'place': ' > '.join(map(str, path)),
                          'known': _shown(a), 'found': _shown(b),
                          'text': f'{relative}: {" > ".join(map(str, path))} was changed outside '
                                  'EcoSimStudio'})
    return found


def resolve_drift(root, take, person):
    """``take``: for each entry of ``drift``, in its order, 'file' or 'specification'."""
    root, entries = Path(root), drift(root)
    if len(take) != len(entries) or set(take) - {'file', 'specification'}:
        raise ProjectError('CONFLICT', 'The files were changed meanwhile. Look at them again')
    if not person.strip():
        raise ProjectError('BAD_INPUT', 'A decision needs the name of the person')
    for relative in dict.fromkeys(e['file'] for e in entries):
        base = read_json(root / generate.BASE / relative)
        wanted = copy.deepcopy(base)
        for entry, choice in zip(entries, take):
            if entry['file'] == relative and choice == 'file':
                if entry['path'] is None:
                    raise ProjectError('BAD_INPUT', f'{entry["text"]}. It can only be restored')
                gone = _get_or_missing(read_json(root / relative), entry['path'])
                _put(wanted, entry['path'], gone)
        before = (root / relative).read_text(encoding='utf-8') if (root / relative).is_file() else None
        backup(root, relative, 'config')
        write_json(root / relative, base)
        try:
            if wanted != base:
                save(root, relative, wanted, person)
        except ProjectError:
            if before is not None:
                write_text(root / relative, before)  # nothing is decided
            raise


def _get_or_missing(data, path):
    for key in path:
        if not isinstance(data, dict) or key not in data:
            return MISSING
        data = data[key]
    return data
