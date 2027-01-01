"""Files that follow from an approved specification without a language model.

* configuration: models/model.json, scenarios/scenarios.json, config.json;
* fixed parts of the code (model_template/) and utils/model_data.py;
* skeletons: classes, names, arguments and documentation of equations, agents
  and markets. Their bodies are written by the code generator; until then each
  function stops with NotImplementedError and counts as unfinished.
"""
import ast
import io
import pprint
import re
import textwrap
import tokenize
from pathlib import Path

from . import __version__
from .project import (HERE, STATE, backup, digest, finding, read_json, write_json, write_text)
from .spec import SWITCHING_PRICES, Spec, require_approved

TEMPLATE = HERE / 'model_template'
MODEL_DATA = 'utils/model_data.py'
MANIFEST = f'{STATE}/manifest.json'
BASE = f'{STATE}/base'           # what the program or an agent last wrote
CONFIG_FILES = ('models/model.json', 'scenarios/scenarios.json')
REMOVED = ('agents/sequencer.py',)  # fixed parts of earlier versions; now PhaseSchedule of the framework
# observed variables that the templates calculate
MARKET_VARIABLES = {'traded_quantity': 'Quantity traded', 'unmet_demand': 'Demand not satisfied',
                    'unsold_supply': 'Supply not sold'}
ACCOUNT_VARIABLES = {'accounting_gap': 'Largest gap in the accounts of the period',
                     'gross_assets': 'Sum of all entries of the balance sheet'}
ECONOMY = 'Whole_Economy'  # space that records the observed values of the economy, if there are any
ECONOMY_FILE = 'spaces/economy_record.py'


def camel(name):
    return ''.join(part.capitalize() for part in name.split('_'))


def equations_class(owner):
    return f'{camel(owner)}Equations'


# ----------------------------------------------------------------------
# configuration
# ----------------------------------------------------------------------

def model_json(spec):
    spaces = {m['space_name']: {'space_type': m['class_name'], 'has_observer': True}
              for m in spec.data['markets']}
    spaces['National_Accounts'] = {'space_type': 'NationalAccounts', 'has_observer': True}
    if spec.recorded():
        spaces[ECONOMY] = {'space_type': 'EconomyRecord', 'has_observer': True}
    agents = {}
    for a in spec.data['agents']:
        places = {m['space_name']: True for m in spec.data['markets']
                  if a['id'] in m['demand_side'] + m['supply_side']}
        observed = any(v['observed'] for v in spec.variables_of(a['id']))
        agents[a['prefix']] = {'agent_type': a['class_name'],
                               'agent_spaces': {**places, 'National_Accounts': True},
                               'no_of_agents': a['population']['value'], 'has_observer': observed}
    return {'simulation_name': spec.data['metadata']['model_id'],
            'model_name': spec.data['metadata']['name'], 'simulation_parameters': {},
            'schedule': {'Period': {'schedule_type': 'PhaseSchedule', 'phase_log': True,
                                    'phases': [_phase_json(spec, p) for p in spec.phases]}},
            'spaces': spaces, 'agents': agents}


def _phase_json(spec, phase):
    """One phase of a period: the agents that act, in random order, or the space."""
    if phase['kind'] == 'agents':
        return {'id': phase['id'], 'agents': list(dict.fromkeys(
            spec.agents[a]['class_name'] for a in _actors(spec, phase)))}
    return {'id': phase['id'], 'space': spec.markets[phase['actors'][0]]['space_name']
            if phase['kind'] == 'market' else 'National_Accounts'}


def _actors(spec, phase):
    return [m for a in phase['actors'] for m in (spec.members(a) or [a])]


def keep_base(root):
    """Remember the configuration as written, to notice changes made outside the program."""
    for relative in CONFIG_FILES:
        if (Path(root) / relative).is_file():
            write_json(Path(root) / BASE / relative, read_json(Path(root) / relative))


def variable_json(variable, initial):
    """Entry of scenarios.json, or None for a calibrated value that is missing."""
    more = {'observed': variable['observed'], 'description': variable['description']}
    if initial['type'] == 'distribution':
        return {'var_type': 'stochastic', 'var_dist': initial['dist'], **more}
    if initial['type'] == 'calibrated':
        return None
    value = initial['value'] if initial['type'] == 'constant' else initial['placeholder']
    return {'var_type': 'deterministic', 'var_value': value, **more}


def during_run(change):
    """Is a change of a scenario made during the run? The others are initial values."""
    return bool(change.get('from_period')) and change['value']['type'] == 'constant'


def changes_json(spec, change):
    """Entries of ``changes`` in scenarios.json: one, or one for each type of a group."""
    owner, name = change['variable'].split('.')
    if owner == 'model':
        places = [{}]
    elif owner in spec.markets:
        places = [{'space': spec.markets[owner]['space_name']}]
    else:
        places = [{'agents': spec.agents[a]['class_name']} for a in spec.members(owner)]
    return [{'step': change['from_period'], **place, 'variable': name,
             'value': change['value']['value']} for place in places]


