"""The model specification: reading, references, automatic checks and approval."""
import keyword
import random
from pathlib import Path

from . import expressions
from .expressions import ExpressionError
from .project import (SPEC, STATE, ProjectError, digest, finding, now, read_json,
                      schema_findings, write_json)

APPROVED_COPY = f'{STATE}/approved_spec.json'
TRADE_VALUE = 'price * quantity'
SWITCHING_PRICES = ('new_price', 'old_price')  # inputs that the market fills in
HAND = 1e-5  # relative tolerance for values calculated by hand
# names that the framework or the templates use for something else
RESERVED = {'name', 'type', 'role', 'simulation', 'model', 'spaces', 'agents', 'alive', 'step',
            'update', 'schedule', 'now', 'rng', 'my_step', 'economy', 'ledger', 'past', 'past_values', 'remember', 'market',
            'members', 'total', 'traded', 'grants', 'prepare_run', 'start_run', 'end_period', 'active_scenario', 'bank',
            'parameters', 'variables', 'trade', 'price_rule', 'rules', 'demands', 'offers',
            'traded_quantity', 'unmet_demand', 'unsold_supply', 'get_attribute', 'actions',
            'no_of_runs', 'no_of_steps', 'scenario_vars', 'run_phase', 'on_start', 'enter', 'exit'}


class Spec:
    """A specification with quick access to its items."""

    def __init__(self, data):
        self.data = data
        self.agents = {a['id']: a for a in data['agents']}
        self.variables = {v['id']: v for v in data['variables']}
        self.equations = {e['id']: e for e in data['equations']}
        self.markets = {m['id']: m for m in data['markets']}
        self.instruments = {i['id']: i for i in data['instruments']}
        self.transactions = {t['id']: t for t in data['transactions']}
        self.phases = sorted(data['phases'], key=lambda p: p['order'])
        self.groups = {}
        for agent in data['agents']:
            if agent.get('base'):
                self.groups.setdefault(agent['base'], []).append(agent['id'])

    def owners(self):
        return {'model', *self.agents, *self.groups, *self.markets}

    def members(self, owner):
        """Agent ids that an owner stands for (a group has several)."""
        return self.groups.get(owner) or ([owner] if owner in self.agents else [])

    def variables_of(self, owner):
        """Variables of an agent type, with those of its group; of a market; of the model."""
        base = self.agents.get(owner, {}).get('base')
        return [v for v in self.data['variables'] if v['owner'] in (owner, base)]

    def recorded(self):
        """Variables of the whole economy whose values the runs write to the results."""
        return [v for v in self.variables_of('model') if v['observed']]

    def history(self):
        """{variable id: number of past values needed}."""
        needed = {v['id']: v.get('history', 0) for v in self.data['variables']}
        for equation in self.data['equations']:
            for entry in equation['inputs']:
                if 'variable' in entry:
                    length = entry.get('lag', 0) + entry.get('window', 1) - 1
                    if entry['variable'] in needed:
                        needed[entry['variable']] = max(needed[entry['variable']], length)
        return {k: n for k, n in needed.items() if n}

    def account(self, variable):
        """{'instrument', 'side', 'unit_value'} of a stock in the balance sheet, or None."""
        if variable.get('balance_sheet'):
            return variable['balance_sheet']
        name = variable['code_name']
        if variable['nature'] == 'stock':
            for instrument, side in ((name, 'asset'), (name.removesuffix('_liability'), 'liability')):
                if instrument in self.instruments and (side == 'asset' or instrument != name):
                    return {'instrument': instrument, 'side': side}
        return None

    def actions(self):
        """(phase, action) in the order of events."""
        return [(p, a) for p in self.phases for a in p['actions']]

    def records(self, agent_id):
        """Code names of the values of the whole economy that an agent type calculates in an event."""
        found = set()
        for phase, action in self.actions():
            equation = self.equations.get(action.get('ref')) if action['uses'] == 'equation' else None
            output = equation and self.variables.get(equation['output']['variable'])
            if not output or output['owner'] != 'model' or output['kind'] == 'parameter':
                continue
            actor = action.get('actor') or (phase['actors'][0] if len(phase['actors']) == 1 else None)
            if phase['kind'] == 'agents' and agent_id in self.members(actor):
                found.add(output['code_name'])
        return found

    def unit_value(self, holder, account):
        """Where the value of one unit of a real asset is found: ('model', name), (holder, name) for an
        own variable of the holder, or ((other owners), name, statistic); None without a unit value."""
        if not account.get('unit_value'):
            return None
        owner, name = account['unit_value'].split('.')
        if owner == 'model':
            return owner, name
        members = self.members(owner) or [owner]
        if holder in members:
            return holder, name
        return tuple(members), name, account.get('unit_value_statistic', 'mean')

    def coded_equations(self):
        """Equations with a Python function. The steady state is solved from the specification."""
        return [e for e in self.data['equations'] if e['kind'] != 'steady_state']

    def settled_at_once(self, market):
        """Payments made by each trade; the others are made in a later phase."""
        later = {a.get('ref') for p, a in self.actions()
                 if a['uses'] == 'transaction' and p['kind'] != 'market'}
        return [t for t in market['settlement'] if t not in later]

    def loan_of(self, market):
        """The new loan that each trade of a credit market makes, or None."""
        return next((t for t in self.settled_at_once(market) if t in self.transactions
                     and self.transactions[t].get('kind') == 'credit'), None)

    def used_in_bankruptcies(self):
        """Transactions that the program makes by itself when somebody goes bankrupt."""
        return {a['bankruptcy'][k] for a in self.data['agents'] if a.get('bankruptcy')
                for k in ('write_off', 'rescue', 'repayment') if a['bankruptcy'].get(k)}

    def items(self):
        """{'equation firm.price': item, ...}: everything the user approves."""
        found = {'metadata': {k: v for k, v in self.data['metadata'].items() if k != 'documents'}}
        for part in ('agents', 'variables', 'equations', 'markets', 'instruments', 'transactions',
                     'phases', 'scenarios'):
            for item in self.data[part]:
                found[f'{part[:-1]} {item["id"]}'] = item
        for item in self.data.get('indicators', []):
            found[f'indicator {item["id"]}'] = item
        return found


