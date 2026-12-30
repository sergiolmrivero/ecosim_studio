"""Steady state, matching rules and economic checks (milestone 5)."""
import copy
import random
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pandas as pd
import paper
import small
from ecosim_studio import calibration, checks, generate, spec, validation, workflow
from ecosim_studio.calibration.steady_state import SteadyState
from ecosim_studio.checks import runs
from ecosim_studio.model_template.spaces.matching import RULES
from ecosim_studio.model_template.utils.vintages import vintages
from ecosim_studio.project import ProjectError, blocking, read_json, schema_findings, write_json
from ecosim_studio.tools import Toolbox

MISPRINTS = {'T2 profits, households': 2376.6, 'T2 profits, banks': 179.2}


def codes(findings):
    return [f['code'] for f in findings]


class Paper(unittest.TestCase):
    """CAL-02, with the inputs of the paper."""

    def solve(self, definition=None, **request):
        return SteadyState.solve({**paper.REQUEST, **request}, definition or paper.specification(), {})

    def values(self, **request):
        values, findings, residuals = self.solve(**request)
        self.assertEqual(findings, [])
        self.assertLess(max(map(abs, residuals.values())), 1e-9)
        return {**{k: v[0] for k, v in paper.GIVEN.items()},
                **{v['variable']: v['value']['value'] for v in values}}

    def test_tables(self):
        value = self.values()
        for entry, (number, printed) in paper.tables(value).items():
            with self.subTest(entry):
                printed = MISPRINTS.get(entry, printed)
                half_digit = 0.05 if printed != 110704 else 0.5   # printed without decimals
                self.assertLessEqual(abs(number - printed), half_digit + 1e-6)
        for name, printed in paper.TABLE_3.items():
            with self.subTest(name):
                self.assertLess(abs(value[name] / printed - 1), 1.2e-4)

    def test_without_growth(self):
        """With constant prices no stock changes, and firms use all profits kept to hold no more debt."""
        definition = paper.specification()
        definition.variables['model.payout']['initial']['value'] = 1.0
        definition.variables['model.bank_payout']['initial']['value'] = 1.0
        found = SteadyState.solve({**paper.REQUEST, 'growth_rate': 0.0}, definition, {})[1]
        self.assertIn('CA-01', codes(found))    # any debt is constant then: one more value is needed

    def test_redundant_equation(self):
        """One equation of a closed model follows from the others and is a test."""
        budget = ('bank.profit', '(loans + bonds + reserves - deposits) - (last_loans + last_bonds'
                  ' + last_reserves - last_deposits) + taxes + dividends')
        self.assertEqual(self.solve(paper.specification([budget]))[1], [])
        wrong = ('bank.profit', '2 * taxes')
        found = self.solve(paper.specification([wrong]))[1]
        self.assertEqual(codes(blocking(found)), ['CA-07'])
        self.assertIn('contradicts', found[0]['message'])

    def test_too_few_equations(self):
        definition = paper.specification()
        definition.data['equations'] = [e for e in definition.data['equations']
                                        if 'alpha_income' not in e['cases'][0]['expression']]
        found = SteadyState.check(paper.REQUEST, definition, {})
        self.assertEqual([(f['code'], f['items']) for f in found], [('CA-01', ['model.alpha_income'])])

    def test_not_independent(self):
        """As many equations as unknowns, but two say the same."""
        definition = paper.specification()
        equation = next(e for e in definition.data['equations'] if 'alpha_income' in e['cases'][0]['expression'])
        equation['cases'][0]['expression'] = '0 * alpha_income + consumption'
        equation['inputs'] = [i for i in equation['inputs'] if i['name'] == 'alpha_income'] + [
            {'name': 'consumption', 'variable': 'household.consumption'}]
        found = self.solve(definition)[1]
        self.assertEqual(codes(blocking(found)), ['CA-01'])
        self.assertIn('model.alpha_income', found[0]['items'])

    def test_no_solution(self):
        definition = paper.specification()
        equation = next(e for e in definition.data['equations'] if e['output']['variable'] == 'kg_firm.unit_cost')
        equation['cases'] = [{'expression': 'unit_cost + 1'}]
        equation['inputs'] = [{'name': 'unit_cost', 'variable': 'kg_firm.unit_cost'}]
        values, found, _ = self.solve(definition)
        self.assertEqual(codes(blocking(found)), ['CA-07'])
        self.assertIn('kg_firm.unit_cost', found[0]['message'])
        self.assertTrue(values)    # the closest point

    def test_free_and_document_values(self):
        """CA-04 and CA-05."""
        definition = paper.specification()
        definition.variables['model.alpha_wealth']['calibration_class'] = 'free'
        definition.variables['model.alpha_income']['initial'] = {'type': 'constant', 'value': 0.5}
        values, found, _ = self.solve(definition, unknowns=['alpha_income'])
        self.assertEqual(sorted(codes(found)), ['CA-04', 'CA-05'])
        entry = next(v for v in values if v['variable'] == 'model.alpha_income')
        self.assertEqual(entry['document_value'], 0.5)
        self.assertAlmostEqual(entry['value']['value'], 0.38581, 5)

    def test_vintages(self):
        """Step 5: A.42 gives the loan of one period, A.43 the machines."""
        value = self.values()
        loans = vintages(value['cg_firm.loans'], 20, 0.0075)
        self.assertAlmostEqual(sum(left for _, _, left in loans), value['cg_firm.loans'], 6)
        self.assertAlmostEqual(loans[0][1], value['cg_firm.new_loan'], 6)
        machines = vintages(value['cg_firm.capital_value'], 20, 0.0075)
        self.assertAlmostEqual(machines[0][1], value['kg_firm.price'] * 400 / 20, 6)
        self.assertEqual([left for _, _, left in vintages(3, 2)], [2, 1])


