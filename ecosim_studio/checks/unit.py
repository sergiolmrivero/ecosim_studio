"""Unit checks UN-01 to UN-07 in a process of their own.

    python -m ecosim_studio.checks.unit --project DIR --out FILE [--items a.b,c.d]
        [--time-limit 300] [--memory-limit 4]

Generated code is imported here and nowhere else in the application. The
answer is a JSON file: {"findings": [...], "passed": n, "failed": n}.
"""
import argparse
import importlib
import inspect
import io
import json
import math
import os
import random
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from .. import expressions, generate
from ..project import finding
from ..runner import limit_memory
from ..spec import HAND, Spec, boundary_inputs, close, initial_value, load, sample_inputs

SAMPLES = 200


class Result:
    def __init__(self):
        self.findings, self.passed, self.failed = [], 0, 0

    def add(self, problem):
        """Count one check; ``problem`` is a finding or None."""
        if problem is None:
            self.passed += 1
            return
        self.findings.append(problem)
        if problem['severity'] == 'blocking':
            self.failed += 1


def _number(value):
    return f'{value:.6g}' if isinstance(value, (int, float)) else repr(value)


def _inputs(values):
    return ', '.join(f'{k} = {_number(v)}' for k, v in values.items())


def _call(function, values):
    """(value, None) or (None, what happened)."""
    try:
        value = function(**values)
    except NotImplementedError:
        raise
    except Exception as error:  # generated code can fail in any way
        return None, f'{type(error).__name__}: {error}'
    if isinstance(value, bool) or not isinstance(value, (int, float)) and \
            not hasattr(value, '__float__'):
        return None, f'the result is {value!r}, not a number'
    return float(value), None if math.isfinite(value) else f'the result is {value}'


def _compare(equation, function, expected, values, code, tolerance, where):
    got, problem = _call(function, values)
    name, item = equation['name'], equation['id']
    if problem:
        return finding(code, 'blocking', f'"{name}" cannot be calculated for {_inputs(values)}',
                       [item], technical=problem)
    if not close(got, expected, tolerance):
        return finding(code, 'blocking', f'"{name}" gives {_number(got)}{where}. The specification '
                       f'says {_number(float(expected))}, with {_inputs(values)}', [item],
                       measured=got, threshold=float(expected))
    return None


def check_equation(spec, equation, function, result):
    """UN-01 to UN-04 for one equation."""
    if not equation['examples']:
        result.add(finding('UN-02', 'warning', f'"{equation["name"]}" has no example calculated by '
                           'hand', [equation['id']]))
    failed = False
    for example in equation['examples']:
        note = f' in the example "{example["note"]}"' if example.get('note') else ' in an example'
        problem = _compare(equation, function, example['expected'], example['inputs'], 'UN-01', HAND,
                           note)
        failed = failed or bool(problem)
        result.add(problem)
    rng = random.Random(1)
    groups = (('UN-03', boundary_inputs(spec, equation), ' at the limit between two cases'),
              ('UN-04', [sample_inputs(spec, equation, rng) for _ in range(SAMPLES)], ''))
    for code, samples, where in groups:
        problem = None
        for values in samples:
            try:
                expected = expressions.calculate_cases(equation['cases'], values)
            except expressions.ExpressionError:
                continue  # the formula itself has no value here
            if not math.isfinite(expected):
                continue
            problem = _compare(equation, function, expected, values, code, 1e-9, where)
            if problem is None and _call(function, values)[0] != _call(function, values)[0]:
                problem = finding('UN-04', 'blocking', f'"{equation["name"]}" gives two results for '
                                  'the same inputs', [equation['id']])
            if problem:
                break
        if samples and not (failed and problem and code == 'UN-04'):
            result.add(problem)  # one cause, one message