def scenarios_json(spec, existing=None):
    """(contents, ids of calibrated variables without a value)."""
    scenarios, missing, lengths = {}, set(), spec.history()
    for s in spec.data['scenarios']:
        old = (existing or {}).get('scenarios', {}).get(s['id'], {})
        parameters = {'no_of_runs': s['runs'], 'no_of_steps': s['periods'], 'step_unit': 'step',
                      'step_interval': 1, 'reset_each_run': True, 'reset_spaces_each_run': True,
                      # values of the economy start again too, and run n of every scenario
                      # draws the same random numbers
                      'reset_scenario_each_run': True, 'common_random_numbers': True}
        now = {c['variable']: c['value'] for c in s.get('changes', []) if not during_run(c)}
        later = [entry for c in s.get('changes', []) if during_run(c)
                 for entry in changes_json(spec, c)]

        def block(variables, *place):
            entries = {}
            for v in variables:
                entry = variable_json(v, now.get(v['id'], v['initial']))
                if entry is None:  # the calibrated value lives in the existing file
                    entry = old
                    for key in (*place, v['code_name']):
                        entry = entry.get(key, {})
                    if not entry:
                        missing.add(v['id'])
                        continue
                entry = {k: x for k, x in entry.items() if k != 'history'}
                if v['id'] in lengths and v['owner'] != 'model':  # past values are of agents and markets
                    entry['history'] = lengths[v['id']]
                entries[v['code_name']] = entry
            return entries

        def technical(names):
            return {n: {'var_type': 'deterministic', 'var_value': 0.0, 'observed': True,
                        'description': text} for n, text in names.items()}
        agents = {a['class_name']: block(spec.variables_of(a['id']), 'agents_init', a['class_name'])
                  for a in spec.data['agents']}
        scenarios[s['id']] = {
            'scenario_type': 'Scenario', 'scenario_parameters': parameters,
            **({'changes': later} if later else {}),
            'scenario_variables': {'Scenario': block(spec.variables_of('model'),
                                                     'scenario_variables', 'Scenario')},
            'spaces_init': {
                **{m['space_name']: {**block(spec.variables_of(m['id']), 'spaces_init',
                                             m['space_name']), **technical(MARKET_VARIABLES)}
                   for m in spec.data['markets']},
                'National_Accounts': technical(ACCOUNT_VARIABLES),
                **({ECONOMY: technical({v['code_name']: v['description'] for v in spec.recorded()})}
                   if spec.recorded() else {})},
            'agents_init': agents}
    return {'scenarios': scenarios}, sorted(missing)


def write_configuration(root):
    """Stage "generate configuration". Returns (paths written, missing variables)."""
    from .projects import write_config
    root = Path(root)
    spec = require_approved(root)
    written = []
    existing = read_json(root / CONFIG_FILES[1])
    scenarios, missing = scenarios_json(spec, existing)
    model = model_json(spec)
    old = read_json(root / CONFIG_FILES[0]) or {}
    if old.get('simulation_parameters'):  # technical options belong to model.json
        model['simulation_parameters'] = {k: v for k, v in old['simulation_parameters'].items()
                                          if k == 'parallel_runs'}
    for relative, data in zip(CONFIG_FILES, (model, scenarios)):
        if read_json(root / relative) != data:
            backup(root, relative, 'config')
            write_json(root / relative, data)
            written.append(relative)
    keep_base(root)
    for folder in ('runs', 'results', 'analisys', 'papers', 'calibration/requests',
                   'calibration/reports'):
        (root / folder).mkdir(parents=True, exist_ok=True)
    if not (root / 'config.json').is_file():
        write_config(root)
        written.append('config.json')
    return written, missing


# ----------------------------------------------------------------------
# fixed parts and data of the code
# ----------------------------------------------------------------------