class RiskAversion(unittest.TestCase):
    def test_negative(self):
        """CAL-07: the value of the benchmark's file."""
        variable = {'id': 'bank.risk_aversion', 'description': 'Risk aversion towards consumption firms',
                    'nature': 'ratio'}
        for bounds, severity in (({}, 'warning'), ({'min': 0}, 'blocking')):
            found = calibration.limits({**variable, 'bounds': bounds}, -0.799)
            self.assertEqual([(f['code'], f['severity']) for f in found], [('CA-03', severity)])
        self.assertEqual(calibration.limits(variable, 3.92245), [])
        self.assertEqual(calibration.limits({**variable, 'nature': 'flow'}, -1), [])


def steady_equation(data, name, left, formula, **inputs):
    """Add a steady-state equation. Inputs: name=(variable, more fields)."""
    data['equations'].append({
        'id': name, 'name': name, 'kind': 'steady_state', 'owner': name.split('.')[0], 'latex': formula,
        'inputs': [{'name': k, 'variable': v[0], **v[1]} for k, v in inputs.items()],
        'output': {'variable': left}, 'cases': [{'expression': formula}], 'examples': [],
        'provenance': copy.deepcopy(data['equations'][0]['provenance'])})


def calibrated(data):
    """The small model, with the propensity to consume out of money from the steady state."""
    items = {v['id']: v for v in data['variables']}
    items['model.propensity_money']['initial'] = {'type': 'calibrated'}
    items['household.expected_price']['initial'] = {'type': 'calibrated', 'dispersion': 0.05}
    steady_equation(data, 'model.steady_propensity', 'model.propensity_money',
                    '(1 - propensity_income) * income / money', income=('household.income', {}),
                    propensity_income=('model.propensity_income', {}), money=('household.money', {}))
    steady_equation(data, 'household.steady_employment', 'household.employed', 'workers / households',
                    workers=('firm.workers', {'over': 'all firms', 'aggregate': 'sum'}),
                    households=('model.households', {}))
    steady_equation(data, 'firm.steady_sales', 'firm.sales', 'output', output=('firm.output', {}))
    steady_equation(data, 'household.steady_price', 'household.expected_price', 'price',
                    price=('firm.price', {}))