# ----------------------------------------------------------------------
# files and approval
# ----------------------------------------------------------------------

def load(root):
    try:
        data = read_json(Path(root) / SPEC)
    except ValueError as error:
        raise ProjectError('BAD_INPUT', f'{SPEC} is not valid JSON: {error}') from None
    if data is None:
        raise ProjectError('SPEC_MISSING', 'This project has no specification yet')
    return data


def content_hash(data):
    return digest({k: v for k, v in data.items() if k not in ('approval', '$schema')})


def effective_state(data):
    """'approved' only while the content is the one that was approved."""
    approval = data['approval']
    if approval['state'] == 'approved' and approval.get('content_hash') != content_hash(data):
        return 'draft'
    return approval['state']


def require_approved(root):
    """The approved specification, or an error that says what is missing."""
    data = load(root)
    if effective_state(data) != 'approved':
        raise ProjectError('APPROVAL_REQUIRED', 'The specification is not approved. '
                           'Nothing is generated before you approve it')
    return Spec(data)


def save_approved(root, present, updated):
    """Write a change of values, which is the user's own decision; the approval stays valid."""
    updated['approval'] = {**present['approval'], 'content_hash': content_hash(updated)}
    write_json(Path(root) / SPEC, updated)
    write_json(Path(root) / APPROVED_COPY, updated)


def to_approve(root, data):
    """Items that are new or different from the last approved version."""
    old = read_json(Path(root) / APPROVED_COPY)
    items = Spec(data).items()
    before = Spec(old).items() if old else {}
    return sorted([k for k, v in items.items() if before.get(k) != v]
                  + [f'{k} (removed)' for k in before if k not in items])


def approval_obstacles(data):
    """Findings that prevent an approval, each naming its item."""
    findings = []
    for issue in data['issues']:
        if issue['blocking'] and issue['status'] == 'open':
            findings.append(finding('CS-20', 'blocking', f'Undecided question: {issue["question"]}',
                                    [issue['id']]))
    for part in ('agents', 'variables', 'equations', 'markets', 'transactions', 'phases'):
        for item in data[part]:
            status = item['provenance']['status']
            allowed = ('confirmed', 'decided') if part == 'equations' else \
                ('read', 'confirmed', 'decided')
            if status not in allowed:
                text = ('was supplied by Claude and is not confirmed' if status == 'inferred'
                        else 'is not confirmed yet')
                name = item.get('name') or item.get('label') or item.get('description') or item['id']
                findings.append(finding('CS-20', 'blocking', f'{part[:-1].capitalize()} "{name}" '
                                        f'{text}', [item['id']]))
    return findings


def confirm(data, ids=None, person=''):
    """The user confirms items (all, if ``ids`` is None).

    Items read with low confidence must be named one by one.
    """
    if not person.strip():
        raise ProjectError('BAD_INPUT', 'A confirmation needs the name of the person')
    for part in ('agents', 'variables', 'equations', 'markets', 'transactions', 'phases'):
        for item in data[part]:
            if (ids is None or item['id'] in ids) and \
                    item['provenance']['status'] in ('read', 'inferred') and \
                    (ids is not None or item['provenance']['confidence'] != 'low'):
                item['provenance']['status'] = 'confirmed'


