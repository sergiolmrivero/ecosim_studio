"""Fixed parts of a model: values of the economy, opening balances, unit values, issuers of money."""
import csv
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import credit
import small
from ecosim_studio import generate, spec, validation
from ecosim_studio.calibration import sweep
from ecosim_studio.checks import runs
from ecosim_studio.project import ProjectError, blocking
from ecosim_studio.tools import Toolbox

DESCRIPTION = credit.description


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def credit(self, change=lambda data: None, **bodies):
        """The credit economy with another specification, and code added to its classes."""
        def description(**choices):
            data = DESCRIPTION(**choices)
            change(data)
            return data
        bodies = {k: credit.BODIES[k] + v for k, v in bodies.items()}
        with mock.patch.object(credit, 'description', description), mock.patch.dict(credit.BODIES, bodies):
            return Toolbox(credit.project(self.folder / 'model', periods=3))

    def simulate(self, box, runs=1):
        run = box.start_run('baseline', runs=runs, periods=3, purpose='analyse')['execution']
        box.wait(run)
        return box.get_run_status(run), box.execution_dir(run)

    def row(self, folder, label):
        """{sector: value} of a row of the first balance sheet."""
        with open(folder / 'results/sfc/baseline/run_0/balance_sheet_initial.csv', encoding='utf-8',
                  newline='') as file:
            head, *rows = csv.reader(file)
        return dict(zip(head[1:], map(float, next(r for r in rows if r[0] == label)[1:])))


class ValuesOfTheEconomy(Case):
    """ST-08: an economic agent records what the specification lets it determine."""

    def model(self, actor='firm', kind='variable', name='firm', more=lambda data: None):
        def change(data):
            variable = {**next(v for v in data['variables'] if v['id'] == 'firm.expected_sales'),
                        'id': 'model.activity', 'owner': 'model', 'code_name': 'activity',
                        'description': 'Activity', 'initial': {'type': 'constant', 'value': 5.0}}
            equation = {**next(e for e in data['equations'] if e['id'] == 'firm.output'),
                        'id': 'model.activity', 'owner': 'model', 'name': 'Activity',
                        'inputs': [{'name': 'last', 'variable': 'model.activity', 'lag': 1}],
                        'output': {'variable': 'model.activity'}, 'cases': [{'expression': 'last + 1'}],
                        'examples': [{'inputs': {'last': 5.0}, 'expected': 6.0}]}
            data['variables'].append(variable)
            data['equations'].append(equation)
            next(p for p in data['phases'] if p['id'] == 'firm_closing')['actions'].append(
                {'uses': 'equation', 'ref': 'model.activity', 'actor': actor})
            more(data)
        root = small.with_code(self.folder / f'{actor}_{kind}_{name}', change, allow=False)
        path = root / 'agents/equations/model.py'
        path.write_text(path.read_text().replace("raise NotImplementedError('model.activity')", 'return last + 1'))
        path = root / f'agents/{name}.py'
        method = '    def firm_closing(self):' if name == 'firm' else '    def household_plans(self):'
        text = path.read_text()
        self.assertIn(method, text)
        path.write_text(text.replace(method, '    def start_run(self):\n        super().start_run()\n'
                                     '        if self.economy.activity != 5:\n'
                                     '            raise ValueError("left over from the last run")\n\n'
                                     f'{method}\n        self.economy.activity = economy_equations.activity('
                                     'self.economy.activity)').replace(
            'from agents.model_agent', 'from agents.equations.model import ModelEquations as economy_equations\n'
            'from agents.model_agent', 1))
        small.allow_run(root)
        return root

    def changes(self, root):
        return [f['message'] for f in blocking(validation.check_code(root))
                if f['code'] == 'ST-08' and 'whole economy' in f['message']]

    def test_only_the_named_agent(self):
        self.assertEqual(self.changes(self.model()), [])
        self.assertEqual(len(self.changes(self.model(name='household'))), 1)

    def test_never_a_parameter(self):
        root = small.with_code(self.folder / 'model', replace={'agents/firm.py': (
            '    def production(self):', '    def production(self):\n        self.economy.wage = 2')})
        self.assertEqual(len(self.changes(root)), 1)
        data = small.read_spec()
        data['phases'][0]['actions'].append({'uses': 'equation', 'ref': 'firm.price', 'actor': 'firm'})
        next(e for e in data['equations'] if e['id'] == 'firm.price')['output']['variable'] = 'model.wage'
        self.assertEqual(spec.Spec(data).records('firm'), set())

    def test_each_run_starts_again(self):
        box = Toolbox(self.model())
        status, _ = self.simulate(box, runs=2)
        self.assertEqual(status['state'], 'done', status['findings'])
        # without this option the second run notices what the first one left
        path = box.root / generate.CONFIG_FILES[1]
        path.write_text(path.read_text().replace('"reset_scenario_each_run": true',
                                                 '"reset_scenario_each_run": false'))
        with mock.patch.object(validation, 'check_configuration', lambda *_: []):  # it refuses a changed file
            self.assertIn('left over', str(self.simulate(box, runs=2)[0]['findings']))

    def test_recorded_in_the_results(self):
        def indicators(data):
            data['indicators'] = [{'id': 'output', 'variables': ['model.activity']},
                                  {'id': 'inflation', 'variables': ['model.activity'], 'growth': True}]
            # a name that is also a method of the national accounts
            data['variables'].append({**next(v for v in data['variables'] if v['id'] == 'model.activity'),
                                      'id': 'model.net_worth', 'code_name': 'net_worth',
                                      'kind': 'parameter', 'determination': 'exogenous',
                                      'calibration_class': 'pre_steady_state'})
        box = Toolbox(self.model(more=indicators))
        self.assertEqual(blocking(validation.check_code(box.root)), [])
        run = box.start_run('baseline', runs=2, periods=120, purpose='analyse')['execution']
        self.assertEqual(box.wait(run), 'done', box.get_run_status(run))
        self.assertTrue(box.check_accounting(run)['ok'])
        firms = box.spec().agents['firm']['population']['value']
        rows = box.query_results(run, 'model', ['activity', 'net_worth'], periods=[0, 2])['rows']
        self.assertEqual([r[1:] for r in rows],
                         [[n, t, 5.0 + firms * (t + 1), 5.0] for n in range(2) for t in range(3)])
        self.assertIn('model.activity', {o['id'] for o in sweep.choices(box.spec())['outcomes']})

        def output(answer):
            return next(f for f in answer['facts'] if f['fact'].startswith('The cycle of output'))
        self.assertIn('measured', output(box.stylized_facts(run, burn_in=0)))
        # a run from before these values were recorded
        everything = runs.observers
        with mock.patch.object(runs, 'observers', lambda folder: {
                k: o for k, o in everything(folder).items() if k[1] != generate.ECONOMY}):
            answer = box.stylized_facts(run, burn_in=0)
        self.assertEqual((output(answer)['verdict'], output(answer)['result']),
                         ('not defined', 'not recorded in this run: model.activity'))
        self.assertEqual(answer['periods'], 120)

    def test_models_without_such_values_stay_as_they_are(self):
        data = spec.Spec(small.read_spec())
        self.assertNotIn(generate.ECONOMY, generate.model_json(data)['spaces'])
        self.assertNotIn(generate.ECONOMY_FILE, generate.fixed_files(data))
        self.assertNotIn('RECORDED', generate.model_data(data))


