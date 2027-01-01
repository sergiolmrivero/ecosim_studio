"""The benchmark model of Caiani et al. (2016): calibration, code, accounts, bankruptcies (M7)."""
import copy
import csv
import math
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import benchmark
import paper
from ecosim_studio import calibration, expressions, spec, validation
from ecosim_studio.checks import empirical, runs
from ecosim_studio.project import blocking, schema_findings
from ecosim_studio.tools import Toolbox
from test_steady_state import MISPRINTS


def stressed(data):
    """Prices, wages and rates jump far more than in the paper, and banks get nothing for the machines.

    The agents use a draw of at most 0.9: one above 1 would make a wage or price negative."""
    data['scenarios'].append({
        **copy.deepcopy(data['scenarios'][1]), 'id': 'stress', 'name': 'Many bankruptcies', 'changes': [
            {'variable': 'model.fn_spread', 'value': {'type': 'constant', 'value': 0.3}},
            {'variable': 'model.haircut', 'value': {'type': 'constant', 'value': 0}}]})


class Specification(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = benchmark.parts()[0]
        cls.values, cls.findings, _ = calibration.solve_routines(spec.Spec(cls.data), benchmark.request(cls.data))

    def test_complete(self):
        self.assertEqual(schema_findings('model-spec', self.data), [])
        self.assertEqual([(f['code'], f['items']) for f in spec.check(self.data)],
                         [('CS-02', ['model.growth_rate'])])

    def test_steady_state_of_the_paper(self):
        """Tables 1 and 2 follow from the equations of the specification."""
        self.assertEqual(blocking(self.findings), [])
        value = {v['id']: v['initial'].get('value') for v in self.data['variables']}
        value.update({k: v['value'].get('value') for k, v in self.values.items()})
        # the reference solution has names that the specification replaces
        for old, new in benchmark.RENAMED.items():
            value.setdefault(old, value.get(new))
        for entry, (number, printed) in paper.tables(value).items():
            with self.subTest(entry=entry):
                printed = MISPRINTS.get(entry, printed)
                half_digit = 0.05 if printed != 110704 else 0.5   # printed without decimals
                self.assertLessEqual(abs(number - printed), half_digit + 1e-6)

    def test_largest_loan(self):
        """The closed form of the loan offer against the tree of payments of the paper."""
        def expected_return(loan, cash_flow, rate, duration, risk, recovery):
            service = (rate + 1 / duration) * loan
            default = 1 / (1 + math.exp((cash_flow - risk * service) / service))
            value = 0  # backwards from the last payment
            for paid in reversed(range(duration)):
                balance = loan * (1 - paid / duration)
                value = (1 - default) * (rate * balance + loan / duration + value) + default * recovery * balance
            return value - loan
        for name, recovery, risk in (('bank.cg_loan', 0.5, 3.92245), ('bank.kg_loan', 0, 21.51335)):
            equation = next(e for e in self.data['equations'] if e['id'] == name)
            values = {'amount': 1e9, 'cash_flow': 48.0, 'rate': 0.0075, 'duration': 20, 'risk': risk,
                      'recovery': recovery}
            given = {i['name']: values[i['name']] for i in equation['inputs']}
            loan = expressions.calculate_cases(equation['cases'], given)
            self.assertTrue(0 < loan < 1e9)
            terms = (48.0, 0.0075, 20, risk, recovery)
            self.assertAlmostEqual(expected_return(loan, *terms) / loan, 0, 9)
            self.assertGreater(expected_return(0.9 * loan, *terms), 0)
            self.assertLess(expected_return(1.1 * loan, *terms), 0)


class Model(unittest.TestCase):
    """The generated model with all 8000 households, for a few periods."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = benchmark.build(Path(folder.name) / 'model', stressed, periods=60, runs=1)
        cls.box = Toolbox(cls.root)

    def simulate(self, scenario, periods):
        run = self.box.start_run(scenario, runs=1, periods=periods)['execution']
        self.assertEqual(self.box.wait(run), 'done', self.box.get_run_status(run)['findings'])
        self.assertEqual(self.box.check_accounting(run)['findings'], [])
        folder = self.box.execution_dir(run)
        self.assertEqual(blocking(runs.solvency(folder, self.box.spec())), [])
        return folder

    def test_code(self):
        self.assertEqual(validation.check_code(self.root) + validation.check_configuration(self.root), [])

    def test_baseline_starts_near_the_steady_state(self):
        folder = self.simulate('baseline', 12)
        frames = {key[1]: frame for key, frame in runs.frames(folder).items()}
        unemployment = frames['Labor_Market'].unemployment_rate
        self.assertTrue(unemployment.between(0.04, 0.13).all(), unemployment.tolist())
        # the government spends all its reserves: the budget is closed by new bonds
        with open(next(folder.rglob('balance_sheet_final.csv')), encoding='utf-8', newline='') as file:
            rows = list(csv.reader(file))
        column = rows[0].index('government')
        reserves = next(r for r in rows if r[0].lower().startswith('reserves'))
        self.assertAlmostEqual(float(reserves[column] or 0), 0, 4)
        # twelve periods say nothing about a business cycle, and the table says so
        found = empirical.facts(folder, self.box.spec(), 'baseline', 0)
        self.assertEqual({f['verdict'] for f in found['facts']}, {empirical.FEW})

    def test_accounts_close_when_firms_and_banks_fail(self):
        folder = self.simulate('stress', 60)
        with open(next(folder.rglob('bankruptcies.csv')), encoding='utf-8', newline='') as file:
            kinds = Counter(row['type'] for row in csv.DictReader(file))
        self.assertEqual(set(kinds), {'ConsumptionFirm', 'CapitalFirm', 'Bank'}, kinds)