def check_equations(spec, items, result):
    for equation in spec.coded_equations():
        if items and equation['id'] not in items:
            continue
        owner, name = equation['id'].split('.')
        try:
            module = importlib.import_module(f'agents.equations.{owner}')
            function = getattr(getattr(module, generate.equations_class(owner)), name)
            check_equation(spec, equation, function, result)
        except NotImplementedError:
            result.add(finding('ST-05', 'blocking', f'"{equation["name"]}" is not written yet',
                               [equation['id']]))
        except AttributeError as error:
            result.add(finding('ST-05', 'blocking', f'"{equation["name"]}" has no function yet',
                               [equation['id']], technical=str(error)))


# ----------------------------------------------------------------------
# matching rules and payments
# ----------------------------------------------------------------------

def check_matching(spec, market, result):
    """UN-05: nobody gets more than demanded, nobody sells more than offered."""
    from spaces.market import Order
    from spaces.matching import RULES
    rule_name = market['matching']['rule']
    if rule_name not in RULES:
        return
    problem, lower = None, market['matching'].get('better_offer', 'lower') == 'lower'
    for seed in range(30):
        rng = random.Random(seed)
        demands = [Order(SimpleNamespace(name=f'b{i}'), rng.randint(0, 5), 1.0)
                   for i in range(rng.randint(0, 20))]
        offers = [Order(SimpleNamespace(name=f's{i}'), rng.randint(0, 9), rng.uniform(0.5, 1.5))
                  for i in range(rng.randint(0, 6))]
        partners = {f'b{i}': f's{rng.randint(0, 5)}' for i in range(20)}
        wanted, offered = [d.quantity for d in demands], [o.quantity for o in offers]
        bought, sold = {id(d): 0 for d in demands}, {id(o): 0 for o in offers}
        for demand, offer in RULES[rule_name](
                None, lower=lower, partners=partners, probability=lambda new, old: 0.5,
                per_unit=market['matching'].get('observed_per') == 'unit').meetings(
                    demands, offers, rng):
            quantity = min(demand.quantity, offer.quantity)
            demand.quantity -= quantity
            offer.quantity -= quantity
            bought[id(demand)] += quantity
            sold[id(offer)] += quantity
        if any(b > w for b, w in zip(bought.values(), wanted)) or \
                any(s > o for s, o in zip(sold.values(), offered)):
            problem = f'{market["space_name"]}: somebody trades more than was demanded or offered'
        elif sum(bought.values()) != min(sum(wanted), sum(offered)):
            problem = (f'{market["space_name"]}: buyers and sellers remain who could still have '
                       'traded with each other')
        if problem:
            break
    result.add(problem and finding('UN-05', 'blocking', problem, [market['id']],
                                   technical=f'matching rule {rule_name}, seed {seed}'))


DRAWS, SWITCHING_TOLERANCE = 100_000, 0.01


def check_switching(spec, market, result):
    """UN-05: buyers change to a price 20% better as often as the equation says."""
    from agents import equations
    from spaces.market import Order
    from spaces.matching import RULES
    from utils import model_data
    matching = market['matching']
    if matching['rule'] != 'partner_switching':
        return
    rule, equation = model_data.MARKETS[market['id']]['switching'], \
        spec.equations[matching['switching_equation']]
    old, new = 1.0, 0.8 if matching['better_offer'] == 'lower' else 1.2
    example = equation['examples'][0]['inputs'] if equation['examples'] else {}
    values = {}
    for name, variable in rule['inputs'].items():
        value = initial_value(spec, variable) if variable else None
        values[name] = value if value is not None else example.get(name, 1.0)
    values.update(new_price=new, old_price=old)
    function = getattr(getattr(equations, rule['class']), rule['function'])
    try:
        expected = min(max(expressions.calculate_cases(equation['cases'], values), 0), 1)
        chance = function(**values)
    except (expressions.ExpressionError, NotImplementedError):
        return  # reported with the equation itself
    offers = [Order(SimpleNamespace(name='old'), DRAWS, old), Order(SimpleNamespace(name='new'), DRAWS, new)]
    demands = [Order(SimpleNamespace(name=i), 1, None) for i in range(DRAWS)]
    rule, changed = RULES['partner_switching'](
        None, lower=matching['better_offer'] == 'lower', partners=dict.fromkeys(range(DRAWS), 'old'),
        probability=lambda new_price, old_price: chance), 0
    for demand, offer in rule.meetings(demands, offers, random.Random(1)):
        demand.quantity = 0  # bought
        changed += offer.agent.name == 'new'
    share = changed / DRAWS
    result.add(None if abs(share - expected) <= SWITCHING_TOLERANCE else finding(
        'UN-05', 'blocking', f'{market["space_name"]}: for a price 20% better, {share:.1%} of the buyers '
        f'change the seller. The equation says {expected:.1%}', [market['id'], equation['id']],
        measured=share, threshold=expected))