def model_data(spec):
    """Contents of utils/model_data.py as a dictionary."""
    stocks, units = {}, {i: {} for i in spec.instruments}
    for a in spec.data['agents']:
        accounts = {}
        for v in spec.variables_of(a['id']):
            account = spec.account(v)
            if account:
                accounts[f'{account["instrument"]}.{account["side"]}'] = v['code_name']
                if account.get('unit_value'):
                    units[account['instrument']][a['class_name']] = spec.unit_value(a['id'], account)
        if accounts:
            stocks[a['class_name']] = accounts
    rows = {}
    for t in spec.data['transactions']:
        if t.get('kind', 'payment') != 'payment':
            continue  # loans and losses are no payments
        rows.setdefault(t['flow_row'], t['label'] if t['flow_row'] not in rows else None)
    return {
        'CLASSES': {a['id']: a['class_name'] for a in spec.data['agents']},
        # events of the national accounts: whose bankruptcies they carry out
        'ACCOUNTING_PHASES': {p['id']: _actors(spec, p) for p in spec.phases
                              if p['kind'] == 'accounting'},
        **({'RECORDED': [v['code_name'] for v in spec.recorded()]} if spec.recorded() else {}),
        'SECTORS': {a['class_name']: a['sector'] for a in spec.data['agents']},
        'SECTOR_ORDER': list(dict.fromkeys(a['sector'] for a in spec.data['agents'])),
        'INSTRUMENTS': {i['id']: {'label': i['label'], 'kind': i['kind'],
                                  'issuers': i.get('issuers', []), 'unit_value': units[i['id']],
                                  'duration': i.get('contract', {}).get('duration')}
                        for i in spec.data['instruments']},
        'STOCKS': stocks,
        'FLOW_ROWS': rows,
        'TRANSACTIONS': {t['id']: {
            'label': t['label'], 'kind': t.get('kind', 'payment'), 'instrument': t['instrument'], 'flow_row': t['flow_row'],
            'payer_account': t.get('payer_account', 'current'),
            'receiver_account': t.get('receiver_account', 'current'),
            'shortage': t.get('if_insufficient_funds', 'refuse'), 'effects': t['effects']}
            for t in spec.data['transactions']},
        'BANKRUPTCY': {a['class_name']: _bankruptcy(a['bankruptcy']) for a in spec.data['agents']
                       if a.get('bankruptcy')},
        'MARKETS': {m['id']: {
            'space': m['space_name'], 'demand': m['demand_side'], 'supply': m['supply_side'],
            'rule': m['matching']['rule'],
            'partners_observed': m['matching'].get('partners_observed'),
            'better_offer': m['matching'].get('better_offer', 'lower'),
            'keeps_partner': m['matching'].get('keeps_partner',
                                               m['matching']['rule'] == 'partner_switching'),
            'observed_per': m['matching'].get('observed_per', 'buyer'),
            'switching': _switching(spec, m),
            'demand_order': m.get('rationing', {}).get('demand_order', 'random'),
            'residual_demand': m.get('rationing', {}).get('residual_demand', 'try_observed_partners'),
            'price_rule': m['price_rule'],
            'budget_limited': m.get('rationing', {}).get('budget_limited', False),
            'loan': spec.loan_of(m),
            'settled_at_once': [t for t in spec.settled_at_once(m) if t != spec.loan_of(m)]} for m in spec.data['markets']},
    }


def _bankruptcy(rule):
    collateral, capital = rule.get('collateral'), rule.get('capital_ratio')
    return {**{k: rule.get(k) for k in ('when', 'claims', 'write_off', 'owners', 'rescue', 'repayment')},
            'collateral': collateral and (collateral['instrument'], collateral['recovery']),
            'capital_ratio': capital and (capital['ratio'], capital['assets'])}


def _switching(spec, market):
    """Where the market finds its switching equation. The prices are those of two offers."""
    equation = spec.equations.get(market['matching'].get('switching_equation'))
    if equation is None or market['matching']['rule'] != 'partner_switching':
        return None
    owner, name = equation['id'].split('.')
    result = equation['output']['variable']
    return {'class': equations_class(owner), 'function': name,
            'result': result.split('.')[1] if result.split('.')[0] == market['id'] else None,
            'inputs': {i['name']: None if i['name'] in SWITCHING_PRICES else i['variable']
                       for i in equation['inputs']}}


def model_data_source(spec):
    parts = ['"""Data of this model, copied from docs/model_spec.json. Do not edit."""\n']
    for name, value in model_data(spec).items():
        parts.append(f'{name} = {pprint.pformat(value, width=96, sort_dicts=False)}\n')
    return '\n'.join(parts)


def _doc(text, indent):
    """Text that is safe inside a docstring with r-prefix."""
    lines = text.replace('"""', "'''").rstrip('\\').split('\n')
    return f'\n{indent}'.join(lines)


def equation_skeleton(spec, equation):
    arguments = ', '.join(i['name'] for i in equation['inputs'])
    lines = [f'{equation["name"]}.', '', f'    {equation["latex"]}', '']
    for i in equation['inputs']:
        v = spec.variables.get(i.get('variable'))
        when = {0: '', 1: ', last period'}.get(i.get('lag', 0), f', {i.get("lag")} periods ago')
        over = f', sum over {i["over"]}' if i.get('over') else ''
        lines.append(f'{i["name"]}: ' + (f'{v["description"]}{when}{over} [{v["unit"]}]' if v
                                         else 'random number, drawn by the agent'))
    lines += ['', f'Equation: {equation["id"]}']
    name = equation['id'].split('.')[1]
    return (f'    @staticmethod\n    def {name}({arguments}):\n        r"""'
            + _doc('\n'.join(lines), '        ').replace('        \n', '\n')
            + f'\n        """\n        raise NotImplementedError({equation["id"]!r})\n')


def action_text(spec, action):
    if action['uses'] == 'equation' and 'ref' in action:
        return f'{spec.equations[action["ref"]]["name"]}: {action["ref"]}'
    if action['uses'] == 'transaction' and 'ref' in action:
        return f'Payment "{spec.transactions[action["ref"]]["label"]}": {action["ref"]}'
    return action.get('note') or action.get('ref', '')