OPEN_HOUSEHOLDS = '''
    def open_balances(self):
        number = self.members('household').index(self)
        self.ledger.open_balance(self, 'deposits', 'asset', 1.0 + number)
'''
OPEN_BANKS = '''
    def open_balances(self):
        owners = self.total('household', 'deposits') + self.total('cg_firm', 'deposits') + self.total('kg_firm', 'deposits')
        self.ledger.open_balance(self, 'deposits', 'liability', owners / len(self.members('bank')))
'''


class OpeningBalances(Case):
    """ST-09: stocks at the start that differ between agents."""

    def test_different_amounts(self):
        box = self.credit(household=OPEN_HOUSEHOLDS, bank=OPEN_BANKS)
        self.assertEqual([f for f in blocking(validation.check_code(box.root)) if f['code'] == 'ST-09'], [])
        status, folder = self.simulate(box, runs=2)
        self.assertEqual(status['state'], 'done', status['findings'])
        row = self.row(folder, 'Deposits')
        self.assertEqual((row['household'], row['Sum']), (210.0, 0.0))  # 1 + 2 + ... + 20
        self.assertTrue(box.check_accounting(status_id(folder))['ok'])

    def test_unequal_sums_stop_the_run(self):
        status, _ = self.simulate(self.credit(household=OPEN_HOUSEHOLDS))
        self.assertEqual(status['state'], 'failed')
        self.assertIn('Deposits at the start: all agents together own 274, but 264 is owed',
                      status['findings'][0]['message'])

    def test_refused_after_the_start(self):
        late = OPEN_HOUSEHOLDS.replace('open_balances', 'step')
        status, _ = self.simulate(self.credit(household=late, bank=OPEN_BANKS))
        self.assertIn('only before the first period', status['findings'][0]['message'])

    def test_real_assets_are_not_for_the_ledger(self):
        status, _ = self.simulate(self.credit(
            cg_firm="\n    def open_balances(self):\n        self.ledger.open_balance(self, 'machines', 'asset', 1.0)\n"))
        self.assertIn('no financial stock', status['findings'][0]['message'])