class SmallModel(unittest.TestCase):
    """CAL-01, CAL-02: from the request to a verified run."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def request(self, root, *routines):
        path = 'calibration/requests/steady.json'
        write_json(root / path, {
            'schema_version': '1.0', 'document': 'request', 'scenario': 'baseline',
            'spec_hash': spec.content_hash(spec.load(root)), 'output': 'scenarios/scenarios.json',
            'routines': list(routines)})
        return path

    STEADY = {'routine': 'steady_state', 'growth_rate': 0.0, 'targets': {}}

    def test_whole_way(self):
        root = small.with_code(self.folder / 'model', calibrated)
        self.assertEqual(validation.check_code(root), [])
        self.assertNotIn('steady_', (root / 'agents/equations/firm.py').read_text(encoding='utf-8'))
        self.assertNotIn('steady_', (root / 'tests/test_equations.py').read_text(encoding='utf-8'))
        state = workflow.load(root)
        for entry in state['stages'][:6]:
            entry.update(state='done', inputs_hash=workflow.inputs(root, entry['stage']))
        write_json(root / workflow.WORKFLOW, state)
        path = self.request(root, self.STEADY)
        calibration.approve(root, path, 'Test')
        self.assertEqual(workflow.run_stage(root, 'calibrate', None), 'needs_user')
        need = next(n for n in workflow.approvals_needed(root) if n['action'] == 'calibration_result')
        report = read_json(root / need['content']['report'])
        self.assertEqual(schema_findings('calibration', report), [])
        self.assertEqual(report['result'], 'solved')
        found = {v['variable']: v['value'] for v in report['values']}
        self.assertAlmostEqual(found['model.propensity_money']['value'], 0.2, 9)
        self.assertAlmostEqual(found['household.employed']['value'], 0.9, 9)
        self.assertEqual(found['household.expected_price']['dist']['distribution'], 'lognormal')
        workflow.allow(root, need['action'], need['content'], 'Test')
        self.assertEqual(workflow.run_stage(root, 'calibrate', None), 'done')
        self.assertEqual(validation.check_configuration(root), [])

        path, report = checks.verify(Toolbox(root))
        self.assertIn(report['result'], ('passed', 'passed_with_warnings'), report)
        economic = next(g for g in report['groups'] if g['group'] == 'economic')
        self.assertEqual(economic['checks_run'], 5)
        self.assertNotIn('EC-04', codes(economic.get('findings', [])))

    def test_two_routines(self):
        """CAL-01: a later routine uses the values of an earlier one and may not replace them."""
        def change(data):
            calibrated(data)
            next(v for v in data['variables'] if v['id'] == 'household.money')['initial'] = {'type': 'calibrated'}
        root = small.with_spec(self.folder / 'two', change)
        generate.write_configuration(root)
        direct = {'routine': 'direct_assignment', 'assignments': [{
            'variable': 'household.money', 'source': 'Own assumption', 'value': {'type': 'constant', 'value': 1.125}}]}
        path = self.request(root, direct, self.STEADY)
        calibration.approve(root, path, 'Test')
        report = calibration.run(root, path)[1]
        found = {v['variable']: (v['value'].get('value'), v['routine']) for v in report['values']}
        self.assertEqual(found['household.money'], (1.125, 'direct_assignment'))
        self.assertAlmostEqual(found['model.propensity_money'][0], 0.2, 9)
        path = self.request(root, direct, {**self.STEADY, 'targets': {'household.money': 2}})
        with self.assertRaises(ProjectError):
            calibration.approve(root, path, 'Test')
        path = self.request(root, {**self.STEADY, 'targets': {'wage': 3}})
        with self.assertRaises(ProjectError) as caught:    # the specification says 1
            calibration.approve(root, path, 'Test')
        self.assertIn('CA-08', codes(caught.exception.findings))

    def test_unsolved_keeps_the_scenarios(self):
        def change(data):
            calibrated(data)
            equation = next(e for e in data['equations'] if e['id'] == 'model.steady_propensity')
            equation['cases'] = [{'expression': 'propensity + 1 + 0 * income'}]
            equation['inputs'] = [{'name': 'propensity', 'variable': 'model.propensity_money'},
                                  {'name': 'income', 'variable': 'household.income'}]
        root = small.with_spec(self.folder / 'unsolved', change)
        generate.write_configuration(root)
        before = read_json(root / 'scenarios/scenarios.json')
        path = self.request(root, self.STEADY)
        calibration.approve(root, path, 'Test')
        report = calibration.run(root, path)[1]
        self.assertEqual(report['result'], 'not_solved')
        self.assertEqual(schema_findings('calibration', report), [])
        self.assertEqual(read_json(root / 'scenarios/scenarios.json'), before)


def order(name, quantity, price=None):
    return SimpleNamespace(agent=SimpleNamespace(name=name), quantity=quantity, price=price)


def trade(rule, demands, offers, seed=1):
    """[(buyer, seller, quantity)] of all trades."""
    done = []
    for demand, offer in rule.meetings(demands, offers, random.Random(seed)):
        quantity = min(demand.quantity, offer.quantity)
        demand.quantity -= quantity
        offer.quantity -= quantity
        done.append((demand.agent.name, offer.agent.name, quantity))
    return done


class Matching(unittest.TestCase):
    """MOD-03, MOD-04."""

    def test_switching_frequency(self):
        from ecosim_studio.expressions import calculate
        number, prices, partners = 100_000, [], dict.fromkeys(range(100_000), 'old')

        def probability(new, old):
            prices.append((new, old))
            return calculate('1 - exp(e * (new - old) / old)', {'e': 3.46574, 'new': new, 'old': old}) \
                if len(prices) == 1 else 0.5
        rule = RULES['partner_switching'](5, probability=probability, partners=partners)
        done = trade(rule, [order(i, 1) for i in range(number)],
                     [order('old', number, 1.0), order('new', number, 0.8)])
        share = Counter(seller for _, seller, _ in done)['new'] / number
        self.assertTrue(0.49 < share < 0.51, share)
        self.assertEqual(set(prices), {(0.8, 1.0)})
        self.assertAlmostEqual(calculate('1 - exp(3.46574 * (0.8 - 1) / 1)', {}), 0.5, 5)
        self.assertEqual(Counter(partners.values())['new'], round(share * number))

    def test_switching_cases(self):
        def one(last, probability, prices, quantity=1, supply=10, **more):
            partners = {'b': last}
            rule = RULES['partner_switching'](None, probability=lambda new, old: probability,
                                              partners=partners, **more)
            done = trade(rule, [order('b', quantity)], [order(n, supply, p) for n, p in prices.items()])
            return [(s, q) for _, s, q in done], partners['b']
        prices = {'x': 1.0, 'y': 0.9, 'z': 1.2}
        self.assertEqual(one('x', 1, prices), ([('y', 1)], 'y'))
        self.assertEqual(one('x', 0, prices), ([('x', 1)], 'x'))
        self.assertEqual(one('y', 1, prices), ([('y', 1)], 'y'))             # nothing better
        self.assertEqual(one('gone', 0, prices), ([('y', 1)], 'y'))          # last seller has no offer
        self.assertEqual(one('x', 1, prices, lower=False), ([('z', 1)], 'z'))  # a rate received
        self.assertEqual(one('x', 0, prices, 25), ([('x', 10), ('y', 10), ('z', 5)], 'x'))
        self.assertEqual(one('x', 0, prices, 25, try_others=False), ([('x', 10)], 'x'))

    def test_best_price(self):
        offers = [order('a', 3, 2.0), order('b', 3, 1.0), order('c', 3, 3.0)]
        self.assertEqual(trade(RULES['best_price'](3), [order('x', 7)], offers),
                         [('x', 'b', 3), ('x', 'a', 3), ('x', 'c', 1)])
        # 10 of 100 workers are seen: one firm hires 10 at most, or one of 10 for each vacant job
        def workers():
            return [order(i, 1, 5 + i / 100) for i in range(100)]
        self.assertEqual(len(trade(RULES['best_price'](10), [order('f', 50)], workers())), 10)
        done = trade(RULES['best_price'](10, per_unit=True), [order('f', 50)], workers())
        self.assertEqual(len({s for _, s, _ in done}), 50)
        self.assertLess(sum(s for _, s, _ in done[:20]) / 20, 25)    # the cheap ones first

    def test_seen_sellers_are_different(self):
        rule = RULES['best_price'](4)
        for seed in range(50):
            done = trade(rule, [order('x', 100)], [order(i, 1, 1.0) for i in range(6)], seed)
            self.assertEqual(len({s for _, s, _ in done}), 4)

    def test_rule_changes_no_class(self):
        """MOD-03: one entry of the data changes, no market class."""
        definition = spec.Spec(small.read_spec())
        before, files = generate.model_data(definition), generate.skeletons(definition)
        definition.markets['goods_market']['matching'] = {
            'rule': 'best_price', 'partners_observed': 3, 'better_offer': 'lower'}
        after = generate.model_data(definition)
        self.assertEqual(generate.skeletons(definition), files)
        self.assertEqual([k for k in after if after[k] != before[k]], ['MARKETS'])
        self.assertEqual(after['MARKETS']['labor_market'], before['MARKETS']['labor_market'])


def switching(data):
    """The goods market of the small model with the rule of the paper."""
    base = next(v for v in data['variables'] if v['id'] == 'model.markup')
    for name, value in (('goods_partners', 3), ('intensity', 3.46574)):
        data['variables'].append({**copy.deepcopy(base), 'id': f'model.{name}', 'code_name': name, 'symbol': name,
                                  'description': name, 'unit': '1', 'nature': 'ratio', 'bounds': {'min': 0},
                                  'calibration_class': 'free', 'initial': {'type': 'constant', 'value': value}})
    result = copy.deepcopy(next(v for v in data['variables'] if v['id'] == 'firm.price'))
    data['variables'].append({**result, 'id': 'goods_market.switch_probability', 'owner': 'goods_market',
                              'code_name': 'switch_probability', 'symbol': 'P', 'unit': '1', 'nature': 'ratio',
                              'description': 'Probability of changing the seller', 'bounds': {'min': 0, 'max': 1},
                              'initial': {'type': 'computed', 'placeholder': 0}})
    old = next(e for e in data['equations'] if e['id'] == 'firm.price')
    data['equations'].append({
        **copy.deepcopy(old), 'id': 'goods_market.switch_probability', 'name': 'Changing the seller',
        'owner': 'goods_market', 'latex': 'P', 'output': {'variable': 'goods_market.switch_probability'},
        'inputs': [{'name': 'new_price', 'variable': 'firm.price'}, {'name': 'old_price', 'variable': 'firm.price'},
                   {'name': 'intensity', 'variable': 'model.intensity'}],
        'cases': [{'when': 'new_price < old_price', 'expression':
                   '1 - exp(intensity * (new_price - old_price) / old_price)'}, {'expression': '0'}],
        'examples': [{'inputs': {'new_price': 0.8, 'old_price': 1, 'intensity': 3.46574}, 'expected': 0.5}]})
    market = next(m for m in data['markets'] if m['id'] == 'goods_market')
    market['matching'] = {'rule': 'partner_switching', 'partners_observed': 'model.goods_partners',
                          'intensity_of_choice': 'model.intensity', 'better_offer': 'lower', 'keeps_partner': True,
                          'switching_equation': 'goods_market.switch_probability'}
    market['rationing']['residual_demand'] = 'try_observed_partners'


BODY = ('raise NotImplementedError(\'goods_market.switch_probability\')',
        'if new_price < old_price:\n            return 1 - math.exp(intensity * (new_price - old_price) / old_price)\n'
        '        return 0')


class SwitchingModel(unittest.TestCase):
    def test_verified(self):
        """The small model with partner switching: equation, frequency, accounts, same seed."""
        with tempfile.TemporaryDirectory() as folder:
            root = small.with_code(Path(folder) / 'model', switching)
            path = root / 'agents/equations/goods_market.py'
            text = path.read_text(encoding='utf-8')
            self.assertIn(BODY[0], text)
            path.write_text(text.replace(*BODY), encoding='utf-8')
            # firms ask different prices, so that there is something to choose
            firm = root / 'agents/firm.py'
            text = firm.read_text(encoding='utf-8')
            old = 'self.price = equations.price(economy.markup, economy.wage, economy.productivity)'
            self.assertIn(old, text)
            firm.write_text(text.replace(old, old + '\n        self.price *= 1 + 0.02 * int(self.name[-1])'),
                            encoding='utf-8')
            small.allow_run(root)
            box = Toolbox(root)
            unit = box.run_tests()
            self.assertEqual([f for f in unit['findings'] if f['code'] == 'UN-05'], [])
            report = checks.verify(box)[1]
            self.assertIn(report['result'], ('passed', 'passed_with_warnings'), report)
            frame = runs.frames(box.execution_dir(report['execution']))['space', 'Goods_Market']
            self.assertTrue(((frame['switch_probability'] > 0) & (frame['switch_probability'] < 1)).any())

    def test_inputs_of_the_equation(self):
        data = small.read_spec()
        switching(data)
        self.assertEqual(blocking(spec.check(data)), [])
        inputs = next(e for e in data['equations'] if e['id'] == 'goods_market.switch_probability')['inputs']
        inputs[2]['variable'] = 'household.money'
        self.assertEqual(codes(spec.check(data)), ['ST-01'])


class Economic(unittest.TestCase):
    """VER-05: EC-01 to EC-04."""

    def setUp(self):
        self.data = small.read_spec()
        self.spec = spec.Spec(self.data)

    def frames(self, **tables):
        """Pretend results: {class or space: {column: values by period}}."""
        found = {}
        for name, columns in tables.items():
            number = len(next(iter(columns.values())))
            kind = 'space' if name.endswith('_Market') else 'agent'
            found[kind, name] = pd.DataFrame({'scenario': 'baseline', 'run': 0, 'step': range(number), **columns})
        return mock.patch.object(runs, 'frames', lambda folder: found)

    def test_negative_price_stops(self):
        with tempfile.TemporaryDirectory() as folder:
            box = Toolbox(small.with_code(Path(folder) / 'model'))
            run = box.start_run(scenario='baseline', seed=1, periods=5)['execution']
            box.wait(run)
            data = runs.frames(box.execution_dir(run))
        frame = data['agent', 'Firm']
        frame.loc[frame['step'] == 3, 'price'] = -1.0
        with mock.patch.object(runs, 'frames', lambda folder: data):
            found = runs.values_possible(None, self.spec)
        self.assertEqual(codes(blocking(found)), ['EC-01'])
        for part in ('Period 4', 'firm', 'price'):
            self.assertIn(part, found[0]['message'].lower() if part != 'Period 4' else found[0]['message'])

    def test_collapse(self):
        with self.frames(Goods_Market={'traded_quantity': [100, 90, 40]}):
            self.assertEqual(codes(runs.stable(None, self.spec)), ['EC-03'])
        with self.frames(Goods_Market={'traded_quantity': [100, 60, 190]}):
            self.assertEqual(runs.stable(None, self.spec), [])
        with self.frames(Labor_Market={'traded_quantity': [90, 40], 'unsold_supply': [10, 60]}):
            found = runs.stable(None, self.spec)
            self.assertIn('unemployment is 60%', found[0]['message'])

    def test_far_from_the_steady_state(self):
        steady = {'firm.price': 0.625, 'firm.sales': 18, 'firm.dividends': 2.25}
        with self.frames(Firm={'price': [0.63], 'sales': [17.0], 'dividends': [9.0]}):
            self.assertEqual(runs.near_steady_state(None, self.spec, steady), [])
        with self.frames(Firm={'price': [0.63], 'sales': [12.0], 'dividends': [9.0]}):
            found = runs.near_steady_state(None, self.spec, steady)
            self.assertEqual([(f['code'], f['items']) for f in found], [('EC-02', ['firm.sales'])])

    def test_no_rule_for_debts(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder) / 'results/sfc/baseline/run_0'
            run.mkdir(parents=True)
            (run / 'solvency.csv').write_text(
                'period,kind,item,number,example,amount\n3,unpaid,wage_payment,2,FM_1,4.5\n'
                '5,net_worth,Firm,1,FM_2,-7\n6,net_worth,Firm,2,FM_2,-9\n', encoding='utf-8')
            for t in self.data['transactions']:
                t.pop('if_insufficient_funds', None)
            found = runs.solvency(folder, self.spec)
            self.assertEqual([(f['code'], f['period']) for f in found], [('EC-04', 3), ('EC-04', 5)])
            self.spec.transactions['wage_payment']['if_insufficient_funds'] = 'pay_available'
            self.spec.agents['firm']['if_net_worth_negative'] = 'The firm goes on and may borrow'
            self.assertEqual(runs.solvency(folder, self.spec), [])


if __name__ == '__main__':
    unittest.main()