def decide(data, issue_id, option, person, text=''):
    """Record the user's decision on an issue."""
    issue = next((i for i in data['issues'] if i['id'] == issue_id), None)
    if issue is None:
        raise ProjectError('BAD_INPUT', f'There is no question {issue_id}')
    if option != 'other' and option not in [o['id'] for o in issue['options']]:
        raise ProjectError('BAD_INPUT', f'{option} is not an option of this question')
    if option == 'other' and not text.strip():
        raise ProjectError('BAD_INPUT', 'Describe your own answer')
    if not person.strip():
        raise ProjectError('BAD_INPUT', 'A decision needs the name of the person')
    issue['status'] = 'decided'
    issue['decision'] = {'option': option, 'decided_by': person.strip(), 'decided_at': now(),
                         **({'text': text.strip()} if text.strip() else {})}


def approve(root, person, seen_hash):
    """The user approves the content with the hash that was shown."""
    data = load(root)
    if content_hash(data) != seen_hash:
        raise ProjectError('CONFLICT', 'The specification changed since it was shown. '
                           'Look at it again before approving')
    if not person.strip():
        raise ProjectError('BAD_INPUT', 'An approval needs the name of the person')
    obstacles = [f for f in check(data) if f['severity'] == 'blocking']
    obstacles += approval_obstacles(data)
    if obstacles:
        raise ProjectError('OPEN_ITEMS', f'{len(obstacles)} points must be settled before the '
                           'approval', obstacles)
    data['approval'] = {'state': 'approved', 'approved_by': person.strip(), 'approved_at': now(),
                        'content_hash': seen_hash}
    write_json(Path(root) / SPEC, data)
    write_json(Path(root) / APPROVED_COPY, data)
    return data


# ----------------------------------------------------------------------
# checks: schema, references (ST-01, ST-02), consistency (CS)
# ----------------------------------------------------------------------

def check(data, items=None):
    """All automatic checks of a specification, as findings."""
    findings = schema_findings('model-spec', data)
    if not findings:
        spec = Spec(data)
        findings = _references(spec) + _names(spec)
        if not findings:
            findings = [f for part in (_definitions, _cases, _order, _effects, _units, _numbers)
                        for f in part(spec)]
    if items:
        findings = [f for f in findings if set(f['items']) & set(items)]
    return findings