def agent_phases(spec, agent_id):
    """[(phase, is it a market phase)] in which an agent type needs a method."""
    found = []
    for p in spec.phases:
        if p['kind'] == 'agents' and agent_id in [m for a in p['actors'] for m in spec.members(a)]:
            found.append((p, False))
        elif p['kind'] == 'market':
            market = spec.markets[p['actors'][0]]
            if agent_id in market['demand_side'] + market['supply_side']:
                found.append((p, True))
    return found


def _paid_when(spec, market):
    """Says when trades are paid, so that nobody pays them twice."""
    at_once = spec.settled_at_once(market)
    later = [t for t in market['settlement'] if t not in at_once]
    text = [f'Paid at each trade: {", ".join(at_once)}.'] if at_once else []
    text += [f'Not paid here, because a later event pays: {", ".join(later)}.'] if later else []
    return '\n\n    ' + '\n    '.join(text) + '\n    '


def skeletons(spec):
    """{path: source} of equations, agents, markets, start file and README."""
    files = {}
    owners = {}
    for e in spec.coded_equations():
        owners.setdefault(e['owner'], []).append(e)
    for a in spec.data['agents']:
        owners.setdefault(a['id'], [])
        if a.get('base'):
            owners.setdefault(a['base'], [])
    for owner, equations in owners.items():
        base = spec.agents.get(owner, {}).get('base')
        parent, module = ((equations_class(base), base) if base else ('Equations', 'base'))
        body = '\n'.join(equation_skeleton(spec, e) for e in equations) or '    pass\n'
        files[f'agents/equations/{owner}.py'] = (
            f'"""Equations: {owner.replace("_", " ")}."""\nimport math  # noqa: F401\n\n'
            f'from agents.equations.{module} import {parent}\n'
            f'from utils.rounding import ceil, floor  # noqa: F401\n\n\n'
            f'class {equations_class(owner)}({parent}):\n'
            f'    """Equations of the specification, one function each."""\n\n{body}')
    imports = [f'from agents.equations.{o} import {equations_class(o)}' for o in sorted(owners)]
    files['agents/equations/__init__.py'] = '"""Equations of the model."""\n' + '\n'.join(imports) + '\n'

    for a in spec.data['agents']:
        lines = [f'"""{a["class_name"]}: {a.get("role", "")}"""',
                 f'from agents.equations.{a["id"]} import {equations_class(a["id"])} as equations',
                 'from agents.model_agent import ModelAgent', '', '',
                 f'class {a["class_name"]}(ModelAgent):', f'    """{a.get("role") or a["class_name"]}',
                 '', '    Variables:']
        lines += [f'        {v["code_name"]}: {v["description"]} [{v["unit"]}]'
                  for v in spec.variables_of(a['id'])]
        lines += ['    """']
        phases = agent_phases(spec, a['id'])
        for p, is_market in phases:
            what = [f'Event {p["order"]}.']
            if is_market:
                m = spec.markets[p['actors'][0]]
                side = 'demand' if a['id'] in m['demand_side'] else 'offer'
                what.append(f'Place the {side} in the market {m["id"]}.')
            else:
                what += [t for t in (action_text(spec, x) for x in p['actions']
                                     if x.get('actor', a['id']) == a['id']) if t]
            text = _doc('\n'.join(what), '        ')
            lines += ['', f'    def {p["id"]}(self):', f'        """{text}', '        """',
                      f'        raise NotImplementedError({a["id"] + "." + p["id"]!r})']
        if any(m for _, m in phases):
            lines += ['', '    def traded(self, market, quantity, price, partner, bought):',
                      '        """Note the result of one trade."""',
                      f'        raise NotImplementedError({a["id"] + ".traded"!r})']
        if any(m and spec.loan_of(spec.markets[p['actors'][0]]) and
               a['id'] in spec.markets[p['actors'][0]]['supply_side'] for p, m in phases):
            lines += ['', '    def grants(self, market, borrower, amount, rate):',
                      '        """The amount lent to a borrower who asks for ``amount``; 0 refuses."""',
                      f'        raise NotImplementedError({a["id"] + ".grants"!r})']
        files[f'agents/{a["id"]}.py'] = '\n'.join(lines) + '\n'
    classes = {a['class_name']: a['id'] for a in spec.data['agents']}
    files['agents/__init__.py'] = (
        '"""Agent classes, found by the framework by their names."""\n'
        + '\n'.join(f'from agents.{m} import {c}' for c, m in classes.items())
        + f'\n\n__all__ = {list(classes)!r}\n')
    for m in spec.data['markets']:
        files[f'spaces/{m["id"]}.py'] = (
            f'"""{m["space_name"]}: market for {m["good"]}."""\nfrom spaces.market import Market\n\n\n'
            f'class {m["class_name"]}(Market):\n    """Rules are in utils/model_data.py; add only '
            f'what this market does differently.{_paid_when(spec, m)}"""\n\n'
            f'    market_id = {m["id"]!r}\n')
    spaces = {m['class_name']: m['id'] for m in spec.data['markets']}
    spaces['NationalAccounts'] = 'national_accounts'
    if spec.recorded():
        spaces['EconomyRecord'] = 'economy_record'
    files['spaces/__init__.py'] = (
        '"""Markets and accounts, found by the framework by their names."""\n'
        + '\n'.join(f'from spaces.{m} import {c}' for c, m in spaces.items())
        + f'\n\n__all__ = {list(spaces)!r}\n')
    files['tests/test_equations.py'] = equation_tests(spec)
    return files