class UnitValues(Case):
    """Machines are worth the price of their maker, not that of the goods of their owner."""

    def machines(self, sellers, **more):
        def change(data):
            for name, value in (('cg_firm.price', 0.6093), ('kg_firm.price', 0.4736)):
                data['variables'].append({**next(v for v in data['variables'] if v['id'] == 'bank.rate'),
                                          'id': name, 'owner': name.split('.')[0], 'code_name': 'price',
                                          'description': name, 'initial': {'type': 'constant', 'value': value}})
            stock = next(v for v in data['variables'] if v['id'] == 'cg_firm.machines')
            stock['initial']['value'] = 32
            stock['balance_sheet'].update(unit_value='kg_firm.price', **more)
            for a in data['agents']:
                if a['id'] in ('cg_firm', 'kg_firm'):
                    a['population']['value'] = sellers if a['id'] == 'kg_firm' else 1
                    a.pop('bankruptcy')  # a sale of machines would need their number
                if a['id'] == 'bank':
                    a.pop('bankruptcy')
            data['phases'] = [p for p in data['phases'] if p['kind'] != 'accounting']
            data['transactions'] = [t for t in data['transactions'] if t['amount'] != 'bankruptcy']
            # one firm of each type instead of 6 and 2
            deposits, loans = 200.0 + 8 * (1 + sellers), 10.0 * (1 + sellers)
            for v in data['variables']:
                v['initial']['value'] = {'bank.loans': loans / 2, 'bank.deposits_liability': deposits / 2}.get(
                    v['id'], v['initial']['value'])
        return self.credit(change)

    def test_price_of_the_maker(self):
        status, folder = self.simulate(self.machines(1))
        self.assertEqual(status['state'], 'done', status['findings'])
        self.assertAlmostEqual(self.row(folder, 'Machines')['cg_firm'], 15.1552)

    def test_several_makers(self):
        with self.assertRaises(ProjectError) as caught:
            self.machines(2)
        self.assertIn('which one counts', caught.exception.findings[0]['message'])
        self.folder = self.folder / 'complete'
        for statistic in ('mean', 'max'):
            self.folder = self.folder / statistic
            self.folder.mkdir(parents=True)
            status, folder = self.simulate(self.machines(2, unit_value_statistic=statistic))
            self.assertEqual(status['state'], 'done', status['findings'])
            self.assertAlmostEqual(self.row(folder, 'Machines')['cg_firm'], 15.1552)


class IssuersOfMoney(Case):
    """UN-06: payments by an issuer, here the central bank in the place of a public sector."""

    def found(self, wrong=False):
        effect = credit.effect
        pays = [effect('payer', 'reserves', 'liability', 1), effect('receiver_bank', 'reserves', 'asset', 1),
                effect('receiver_bank', 'deposits', 'liability', 1), effect('receiver', 'deposits', 'asset', 1)]
        redeems = [effect('payer', 'reserves', 'liability', 1), effect('payer', 'bonds', 'liability', -1),
                   effect('receiver', 'bonds', 'asset', -1), effect('receiver', 'reserves', 'asset', 1)]

        def change(data):
            usual = {'effects': pays, 'shortage': 'overdraft', 'instrument': 'reserves'}
            new = [credit.transaction('public_wages', ['central_bank'], ['household'], **usual),
                   credit.transaction('unemployment_benefit', ['central_bank'], ['household'], **usual),
                   credit.transaction('bond_redemption', ['central_bank'], ['bank'], **{**usual, 'effects': redeems})]
            data['transactions'] += new
            data['instruments'].append({'id': 'bonds', 'label': 'Bonds', 'kind': 'financial',
                                        'holders': ['bank'], 'issuers': ['central_bank']})
            for name, value in (('bank.bonds', 5.0), ('central_bank.bonds_liability', 10.0)):
                owner, code = name.split('.')
                data['variables'].append({**next(v for v in data['variables'] if v['id'] == 'bank.reserves'),
                                          'id': name, 'owner': owner, 'code_name': code,
                                          'initial': {'type': 'constant', 'value': value}})
            data['phases'].append({'order': 9, 'id': 'state_pays', 'kind': 'agents', 'actors': ['central_bank'],
                                   'provenance': credit.SURE,
                                   'actions': [{'uses': 'transaction', 'ref': t['id']} for t in new]})
        box = self.credit(change, central_bank='\n    def state_pays(self):\n        """Nothing to pay."""\n')
        if wrong:  # the ledger forgets the debt of the payer
            path = box.root / 'spaces/ledger.py'
            path.write_text(path.read_text().replace(
                "                effects.append((agent, name, effect, effect['sign'] * amount))",
                "                effects.append((agent, name, effect, effect['sign'] * amount * (\n"
                "                    effect['side'] != 'liability')))"))
        with mock.patch.object(validation, 'check_code', (lambda *_: []) if wrong else validation.check_code):
            return {f['items'][0] for f in box.run_tests()['findings'] if f['code'] == 'UN-06'}

    def test_correct_payments_pass(self):
        self.assertEqual(self.found(), set())

    def test_wrong_payments_are_still_found(self):
        self.assertLessEqual({'public_wages', 'unemployment_benefit', 'bond_redemption'}, self.found(wrong=True))


def status_id(folder):
    return folder.name


if __name__ == '__main__':
    unittest.main()