def _references(spec):
    findings = []

    def need(found, item, what):
        if not found:
            findings.append(finding('ST-01', 'blocking', f'{item} refers to {what}, which the '
                                    'specification does not define', [item]))
    variables, owners = spec.variables, spec.owners()
    for v in spec.data['variables']:
        need(v['owner'] in owners, v['id'], f'the owner "{v["owner"]}"')
        need(v.get('determined_by') in (None, *spec.markets, *spec.transactions), v['id'],
             f'"{v.get("determined_by")}"')
        account = v.get('balance_sheet')
        if account:
            need(account['instrument'] in spec.instruments, v['id'], account['instrument'])
            need(account.get('unit_value', v['id']) in variables, v['id'], account.get('unit_value'))
            for holder in spec.members(v['owner']):
                source = spec.unit_value(holder, account)
                number = sum(spec.agents[o]['population']['value'] for o in source[0] if o in spec.agents) \
                    if source and isinstance(source[0], tuple) else 1
                if number > 1 and 'unit_value_statistic' not in account:
                    findings.append(finding('ST-01', 'blocking', f'One unit of {v["id"]} is worth '
                                            f'{account["unit_value"]}, but {number} economic agents have such a '
                                            'value. The specification must say which one counts '
                                            '(unit_value_statistic): the mean, the smallest or the largest',
                                            [v['id']]))
    for e in spec.data['equations']:
        need(e['owner'] in owners, e['id'], f'the owner "{e["owner"]}"')
        need(e['output']['variable'] in variables, e['id'], f'the variable {e["output"]["variable"]}')
        inputs = {i['name'] for i in e['inputs']}
        for i in e['inputs']:
            need(i.get('variable', e['output']['variable']) in variables, e['id'],
                 f'the variable {i.get("variable")}')
        for text in [t for c in e['cases'] for t in (c['expression'], c.get('when')) if t]:
            try:
                for name in sorted(expressions.names(text) - inputs):
                    need(False, e['id'], f'the symbol "{name}"')
            except ExpressionError as error:
                findings.append(finding('ST-01', 'blocking', f'{e["id"]}: {error}', [e['id']]))
        for number, example in enumerate(e['examples'], 1):
            if set(example['inputs']) != inputs:
                findings.append(finding('ST-01', 'blocking', f'Example {number} of {e["id"]} needs a '
                                        f'value for exactly: {", ".join(sorted(inputs))}', [e['id']]))
    for m in spec.data['markets']:
        for side in ('demand_side', 'supply_side'):
            for agent in m[side]:
                need(agent in spec.agents, m['id'], f'the agent "{agent}"')
        for transaction in m['settlement']:
            need(transaction in spec.transactions, m['id'], f'the payment "{transaction}"')
        observed = m['matching'].get('partners_observed')
        if isinstance(observed, str):
            need(observed in variables, m['id'], observed)
        switching = m['matching'].get('switching_equation')
        need(switching in (None, *spec.equations), m['id'], switching)
        if switching in spec.equations and m['matching']['rule'] == 'partner_switching':
            inputs = {i['name']: i.get('variable', '') for i in spec.equations[switching]['inputs']}
            for name in SWITCHING_PRICES:
                need(name in inputs, switching, f'no input "{name}"')
            for name, variable in inputs.items():
                if name not in SWITCHING_PRICES and variable.split('.')[0] not in ('model', m['id']):
                    findings.append(finding(
                        'ST-01', 'blocking', f'{switching}: the market cannot know "{name}". Apart from '
                        'new_price and old_price, the inputs must belong to the model or to the market',
                        [switching]))
    at_trade = {t for m in spec.data['markets'] for t in spec.settled_at_once(m)}
    for t in spec.data['transactions']:
        for agent in t['payer'] + t['receiver']:
            need(agent in spec.agents, t['id'], f'the agent "{agent}"')
        need(t['instrument'] in spec.instruments, t['id'], f'the instrument "{t["instrument"]}"')
        for effect in t['effects']:
            need(effect['instrument'] in spec.instruments, t['id'], f'"{effect["instrument"]}"')
        need(t['amount'] in variables or t['amount'] in spec.equations
             or (t['amount'] == ('quantity' if t.get('kind') == 'credit' else TRADE_VALUE)
                 and t['id'] in at_trade)
             or (t['amount'] == 'bankruptcy' and t['id'] in spec.used_in_bankruptcies()), t['id'],
             f'the amount "{t["amount"]}"')
    findings += _loans_and_bankruptcies(spec, need)
    known = {'equation': spec.equations, 'transaction': spec.transactions, 'market': spec.markets}
    for p in spec.phases:
        for actor in p['actors']:
            need(actor in (spec.markets if p['kind'] == 'market' else {**spec.agents, **spec.groups}),
                 p['id'], f'"{actor}"')
        for action in p['actions']:
            if 'ref' in action:
                need(action['ref'] in known[action['uses']], p['id'],
                     f'the {action["uses"]} "{action["ref"]}"')
    for s in spec.data['scenarios']:
        for change in s.get('changes', []):
            need(change['variable'] in variables, s['id'], change['variable'])
            if change.get('from_period', 0) >= s['periods']:
                findings.append(finding('ST-01', 'blocking', f'{s["id"]}: the change of '
                                        f'{change["variable"]} in period {change["from_period"]} has no '
                                        f'effect, because the scenario has {s["periods"]} periods',
                                        [s['id']]))
    issues = {i['id'] for i in spec.data['issues']}
    for part in ('agents', 'variables', 'equations', 'markets', 'transactions', 'phases'):
        for item in spec.data[part]:
            need(item['provenance'].get('issue') in (None, *issues), item['id'],
                 f'the question "{item["provenance"].get("issue")}"')
    return findings