def equation_tests(spec):
    """Unit tests from the hand-computed examples of the specification."""
    lines = ['"""Values calculated by hand in the specification."""', 'import sys', 'import unittest',
             'from pathlib import Path', '',
             'sys.path.insert(0, str(Path(__file__).resolve().parent.parent))', '',
             'from agents import equations  # noqa: E402', '', '',
             'class EquationExamples(unittest.TestCase):',
             '    def check(self, result, expected):',
             '        self.assertLessEqual(abs(result - expected), 1e-5 * max(1, abs(expected)))']
    for e in spec.coded_equations():
        owner, name = e['id'].split('.')
        if e['examples']:
            lines += ['', f'    def test_{owner}_{name}(self):',
                      f'        """Equation: {e["id"]}"""']
        for example in e['examples']:
            inputs = ', '.join(f'{k}={v!r}' for k, v in example['inputs'].items())
            note = f'  # {" ".join(example["note"].split())}' if example.get('note') else ''
            lines += [f'        self.check(equations.{equations_class(owner)}.{name}({inputs}),'
                      f' {example["expected"]!r}){note}']
    return '\n'.join([*lines, '', '', "if __name__ == '__main__':", '    unittest.main()', ''])


def start_file(spec):
    return f'''"""Runs all scenarios of the model: python {spec.data["metadata"]["model_id"]}.py [seed]"""
import sys
from pathlib import Path

from ABMEcoSim import Simulation

if __name__ == '__main__':
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else {spec.data["scenarios"][0]["seed"]}
    folder = str(Path(__file__).resolve().parent) + '/'
    Simulation(folder, clean_run=False, seed=seed).execute_simulation()
'''


def readme(spec):
    meta = spec.data['metadata']
    agents = '\n'.join(f'| {a["class_name"]} | {a["population"]["value"]} | {a.get("role", "")} |'
                       for a in spec.data['agents'])
    phases = '\n'.join(f'{p["order"]}. {p["id"].replace("_", " ")}' for p in spec.phases)
    return f'''# {meta["name"]}

{meta.get("description", "")}

Generated by EcoSimStudio {__version__} from the specification `docs/model_spec.json`.

## Agents

| Type | Number | Role |
|---|---|---|
{agents}

## Order of events in one {meta["period"]["unit"]}

{phases}

## Running

```bash
pip install "ABMEcoSim>=0.4.0,<0.5"
python {meta["model_id"]}.py 1        # 1 is the seed of the random numbers
python -m unittest discover -s tests
```

`results/sfc/` holds the balance sheet and the transaction flow matrix of every run, for the first
and the last period.

## License

This model imports ABMEcoSim, which is licensed under GPL-3.0. If you distribute the model, distribute
its source code under the GPL-3.0 too. Using it yourself creates no such duty. Results, tables and
figures are not affected.
'''


# ----------------------------------------------------------------------
# writing, and what is still unfinished
# ----------------------------------------------------------------------

def fixed_files(spec):
    files = {p.relative_to(TEMPLATE).as_posix(): p.read_text(encoding='utf-8')
             for p in sorted(TEMPLATE.rglob('*.py'))}
    if not spec.recorded():
        del files[ECONOMY_FILE]
    files[MODEL_DATA] = model_data_source(spec)
    return files


def units(source):
    """{'Class.method' or 'function': node} of a Python source."""
    found = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef):
            found[node.name] = node
        elif isinstance(node, ast.ClassDef):
            found.update({f'{node.name}.{n.name}': n for n in node.body
                          if isinstance(n, ast.FunctionDef)})
    return found


def segment(source, node):
    """Text of a function with its decorators."""
    start = min([node.lineno, *(d.lineno for d in node.decorator_list)]) - 1
    return '\n'.join(source.split('\n')[start:node.end_lineno])


def remarks(text):
    """The comments of a function. Python's syntax tree does not contain them."""
    lines = io.StringIO(textwrap.dedent(text) + '\n').readline
    return [t.string for t in tokenize.generate_tokens(lines) if t.type == tokenize.COMMENT]


def splice(source, name, text):
    """The source with one function replaced; an empty ``text`` removes it."""
    node = units(source)[name]
    start = min([node.lineno, *(d.lineno for d in node.decorator_list)]) - 1
    lines = source.split('\n')
    if text:
        return '\n'.join([*lines[:start], *text.rstrip('\n').split('\n'), *lines[node.end_lineno:]])
    cls = next((c for c in ast.parse(source).body if isinstance(c, ast.ClassDef)
                and c.name == name.split('.')[0]), None)
    alone = cls is not None and len(cls.body) == 1
    before, after = lines[:start], lines[node.end_lineno:]
    while not alone and before and not before[-1].strip():
        before.pop()
    return '\n'.join([*before, *(['    pass'] if alone else []), *after]).rstrip('\n') + '\n'