def check_payment(spec, transaction, result):
    """UN-06: one payment changes all balance sheets as the specification says."""
    from spaces.ledger import Ledger
    from utils import model_data
    conditional = any(e.get('only_if') for e in transaction['effects'])
    for same_bank in (True, False) if conditional else (True,):
        for payer_id in transaction['payer']:
            for receiver_id in transaction['receiver']:
                agents = {}

                def make(agent_id, label):
                    agent = SimpleNamespace(type=model_data.CLASSES[agent_id], name=label)
                    for name in model_data.STOCKS.get(agent.type, {}).values():
                        setattr(agent, name, 1000.0)
                    agents[label] = agent
                    return agent
                payer, receiver = make(payer_id, 'payer'), make(receiver_id, 'receiver')
                at_banks = [e for e in transaction['effects'] if e['party'].endswith('_bank')]
                # a bank owes the deposits of its customers; its reserves are issued by others
                bank_ids = [i for e in [e for e in at_banks if e['side'] == 'liability'] or at_banks
                            for i in spec.instruments[e['instrument']].get('issuers', [])]
                if bank_ids:
                    payer.bank = make(bank_ids[0], 'payer_bank')
                    receiver.bank = payer.bank if same_bank else make(bank_ids[0], 'receiver_bank')
                    if payer_id == bank_ids[0]:  # a bank pays from its own account
                        del agents['payer_bank']
                        payer.bank = payer
                        receiver.bank = payer if same_bank else receiver.bank
                simulation = SimpleNamespace(agents_of_type=lambda kind: {
                    a.name: a for a in agents.values() if a.type == kind})
                for i in {i for e in transaction['effects']
                          for i in spec.instruments[e['instrument']].get('issuers', [])}:
                    if not simulation.agents_of_type(model_data.CLASSES[i]):
                        make(i, f'issuer {i}')
                before = {n: dict(vars(a)) for n, a in agents.items()}
                try:
                    Ledger(simulation).apply(transaction['id'], payer, receiver, 10.0)
                except Exception as error:
                    result.add(finding('UN-06', 'blocking', f'The payment "{transaction["label"]}" '
                                       'cannot be made', [transaction['id']],
                                       technical=f'{type(error).__name__}: {error}'))
                    return
                change = {}
                for name, agent in agents.items():
                    for account, variable in model_data.STOCKS.get(agent.type, {}).items():
                        instrument, side = account.split('.')
                        delta = getattr(agent, variable) - before[name][variable]
                        change[instrument] = change.get(instrument, 0) + \
                            (delta if side == 'asset' else -delta)
                gap = {i: d for i, d in change.items() if abs(d) > 1e-9
                       and spec.instruments[i]['kind'] == 'financial'}
                paid = abs(before['payer'].get(_means(model_data, payer, transaction), 0)
                           - getattr(payer, _means(model_data, payer, transaction), 0) - 10) < 1e-9
                if not paid:  # who issues the money pays by owing more
                    paid = abs(sum((getattr(payer, variable) - before['payer'][variable])
                                   * (1 if account.endswith('.asset') else -1) for account, variable
                                   in model_data.STOCKS.get(payer.type, {}).items() if spec.instruments[
                                       account.split('.')[0]]['kind'] == 'financial') + 10) < 1e-9
                owed = model_data.STOCKS.get(payer.type, {}).get(
                    f'{transaction["instrument"]}.liability')
                if not paid and owed:  # an issuer that redeems another debt with its own money
                    paid = abs(getattr(payer, owed) - before['payer'][owed] - 10) < 1e-9
                problem = None
                if gap:
                    instrument, amount = next(iter(gap.items()))
                    problem = (f'After a payment "{transaction["label"]}" of 10, '
                               f'{spec.instruments[instrument]["label"].lower()} of all sectors '
                               f'together changed by {amount:g}. Each payment needs both sides')
                elif not paid and transaction.get('kind', 'payment') == 'payment':
                    problem = f'"{transaction["label"]}": the payer does not pay the amount'
                result.add(problem and finding('UN-06', 'blocking', problem, [transaction['id']]))