def _loans_and_bankruptcies(spec, need):
    """The parts of decision 027 fit together."""
    findings = []

    def wrong(item, text):
        findings.append(finding('ST-01', 'blocking', f'{item}: {text}', [item]))

    def accounts(agent):
        return {(a['instrument'], a['side']) for a in map(spec.account, spec.variables_of(agent)) if a}

    def transaction(agent, rule, key, kind):
        name = rule.get(key)
        if name:
            need(name in spec.transactions, agent, f'the transaction "{name}"')
            if spec.transactions.get(name, {'kind': kind}).get('kind', 'payment') != kind:
                wrong(agent, f'"{name}" must be a transaction of the kind "{kind}"')

    def model_value(item, name):
        need(name in spec.variables, item, name)
        if name.split('.')[0] != 'model':
            wrong(item, f'{name} must belong to the model')
    for i in spec.data['instruments']:
        if i.get('contract'):
            model_value(i['id'], i['contract']['duration'])
            if i['kind'] != 'financial':
                wrong(i['id'], 'only a financial instrument can be a list of contracts')
    for t in spec.data['transactions']:
        if t.get('kind') == 'credit' and not any(spec.instruments.get(e['instrument'], {}).get('contract')
                                                 for e in t['effects']):
            wrong(t['id'], 'a loan needs an instrument with "contract"')
    phases = {a for p in spec.phases if p['kind'] == 'accounting' for a in p['actors']}
    for a in spec.data['agents']:
        rule = a.get('bankruptcy')
        if not rule:
            continue
        name, claims = a['id'], rule['claims']
        need(claims in spec.instruments, name, f'the instrument "{claims}"')
        if (claims, 'liability') not in accounts(name):
            wrong(name, f'it does not owe {claims}, so they cannot be cancelled')
        for key, kind in (('write_off', 'write_off'), ('rescue', 'payment'), ('repayment', 'credit')):
            transaction(name, rule, key, kind)
        for owner in rule.get('owners', []):
            need(owner in spec.agents, name, f'the agent "{owner}"')
        if rule.get('capital_ratio'):
            model_value(name, rule['capital_ratio']['ratio'])
            need(rule['capital_ratio']['assets'] in spec.instruments, name,
                 f'"{rule["capital_ratio"]["assets"]}"')
        elif not spec.instruments.get(claims, {}).get('contract'):
            wrong(name, f'{claims} need "contract", so that the loss can be divided between the lenders')
        if rule.get('collateral'):
            model_value(name, rule['collateral']['recovery'])
            if (rule['collateral']['instrument'], 'asset') not in accounts(name):
                wrong(name, f'it does not own {rule["collateral"]["instrument"]}')
        if name not in phases and a.get('base') not in phases:
            findings.append(finding('CS-11', 'blocking', f'The bankruptcy of {name} does not appear in '
                                    'the order of events. It needs an event of the kind "accounting"',
                                    [name]))
    for p in spec.phases:
        for actor in p['actors'] if p['kind'] == 'accounting' else []:
            if not any(spec.agents[m].get('bankruptcy') for m in spec.members(actor)):
                wrong(p['id'], f'{actor} has no bankruptcy rule, so nothing happens in this event')
    for i in spec.data.get('indicators', []):
        for variable in i['variables'] + i.get('divided_by', []):
            need(variable in spec.variables, i['id'], variable)
            if not spec.variables.get(variable, {'observed': True})['observed'] and \
                    not variable.split('.')[0] in spec.markets:
                wrong(i['id'], f'{variable} must be observed')
    return findings


def _names(spec):
    findings = []
    for part in ('agents', 'variables', 'equations', 'markets', 'instruments', 'transactions',
                 'phases', 'scenarios', 'issues'):
        ids = [i['id'] for i in spec.data[part]]
        for name in sorted({i for i in ids if ids.count(i) > 1}):
            findings.append(finding('ST-02', 'blocking', f'{name} is defined more than once', [name]))
    orders = [p['order'] for p in spec.phases]
    if len(set(orders)) < len(orders):
        findings.append(finding('ST-02', 'blocking', 'Two events have the same place in the order',
                                [p['id'] for p in spec.phases if orders.count(p['order']) > 1]))
    classes = [x['class_name'] for x in spec.data['agents'] + spec.data['markets']]
    for name in sorted({c for c in classes if classes.count(c) > 1}):
        findings.append(finding('ST-02', 'blocking', f'Two types have the class name {name}'))
    for item in (*spec.data['variables'], *spec.data['equations']):
        owner, _, name = item['id'].partition('.')
        code = item.get('code_name', name)
        if owner != item['owner'] or code != name:
            findings.append(finding('ST-02', 'blocking', f'{item["id"]} must be named '
                                    f'<owner>.<name>, here {item["owner"]}.{code}', [item['id']]))
    for item, name in [(v['id'], v['code_name']) for v in spec.data['variables']] + \
            [(p['id'], p['id']) for p in spec.phases] + \
            [(e['id'], e['id'].split('.')[1]) for e in spec.data['equations']] + \
            [(e['id'], i['name']) for e in spec.data['equations'] for i in e['inputs']]:
        if keyword.iskeyword(name) or '__' in name or \
                (name in RESERVED and '.' in item and item in spec.variables) or \
                (name in RESERVED and item == name) or name in expressions.FUNCTIONS:
            findings.append(finding('ST-02', 'blocking', f'"{name}" cannot be used as a name, '
                                    'because Python or the framework needs it', [item]))
    for owner in spec.agents:
        names = [v['code_name'] for v in spec.variables_of(owner)]
        phases = [p['id'] for p in spec.phases]
        for name in sorted({n for n in names if names.count(n) > 1 or n in phases}):
            findings.append(finding('ST-02', 'blocking', f'{owner} has two different things named '
                                    f'"{name}"', [owner]))
    return findings


def _determined_elsewhere(spec):
    """Variables that a market, a payment or the accounts determine."""
    found = set()
    for v in spec.data['variables']:
        account = spec.account(v)
        if account and spec.instruments[account['instrument']]['kind'] == 'financial':
            found.add(v['id'])
        if v.get('determined_by'):
            found.add(v['id'])
    return found