def is_stub(node):
    """True while the body is the placeholder of the skeleton."""
    last = node.body[-1]
    return (isinstance(last, ast.Raise) and isinstance(last.exc, ast.Call)
            and getattr(last.exc.func, 'id', '') == 'NotImplementedError')


def unfinished(root):
    """['agents/firm.py: Firm.production', ...] in the order of work."""
    found = []
    for path in code_files(root):
        try:
            nodes = units((Path(root) / path).read_text(encoding='utf-8'))
        except SyntaxError:
            found.append(f'{path}: cannot be read')
            continue
        found += [f'{path}: {name}' for name, node in nodes.items() if is_stub(node)]
    order = ('agents/equations/', 'agents/', 'spaces/')
    return sorted(found, key=lambda p: next((i for i, o in enumerate(order) if p.startswith(o)), 9))


def code_files(root):
    root = Path(root)
    return sorted(p.relative_to(root).as_posix() for folder in ('agents', 'spaces', 'utils', 'tests')
                  for p in (root / folder).rglob('*.py') if '__pycache__' not in p.parts)


def write_skeleton(root):
    """Fixed parts and skeletons. Existing functions with a body are never replaced.

    Returns {'written': paths, 'findings': [...]}; a function of an existing file
    whose equation got other inputs is reported, not changed.
    """
    from .guard import keep_edits
    root = Path(root)
    spec = require_approved(root)
    keep_edits(root)
    manifest = {f['path']: f for f in (read_json(root / MANIFEST) or {}).get('files', [])}
    written, findings = [], []

    def put(path, source, by):
        target = root / path
        old = target.read_text(encoding='utf-8') if target.is_file() else None
        if old is not None and old != source:
            known = manifest.get(path, {}).get('written')
            if known != digest(old) and by == 'template':
                backup(root, path, 'template')
                findings.append(finding('ST-10', 'warning', f'{path} is a fixed part and had been '
                                        'changed by hand; the changed file is in .studio_backups/'))
        if old != source:
            write_text(target, source)
            written.append(path)
        manifest[path] = {'path': path, 'written_by': by, 'written': digest(source),
                          'units': manifest.get(path, {}).get('units', [])}

    for path in REMOVED:
        if (root / path).is_file():
            backup(root, path, 'template')
            (root / path).unlink()
            written.append(path)
    for path, source in fixed_files(spec).items():
        put(path, source, 'template')
    for path, source in {**skeletons(spec), 'README.md': readme(spec),
                         f'{spec.data["metadata"]["model_id"]}.py': start_file(spec)}.items():
        target = root / path
        if not target.is_file():
            put(path, source, 'code-generator' if path.startswith(('agents/', 'spaces/'))
                and not path.endswith('__init__.py') else 'template')
        elif path.endswith('__init__.py') or path == 'tests/test_equations.py':
            put(path, source, 'template')
        elif path.endswith('.py') and path.startswith('agents/'):
            merged = _add_missing(target.read_text(encoding='utf-8'), source)
            if merged != target.read_text(encoding='utf-8'):
                backup(root, path, 'code')
                put(path, merged, 'code-generator')
    save_manifest(root, spec, manifest)
    written += _reset_changed(root, spec) + refresh_texts(root, spec)
    return {'written': written, 'findings': findings}


def refresh_texts(root, spec):
    """README and start file name populations and the seed; a changed one of the user is kept."""
    root, manifest = Path(root), read_json(Path(root) / MANIFEST) or {'files': []}
    written = []
    for path, text in (('README.md', readme(spec)),
                       (f'{spec.data["metadata"]["model_id"]}.py', start_file(spec))):
        entry = next((f for f in manifest['files'] if f['path'] == path), None)
        old = (root / path).read_text(encoding='utf-8') if (root / path).is_file() else None
        if entry and old is not None and old != text and entry['written'] == digest(old):
            write_text(root / path, text)
            entry['written'] = digest(text)
            written.append(path)
    if written:
        write_json(root / MANIFEST, manifest)
    return written


def _reset_changed(root, spec):
    """Functions of changed equations become stubs again; those of removed items go away.

    Functions that the user has edited are left alone (see revision.py), and so are functions
    that only call a changed equation: an agent adapts them.
    """
    changed, new = [], skeletons(spec)
    for path, unit, removed in changed_units(root, spec):
        if unit['edited'] or not (removed or path.startswith('agents/equations/')):
            continue
        source = (root / path).read_text(encoding='utf-8')
        text = '' if removed else segment(new[path], units(new[path])[unit['name']])
        backup(root, path, 'code')
        write_text(root / path, splice(source, unit['name'], text))
        save_manifest(root, spec, only=path)
        changed.append(path)
    return sorted(set(changed))


def _add_missing(old, new):
    """Append to a class the functions that the skeleton has and the file has not."""
    try:
        have = units(old)
    except SyntaxError:
        return old
    lines = new.split('\n')
    for name, node in units(new).items():
        if name not in have and '.' in name:
            start = min([node.lineno, *(d.lineno for d in node.decorator_list)]) - 1
            old = old.rstrip('\n') + '\n\n' + '\n'.join(lines[start:node.end_lineno]) + '\n'
    return old


