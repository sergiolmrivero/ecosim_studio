"""Timed changes and past values (history) of the scenarios: would ABMEcoSim accept them?

The rules are those of ``Scenario.check_changes``, ``Scenario.history_lengths`` and
``Simulation._check_histories``, which stop a simulation before its first run. Here every problem is
reported, with its place, and the data may still be incomplete because it is being edited.
"""
from ABMEcoSim.scenario import Scenario

ENGINE = Scenario.ENGINE_PARAMETERS
CHANGE_KEYS = ('step', 'variable', 'value', 'agents', 'space')


def _dict(value):
    return value if isinstance(value, dict) else {}


def _whole(value, least):
    return isinstance(value, int) and not isinstance(value, bool) and value >= least


def _number(value, default):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def _entities(model, section, key):
    """{name: class} of the agents or spaces of the model."""
    return {name: d.get(key) or name for name, d in _dict(_dict(model).get(section)).items() if isinstance(d, dict)}


def check(data, model=None):
    """Findings of all scenarios. Each one has the scenario, a message and its place: ``change``
    (number in the list, from 0) or ``section``, ``entity`` and ``variable``.

    Without a model, the agent types and the names of spaces cannot be checked.
    """
    scenarios = {name: s for name, s in _dict(_dict(data).get('scenarios')).items() if isinstance(s, dict)}
    spaces = _entities(model, 'spaces', 'space_type')
    types = set(_entities(model, 'agents', 'agent_type').values())
    findings = []
    for name, scenario in scenarios.items():
        changes = scenario.get('changes')
        if changes is not None and not isinstance(changes, list):
            findings.append({'scenario': name, 'change': None, 'message': 'The changes must be a list'})
            continue
        for number, change in enumerate(changes or []):
            problem = _change_problem(change, scenario, spaces, types, bool(_dict(model)))
            if problem:
                findings.append({'scenario': name, 'change': number, 'message': problem})
    return {'findings': findings + _histories(scenarios, spaces)}


def _space_block(scenario, space, spaces):
    """(key in spaces_init, variables) of a space: by its name, else by its class."""
    init = _dict(scenario.get('spaces_init'))
    key = space if space in init else spaces.get(space, space)
    return key, _dict(init.get(key))


def _change_problem(change, scenario, spaces, types, with_model):
    if not isinstance(change, dict):
        return 'A change must be an object with step, variable and value'
    unknown = [k for k in change if k not in CHANGE_KEYS]
    if unknown:
        return f'Unknown keys in this change: {", ".join(unknown)}'
    step, variable = change.get('step'), change.get('variable')
    if not _whole(step, 0):
        return 'The period must be a whole number, 0 or more'
    if 'agents' in change and 'space' in change:
        return 'A change is of agents or of a space, not of both'
    if not isinstance(variable, str) or not variable:
        return 'Choose the variable that changes'
    if change.get('value') in (None, ''):
        return 'Give the new value'
    parameters = _dict(scenario.get('scenario_parameters'))
    if 'agents' in change:
        owner = change['agents']
        if with_model and owner not in types:
            return f'The model has no agent type {owner}'
        if variable not in _dict(_dict(scenario.get('agents_init')).get(owner)):
            return f'{variable} is not a variable of {owner} in this scenario'
    elif 'space' in change:
        owner = change['space']
        if with_model and owner not in spaces:
            return f'The model has no space {owner}'
        if variable not in _space_block(scenario, owner, spaces)[1]:
            return f'{variable} is not a variable of {owner} in this scenario'
    elif variable in ENGINE:
        return f'{variable} is read before the run starts and cannot change during it'
    elif variable not in parameters and not any(
            variable in _dict(group) for group in _dict(scenario.get('scenario_variables')).values()):
        return f'{variable} is not a parameter or a variable of this scenario'
    interval = _number(parameters.get('step_interval'), 1)
    periods = _number(parameters.get('no_of_steps'), 10)
    in_time = parameters.get('step_unit') == 'time'
    if (step * interval if in_time else step) >= periods:
        return f'The run ends before period {step}: the periods are counted from 0 and there are {periods}'
    if not in_time and interval and step % interval:
        return f'Period {step} is not executed, because the period interval is {interval}'
    if 'agents' not in change and parameters.get('reset_each_run') and _number(parameters.get('no_of_runs'), 1) > 1:
        option = 'reset_spaces_each_run' if 'space' in change else 'reset_scenario_each_run'
        if not parameters.get(option):
            return f'The new value would pass to the next replica. Select the scenario parameter {option}'
    return None


def _histories(scenarios, spaces):
    findings, seen = [], set()

    def report(name, section, entity, variable, message):
        if (name, section, entity, variable) not in seen:  # spaces of one class can share their variables
            seen.add((name, section, entity, variable))
            findings.append({'scenario': name, 'section': section, 'entity': entity, 'variable': variable,
                             'message': message})
    first, expected = None, {}
    for name, scenario in scenarios.items():
        for group, variables in _dict(scenario.get('scenario_variables')).items():
            for variable, definition in _dict(variables).items():
                if 'history' in _dict(definition):
                    report(name, 'scenario_variables', group, variable,
                           'Only variables of agents and spaces can keep past values')
        owners = {('agents_init', t): (t, _dict(v)) for t, v in _dict(scenario.get('agents_init')).items()}
        owners |= {('spaces_init', s): _space_block(scenario, s, spaces)
                   for s in spaces or _dict(scenario.get('spaces_init'))}
        keys = {(section, owner): entity for (section, owner), (entity, _) in owners.items()}
        found = {}
        for (section, owner), (entity, variables) in owners.items():
            for variable, definition in variables.items():
                if 'history' not in _dict(definition):
                    continue
                found[section, owner, variable] = definition['history']
                if not _whole(definition['history'], 1):
                    report(name, section, entity, variable,
                           'The number of past values must be a whole number, 1 or more')
        if first is None:
            first, expected = name, found
            continue
        for place in dict.fromkeys([*expected, *found]):
            if expected.get(place) != found.get(place):
                section, owner, variable = place
                report(name, section, keys.get((section, owner), owner), variable,
                       f'{owner}.{variable} keeps {found.get(place, 0)} past values here and '
                       f'{expected.get(place, 0)} in {first}. The number must be the same in every scenario')
    return findings