def _definitions(spec):
    findings = []
    outputs = {}
    for e in spec.data['equations']:
        if e['kind'] != 'steady_state':
            outputs.setdefault(e['output']['variable'], []).append(e['id'])
    for variable, ids in outputs.items():
        if len(ids) > 1:
            findings.append(finding('CS-08', 'blocking', f'{" and ".join(ids)} both determine '
                                    f'{variable}. Which one applies?', ids))
        if spec.variables[variable]['determination'] == 'exogenous':
            findings.append(finding('CS-17', 'blocking', f'{variable} is given from outside, but '
                                    f'{ids[0]} determines it', [variable, *ids]))
    elsewhere = _determined_elsewhere(spec)
    for v in spec.data['variables']:
        if v['determination'] == 'endogenous' and v['id'] not in outputs and v['id'] not in elsewhere:
            findings.append(finding('CS-15', 'blocking', f'{v["description"]} ({v["symbol"]}) is '
                                    'determined inside the model, but no equation, market or payment '
                                    'determines it', [v['id']]))
        dist = v['initial'].get('dist')
        if v['kind'] == 'parameter' and v['initial']['type'] == 'computed':
            findings.append(finding('CS-16', 'blocking', f'{v["description"]} ({v["symbol"]}) has no '
                                    'value', [v['id']]))
        if dist and spec.account(v) and v['id'] in elsewhere:
            findings.append(finding('CS-13', 'warning', f'{v["description"]} is drawn at random for '
                                    'each agent, so the balance sheet may not add up at the start',
                                    [v['id']]))
        bounds, value = v.get('bounds', {}), v['initial'].get('value')
        if isinstance(value, (int, float)) and not in_bounds(value, bounds):
            findings.append(finding('CS-16', 'blocking', f'{v["description"]} starts at {value}, '
                                    'outside its own limits', [v['id']]))
    used = {i.get('variable') for e in spec.data['equations'] for i in e['inputs']}
    used |= {t['amount'] for t in spec.data['transactions']}
    used |= {m['matching'].get(k) for m in spec.data['markets']
             for k in ('partners_observed', 'intensity_of_choice')}
    used |= {(spec.account(v) or {}).get('unit_value') for v in spec.data['variables']}
    used |= {p for e in spec.data['equations'] for i in e['inputs'] if 'random_draw' in i
             for p in i['random_draw']['parameters'].values()}
    used |= {i.get('contract', {}).get('duration') for i in spec.data['instruments']}
    rules = [a['bankruptcy'] for a in spec.data['agents'] if a.get('bankruptcy')]
    used |= {r.get('collateral', {}).get('recovery') for r in rules}
    used |= {r.get('capital_ratio', {}).get('ratio') for r in rules}
    populations = {a['population'].get('symbol') for a in spec.data['agents']}
    for v in spec.data['variables']:
        if v['kind'] == 'parameter' and v['id'] not in used and v['symbol'] not in populations \
                and v['owner'] not in spec.markets:
            findings.append(finding('CS-02', 'warning', f'{v["description"]} ({v["symbol"]}) is '
                                    'defined, but no equation uses it', [v['id']]))
    for e in spec.data['equations']:
        if any(i.get('variable') == e['output']['variable'] and not i.get('lag')
               for i in e['inputs']) and e['kind'] != 'steady_state':
            findings.append(finding('CS-03', 'blocking', f'"{e["name"]}" defines '
                                    f'{e["output"]["variable"]} by itself in the same period', [e['id']]))
    return findings


def in_bounds(value, bounds):
    return (bounds.get('min', value) <= value <= bounds.get('max', value)
            and not ('exclusive_min' in bounds and value <= bounds['exclusive_min'])
            and not ('exclusive_max' in bounds and value >= bounds['exclusive_max']))


def sample_inputs(spec, equation, rng, spread=2.0):
    """Random values of the inputs, inside their bounds and near their usual size."""
    values = {}
    for entry in equation['inputs']:
        variable = spec.variables.get(entry.get('variable'))
        if variable is None:
            values[entry['name']] = rng.uniform(-1, 1)
            continue
        bounds = variable.get('bounds', {})
        start = variable['initial'].get('value', variable['initial'].get('placeholder'))
        size = abs(start) if isinstance(start, (int, float)) and start else 1.0
        low = bounds.get('min', bounds.get('exclusive_min', -spread * size))
        high = bounds.get('max', bounds.get('exclusive_max', max(low, 0) + spread * size))
        value = rng.uniform(low, high)
        if variable['nature'] in ('count', 'state') or isinstance(start, int) and \
                variable['unit'] in ('workers',):
            value = min(max(round(value), low), high)
        if not in_bounds(value, bounds):
            value = (low + high) / 2
        values[entry['name']] = value
    return values