def equation_of(node):
    match = re.search(r'^\s*Equation:\s*(\S+)\s*$', ast.get_docstring(node) or '', re.MULTILINE)
    return match and match.group(1)


def used_items(spec, path, name, node):
    """{item of the specification: fingerprint} of what a function depends on.

    A function that implements an item depends on all that defines it. A function that only
    uses the item depends on its interface: inputs with their lags, output, payer and receiver.
    """
    folder, _, module = path.removesuffix('.py').rpartition('/')
    if folder == 'agents/equations':
        e = spec.equations.get(equation_of(node))
        return {e['id']: digest([e['inputs'], e['output'], e['cases'], e['latex']])} if e else {}
    if folder == 'tests':
        return _described_items(spec, node)
    found = {}
    if folder == 'spaces' and module in spec.markets:
        found[module] = digest({k: v for k, v in spec.markets[module].items() if k != 'provenance'})
    if folder != 'agents' or module not in spec.agents:
        return found
    for phase, _ in agent_phases(spec, module):
        if phase['id'] == name.split('.')[-1]:
            found[phase['id']] = digest([phase['kind'], [
                [a['uses'], a.get('ref'), a.get('note')] for a in phase['actions']
                if a.get('actor', module) == module]])
    owners = [o for o in (module, spec.agents[module].get('base')) if o]
    for part in ast.walk(node):
        if isinstance(part, ast.Attribute) and getattr(part.value, 'id', '') == 'equations':
            for e in (spec.equations.get(f'{o}.{part.attr}') for o in owners):
                if e:
                    found[e['id']] = digest([e['inputs'], e['output']])
        elif isinstance(part, ast.Constant) and isinstance(part.value, str):
            if part.value in spec.transactions:
                t = spec.transactions[part.value]
                found[t['id']] = digest([t['payer'], t['receiver'], t['amount']])
            elif part.value in spec.markets:
                m = spec.markets[part.value]
                found[m['id']] = digest([m['demand_side'], m['supply_side'], m['price_rule'],
                                         spec.settled_at_once(m)])
    return found


def _described_items(spec, node):
    """Equations and phases that a test names in its docstring, with what they calculate."""
    def meaning(e):
        return [e['inputs'], e['output'], e['cases']]
    found, phases = {}, {p['id']: p for p in spec.phases}
    for name in re.findall(r'\w+(?:\.\w+)?', ast.get_docstring(node) or ''):
        if name in spec.equations:
            found[name] = digest(meaning(spec.equations[name]))
        elif name in phases:
            actions = phases[name]['actions']
            found[name] = digest([[[a['uses'], a.get('ref')] for a in actions],
                                  [meaning(spec.equations[a['ref']]) for a in actions
                                   if a['uses'] == 'equation' and a.get('ref') in spec.equations]])
    return found


def describe_old_tests(root, spec):
    """Manifests before version 0.5.1 do not say what a test describes; ``spec`` is the
    specification for which the tests were written."""
    path = Path(root) / MANIFEST
    manifest = read_json(path) or {'files': []}
    names = {f'{f["path"]}: {u["name"]}' for f in manifest['files'] for u in f['units']
             if f['path'].startswith('tests/') and not u['depends_on']
             and (Path(root) / f['path']).is_file()}
    if names:
        record_use(root, spec, names)


def outdated_tests(root, spec):
    """['tests/test_more.py: More.test_output', ...]: tests by Claude whose items have changed.

    A test that the user wrote or edited is never set aside.
    """
    found = []
    for file in (read_json(Path(root) / MANIFEST) or {'files': []})['files']:
        path = file['path']
        if not path.startswith('tests/') or path == 'tests/test_equations.py' or \
                not (Path(root) / path).is_file():
            continue
        try:
            nodes = units((Path(root) / path).read_text(encoding='utf-8'))
        except SyntaxError:
            continue
        for u in file['units']:
            node = nodes.get(u['name'])
            if node is not None and u['name'].split('.')[-1].startswith('test') and \
                    u['written'] == digest(ast.dump(node)) and \
                    changed_items(spec, path, u['name'], node, u['depends_on']):
                found.append(f'{path}: {u["name"]}')
    return found


def _same_equation(spec, name, known):
    """Manifests of version 0.3 hold a digest of the whole equation with its confirmation."""
    e = spec.equations.get(name)
    return e is not None and known in {digest({**e, 'provenance': {**e['provenance'], 'status': s}})
                                       for s in ('read', 'inferred', 'confirmed', 'decided')}


def changed_items(spec, path, name, node, recorded):
    """Items that were removed or got another meaning since the function was written."""
    now = used_items(spec, path, name, node)
    return sorted(i for i, h in recorded.items()
                  if now.get(i) != h and not _same_equation(spec, i, h))