def _means(model_data, agent, transaction):
    return model_data.STOCKS.get(agent.type, {}).get(f'{transaction["instrument"]}.asset', '')


# ----------------------------------------------------------------------
# tests written into the project
# ----------------------------------------------------------------------

def run_project_tests(project, items, result, without=()):
    """UN-07: the tests in tests/, in economic words where they name an equation."""
    if not (project / 'tests').is_dir():
        return
    suite = unittest.TestSuite()

    def collect(tests):
        for test in tests:
            if isinstance(test, unittest.TestSuite):
                collect(test)
            elif test.id() in without:
                continue
            elif not items or any(i in (inspect.getdoc(getattr(
                    test, getattr(test, '_testMethodName', ''), None)) or '') for i in items):
                suite.addTest(test)
    collect(unittest.TestLoader().discover(str(project / 'tests')))
    outcome = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    known = {i for f in result.findings if f['severity'] == 'blocking' for i in f['items']}
    result.passed += outcome.testsRun - len(outcome.failures) - len(outcome.errors)
    for test, trace in outcome.failures + outcome.errors:
        text = test.shortDescription() or test.id()
        item = text.removeprefix('Equation: ').strip() if text.startswith('Equation: ') else None
        if item in known:
            continue
        result.add(finding('UN-07', 'blocking', f'A test of the model fails: {text}',
                           [item] if item else [], technical=trace[-1500:]))


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--items', default='')
    parser.add_argument('--without', default='', help='tests that are out of date')
    parser.add_argument('--time-limit', type=float, default=300)
    parser.add_argument('--memory-limit', type=float, default=4)
    args = parser.parse_args(argv)
    project = Path(args.project).resolve()

    def write(data):
        Path(args.out).write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')

    def stop():
        write({'timeout': True, 'findings': [], 'passed': 0, 'failed': 0})
        os._exit(3)
    timer = threading.Timer(args.time_limit, stop)
    timer.daemon = True
    timer.start()
    limit_memory(args.memory_limit)
    sys.dont_write_bytecode = True
    os.chdir(project)
    sys.path[:0] = [str(project)]
    spec = Spec(load(project))
    items = {i for i in args.items.split(',') if i}
    result = Result()
    check_equations(spec, items, result)
    # agents and markets may still be unfinished; these need only the fixed parts
    for market in spec.data['markets']:
        if not items or market['id'] in items:
            check_matching(spec, market, result)
            check_switching(spec, market, result)
    for transaction in spec.data['transactions']:
        if not items or transaction['id'] in items:
            check_payment(spec, transaction, result)
    run_project_tests(project, items, result, set(args.without.split(',')))
    write({'findings': result.findings, 'passed': result.passed, 'failed': result.failed})
    return 0


if __name__ == '__main__':
    sys.exit(main())