def boundary_inputs(spec, equation):
    """Inputs at, just below and just above each limit of the conditions."""
    rng = random.Random(1)
    names = [i['name'] for i in equation['inputs']]
    found = []
    for case in equation['cases']:
        if 'when' not in case:
            continue
        for node in expressions.ast.walk(expressions.parse(case['when'])):
            if not isinstance(node, expressions.ast.Compare) or len(node.ops) != 1:
                continue
            left, right = node.left, node.comparators[0]
            if not isinstance(left, expressions.ast.Name):
                left, right = right, left
            if not isinstance(left, expressions.ast.Name) or left.id not in names:
                continue
            for _ in range(5):
                values = sample_inputs(spec, equation, rng)
                try:
                    limit = expressions.calculate(expressions.ast.unparse(right), values)
                except ExpressionError:
                    continue
                step = 1 if isinstance(limit, int) else max(abs(limit), 1) * 1e-6
                found += [{**values, left.id: limit + d} for d in (0, -step, step)]
    return found


def _cases(spec):
    findings = []
    rng = random.Random(1)
    for e in spec.data['equations']:
        if 'when' in e['cases'][-1]:
            findings.append(finding('CS-05', 'blocking', f'"{e["name"]}" does not say what happens '
                                    'when none of its conditions holds', [e['id']]))
        if len(e['cases']) == 1:
            continue
        samples = [sample_inputs(spec, e, rng, 4) for _ in range(400)] + boundary_inputs(spec, e)
        hits = [0] * len(e['cases'])
        for values in samples:
            for number, case in enumerate(e['cases']):
                try:
                    if 'when' not in case or expressions.calculate(case['when'], values):
                        hits[number] += 1
                        break
                except ExpressionError:
                    break
        for number, count in enumerate(hits):
            if not count:
                findings.append(finding('CS-05', 'warning', f'Case {number + 1} of "{e["name"]}" '
                                        'never seems to apply: an earlier case covers it, or its '
                                        'condition cannot hold', [e['id']]))
    return findings


def _order(spec):
    """CS-12: a value used before the event that determines it."""
    findings = []
    place = {}
    for number, (phase, action) in enumerate(spec.actions()):
        if action['uses'] == 'equation' and 'ref' in action:
            equation = spec.equations[action['ref']]
            place.setdefault(equation['output']['variable'], (number, phase))
        elif action.get('ref'):
            for v in spec.data['variables']:
                if v.get('determined_by') == action['ref']:
                    place.setdefault(v['id'], (number, phase))
    for e in spec.data['equations']:
        if e['kind'] != 'steady_state' and e['output']['variable'] not in place and \
                e['owner'] not in spec.markets:
            findings.append(finding('CS-11', 'blocking', f'"{e["name"]}" does not appear in the order '
                                    'of events', [e['id']]))
    for t in spec.data['transactions']:
        in_market = any(t['id'] in spec.settled_at_once(m) for m in spec.data['markets'])
        if not in_market and t['id'] not in {a.get('ref') for _, a in spec.actions()} \
                | spec.used_in_bankruptcies():
            findings.append(finding('CS-11', 'blocking', f'The payment "{t["label"]}" does not appear '
                                    'in the order of events', [t['id']]))
    for m in spec.data['markets']:
        if not any(p['kind'] == 'market' and m['id'] in p['actors'] for p in spec.phases):
            findings.append(finding('CS-11', 'blocking', f'{m["space_name"]} does not appear in the '
                                    'order of events', [m['id']]))
    for number, (phase, action) in enumerate(spec.actions()):
        if action['uses'] != 'equation' or 'ref' not in action:
            continue
        equation = spec.equations[action['ref']]
        for entry in equation['inputs']:
            variable = entry.get('variable')
            if variable in place and not entry.get('lag') and place[variable][0] > number:
                findings.append(finding(
                    'CS-12', 'blocking', f'"{equation["name"]}" uses '
                    f'{spec.variables[variable]["description"].lower()} in event {phase["order"]} '
                    f'({phase["id"]}), but it is determined later, in event '
                    f'{place[variable][1]["order"]} ({place[variable][1]["id"]})',
                    [equation['id'], variable, phase['id']]))
    return findings