def changed_units(root, spec):
    """[(path, unit, is its own item gone)] of functions whose items have changed.

    ``unit`` has 'name', 'items' and 'edited' (by the user).
    """
    from .guard import edited_functions
    found = []
    for file in (read_json(Path(root) / MANIFEST) or {'files': []})['files']:
        path = file['path']
        if not path.startswith(('agents/', 'spaces/')) or not (Path(root) / path).is_file():
            continue
        source = (Path(root) / path).read_text(encoding='utf-8')
        try:
            nodes = units(source)
        except SyntaxError:
            continue
        edited = None
        for u in file['units']:
            node = nodes.get(u['name'])
            if node is None or is_stub(node):
                continue
            items = changed_items(spec, path, u['name'], node, u['depends_on'])
            if not items:
                continue
            if edited is None:
                edited = edited_functions(root, path, source)
            own = equation_of(node) if path.startswith('agents/equations/') else u['name'].split('.')[-1]
            removed = own in items and own not in used_items(spec, path, u['name'], node)
            found.append((path, {'name': u['name'], 'items': items, 'edited': u['name'] in edited},
                          removed))
    return found


def to_adapt(root, spec):
    """['agents/firm.py: Firm.firm_plans', ...]: written functions that use a changed item."""
    return sorted(f'{path}: {u["name"]}' for path, u, _ in changed_units(root, spec)
                  if not u['edited'])


def written_units(root):
    """{path: [functions that have a body]} of the code of the model."""
    found = {}
    for path in code_files(root):
        if path.startswith(('agents/', 'spaces/')):
            try:
                nodes = units((Path(root) / path).read_text(encoding='utf-8'))
            except SyntaxError:
                continue
            found[path] = [n for n, node in nodes.items() if not is_stub(node)]
    return found


def record_use(root, spec, names, edited=None):
    """These functions ('path: unit') were looked at and fit the present specification."""
    path = Path(root) / MANIFEST
    manifest = read_json(path) or {'files': []}
    for file in manifest['files']:
        for u in file['units']:
            if f'{file["path"]}: {u["name"]}' not in names:
                continue
            node = units((Path(root) / file['path']).read_text(encoding='utf-8')).get(u['name'])
            if node is None:
                continue
            u['depends_on'] = used_items(spec, file['path'], u['name'], node)
            u['spec_items'] = sorted(u['depends_on'])
            if edited is not None:
                u['written'] = digest(ast.dump(node))
                u.pop('edited_by_user', None)
                if edited:
                    u['edited_by_user'] = True
    write_json(path, manifest)


def base_texts(root, path):
    """{function: text} as last written by the program or an agent."""
    return read_json(Path(root) / BASE / f'{path}.json') or {}


def save_manifest(root, spec, files=None, only=None):
    """Record what was written, with the specification items each function uses.

    ``only``: the one file that an agent has just written. A function that did
    not change keeps the version of the equation it was written for.
    """
    root = Path(root)
    last = read_json(root / MANIFEST) or {}
    spec_hash = digest({k: v for k, v in spec.data.items() if k not in ('approval', '$schema')})
    if files is None:
        files = {f['path']: f for f in last.get('files', [])}
    if only:
        files.setdefault(only, {'path': only, 'written_by': 'verifier' if only.startswith('tests/')
                                else 'code-generator', 'units': []})
    for path in [only] if only else list(files):
        source = root / path
        if not source.is_file():
            del files[path]
            continue
        text = source.read_text(encoding='utf-8')
        if not only and files[path].get('written') != digest(text):
            continue  # changed by the user since it was written
        files[path]['written'] = digest(text)
        if path.endswith('.py'):
            entries, texts = [], base_texts(root, path)
            before = {u['name']: u for u in files[path].get('units', [])}
            try:
                nodes = units(text)
            except SyntaxError:
                continue
            for name, node in nodes.items():
                if is_stub(node):
                    continue
                known = before.get(name)
                used = used_items(spec, path, name, node)
                if known and (known['written'] == digest(ast.dump(node)) or not only):
                    same = not changed_items(spec, path, name, node, known['depends_on'])
                    if same and (known['depends_on'] or last.get('spec_hash') == spec_hash):
                        known = {**known, 'depends_on': used, 'spec_items': sorted(used)}
                    entries.append(known)
                    if not known.get('edited_by_user'):
                        if only:  # an agent may have changed no more than a comment
                            texts[name] = segment(text, node)
                        texts.setdefault(name, segment(text, node))
                    continue
                entries.append({'name': name, 'spec_items': sorted(used),
                                'written': digest(ast.dump(node)), 'depends_on': used})
                texts[name] = segment(text, node)
            files[path]['units'] = entries
            if path.startswith(('agents/', 'spaces/', 'tests/')) and entries:
                target = f'{BASE}/{path}.json'
                files[path]['base_copy'] = target
                texts = {n: t for n, t in texts.items() if n in nodes}
                if texts != base_texts(root, path):
                    write_json(root / target, texts)
    write_json(root / MANIFEST, {'schema_version': '1.0', 'spec_hash': spec_hash,
                                 'files': [files[p] for p in sorted(files)]})


__all__ = ['Spec', 'write_configuration', 'write_skeleton', 'unfinished', 'save_manifest']