def _effects(spec):
    """CS-13: every payment must change assets and liabilities equally."""
    findings = []
    for t in spec.data['transactions']:
        for banks in ('same_bank', 'different_banks'):
            sums = {}
            for effect in t['effects']:
                if effect.get('only_if', banks) == banks and \
                        spec.instruments[effect['instrument']]['kind'] == 'financial':
                    sign = effect['sign'] if effect['side'] == 'asset' else -effect['sign']
                    sums[effect['instrument']] = sums.get(effect['instrument'], 0) + sign
            for instrument, total in sums.items():
                if total:
                    more = 'more than the receiver gets' if total < 0 else 'less than the receiver gets'
                    findings.append(finding(
                        'CS-13', 'blocking', f'Payment "{t["label"]}": the payer gives up {more} '
                        f'({spec.instruments[instrument]["label"]}). Each payment needs both sides',
                        [t['id'], instrument]))
            if not any(e.get('only_if') for e in t['effects']):
                break
        for party in ('payer', 'receiver'):
            for agent in t[party]:
                accounts = {(a['instrument'], a['side']) for a in
                            map(spec.account, spec.variables_of(agent)) if a}
                for effect in t['effects']:
                    if effect['party'] == party and \
                            (effect['instrument'], effect['side']) not in accounts:
                        findings.append(finding(
                            'CS-13', 'blocking', f'Payment "{t["label"]}" changes '
                            f'{spec.instruments[effect["instrument"]]["label"].lower()} of {agent}, '
                            'but this agent has no such account', [t['id'], agent]))
    return findings


def _units(spec):
    findings = []
    for e in spec.data['equations']:
        try:
            units = {}
            for entry in e['inputs']:
                variable = spec.variables.get(entry.get('variable'))
                units[entry['name']] = expressions.unit(variable['unit']) if variable else None
                if entry.get('aggregate') == 'count':
                    units[entry['name']] = {}
            target = expressions.unit(spec.variables[e['output']['variable']]['unit'])
        except ExpressionError:
            continue  # a unit in words cannot be compared
        for case in e['cases']:
            try:
                if 'when' in case:
                    expressions.unit_of(case['when'], units)
                found = expressions.unit_of(case['expression'], units)
                if found is not None and found != target:
                    raise ExpressionError(f'the result is measured in {expressions.unit_text(found)}, '
                                          f'but {spec.variables[e["output"]["variable"]]["symbol"]} '
                                          f'in {expressions.unit_text(target)}')
            except ExpressionError as error:
                findings.append(finding('CS-07', 'warning', f'Units in "{e["name"]}" do not fit: '
                                        f'{error}', [e['id']]))
                break
    return findings


def initial_value(spec, variable_id):
    initial = spec.variables[variable_id]['initial']
    value = initial.get('value', initial.get('placeholder') or None)
    return value if isinstance(value, (int, float)) else None


def initial_total(spec, entry):
    """Initial value of an input, summed over agents if the equation asks for it."""
    value = initial_value(spec, entry['variable']) if 'variable' in entry else None
    if value is None:
        return None
    if entry.get('aggregate') in ('sum', 'count'):
        size = sum(spec.agents[a]['population']['value']
                   for a in spec.members(entry['variable'].split('.')[0]))
        value = size if entry['aggregate'] == 'count' else value * size
    return value * entry.get('window', 1) if entry.get('window') and \
        entry.get('aggregate') == 'sum' else value


def _numbers(spec):
    """CS-19: the examples and the initial values inserted in the equations."""
    findings = []
    for e in spec.data['equations']:
        for number, example in enumerate(e['examples'], 1):
            try:
                result = expressions.calculate_cases(e['cases'], example['inputs'])
            except ExpressionError as error:
                findings.append(finding('CS-19', 'blocking', f'Example {number} of "{e["name"]}": '
                                        f'{error}', [e['id']]))
                continue
            if not close(result, example['expected'], HAND):
                findings.append(finding(
                    'CS-19', 'blocking', f'Example {number} of "{e["name"]}": the formula gives '
                    f'{result:g}, the calculation by hand {example["expected"]:g}', [e['id']],
                    measured=float(result), threshold=float(example['expected'])))
        values = {i['name']: initial_total(spec, i) for i in e['inputs']}
        target = initial_value(spec, e['output']['variable'])
        if target is None or None in values.values():
            continue
        try:
            result = expressions.calculate_cases(e['cases'], values)
        except ExpressionError as error:
            findings.append(finding('CS-19', 'warning', f'"{e["name"]}" cannot be calculated from the '
                                    f'initial values: {error}', [e['id']]))
            continue
        if not close(result, target, 1e-6):
            findings.append(finding(
                'CS-19', 'warning', f'With the initial values, "{e["name"]}" gives {result:g}, but '
                f'{spec.variables[e["output"]["variable"]]["description"].lower()} starts at '
                f'{target:g}. If the model starts in its steady state, a sign or a number is wrong',
                [e['id'], e['output']['variable']], measured=float(result), threshold=float(target)))
    return findings


def close(a, b, tolerance=1e-9):
    return abs(a - b) <= tolerance * max(1.0, abs(a), abs(b))
