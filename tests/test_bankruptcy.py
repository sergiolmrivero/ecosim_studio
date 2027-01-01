"""MOD-08 and VER-06: loans, bankruptcies, stylized facts."""
import csv
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

import credit
import small
from ecosim_studio import spec
from ecosim_studio.checks import empirical, runs
from ecosim_studio.project import blocking, schema_findings
from ecosim_studio.tools import Toolbox, call


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def simulate(self, periods, number=1, **choices):
        box = Toolbox(credit.project(self.folder / 'model', periods=periods, **choices))
        run = box.start_run('baseline', runs=number, periods=periods, purpose='analyse')['execution']
        self.assertEqual(box.wait(run), 'done', box.get_run_status(run)['findings'])
        return box, run, box.execution_dir(run) / 'results/sfc/baseline/run_0'


def table(path):
    with open(path, encoding='utf-8', newline='') as file:
        return list(csv.reader(file))


def net_worth(folder):
    """{sector: change of net worth from the start to the end}"""
    ends = []
    for when in ('initial', 'final'):
        rows = table(folder / f'balance_sheet_{when}.csv')
        ends.append(dict(zip(rows[0][1:], map(float, rows[-1][1:]))))
    return {k: round(ends[1][k] - ends[0][k], 9) for k in ends[0]}


class Examples(Case):
    """The three worked examples of docs/06-generated-model.md, and the capital firm."""

    def one_firm(self, machines, debt, kind='cg_firm', **more):
        """A firm without money misses its wages; nothing else happens in the period."""
        other = 'kg_firm' if kind == 'cg_firm' else 'cg_firm'
        values = {'model.wages': 5.0, 'model.wage_spread': 0.0, 'model.spending': 0.0,
                  'model.cushion': -1.0, 'model.service': 0, f'{kind}.deposits': 0.0,
                  f'{kind}.loans': debt, f'{other}.loans': 0.0, f'{other}.deposits': 100.0,
                  'cg_firm.machines': machines, 'household.deposits': 50.0, 'bank.loans': debt,
                  'bank.deposits_liability': 300.0, 'bank.reserves': 300.0,
                  'central_bank.reserves_liability': 300.0, **more}
        return self.simulate(1, values=values, sizes={'household': 4, 'cg_firm': 1, 'kg_firm': 1, 'bank': 1})

    def test_loss_is_shared(self):
        box, run, folder = self.one_firm(100.0, 80.0)
        change = net_worth(folder)
        # the other firm paid 5 of wages to a household
        self.assertEqual((change['household'] - 5, change['bank'], change['cg_firm']), (-50, -30, 80))
        self.assertEqual(change['Sum'], 0)
        self.assertEqual(box.check_accounting(run)['findings'], [])
        rows = table(folder / 'flow_matrix_final.csv')
        self.assertEqual(float(next(r for r in rows if r[0] == 'Machine sale')[2]), -50)

    def test_sale_covers_the_debt(self):
        box, run, folder = self.one_firm(100.0, 40.0)
        change = net_worth(folder)
        self.assertEqual((change['household'] - 5, change['bank'], change['cg_firm']), (-40, 0, 40))
        self.assertEqual(box.check_accounting(run)['findings'], [])

    def test_capital_firm_has_no_collateral(self):
        box, run, folder = self.one_firm(100.0, 80.0, 'kg_firm')
        change = net_worth(folder)
        self.assertEqual((change['household'] - 5, change['bank'], change['kg_firm']), (0, -80, 80))
        self.assertEqual(box.check_accounting(run)['findings'], [])

    def test_bank(self):
        """Loans 1000, net worth -20: deposits are cut by 80, in proportion."""
        box, run, folder = self.simulate(1, values={
            'model.wages': 0.0, 'model.wage_spread': 0.0, 'model.spending': 0.0, 'model.cushion': -1.0,
            'model.service': 0, 'cg_firm.loans': 1000.0, 'cg_firm.machines': 5000.0,
            'cg_firm.deposits': 220.0, 'kg_firm.loans': 0.0, 'kg_firm.deposits': 0.0,
            'household.deposits': 200.0, 'bank.loans': 1000.0, 'bank.deposits_liability': 1020.0,
            'bank.reserves': 0.0, 'central_bank.reserves_liability': 0.0},
            sizes={'household': 4, 'cg_firm': 1, 'kg_firm': 1, 'bank': 1})
        change = net_worth(folder)
        self.assertEqual((change['bank'], change['household'] + change['cg_firm'], change['Sum']), (80, -80, 0))
        self.assertAlmostEqual(change['household'], -80 * 800 / 1020, 8)
        self.assertEqual(box.check_accounting(run)['findings'], [])


class Long(Case):
    def test_accounts_close_with_many_bankruptcies(self):
        box, run, folder = self.simulate(400, 2)
        self.assertEqual(box.check_accounting(run)['findings'], [])
        self.assertEqual(runs.solvency(box.execution_dir(run), box.spec()), [])
        kinds = Counter(r[1] for r in table(folder / 'bankruptcies.csv')[1:])
        self.assertTrue(min(kinds[k] for k in ('CgFirm', 'KgFirm', 'Bank')) > 20, kinds)

    def test_without_a_rule(self):
        """MOD-08: a model without rules ends with EC-04."""
        box, run, _ = self.simulate(60, rules=False)
        self.assertEqual(box.check_accounting(run)['findings'], [])
        found = blocking(runs.solvency(box.execution_dir(run), box.spec()))
        self.assertEqual({f['code'] for f in found}, {'EC-04'})
        self.assertEqual({i for f in found for i in f['items']},
                         {'wage_payment', 'loan_interest', 'loan_repayment', 'cg_firm'})


class Rules(unittest.TestCase):
    def problems(self, change):
        data = credit.description()
        change(data)
        self.assertEqual(schema_findings('model-spec', data), [])
        return ' '.join(f['message'] for f in spec.check(data) if f['severity'] == 'blocking')

    def test_complete(self):
        self.assertEqual(self.problems(lambda d: None), '')

    def test_incomplete(self):
        def no_event(d):
            d['phases'] = [p for p in d['phases'] if p['id'] != 'banks_fail']
        self.assertIn('bankruptcy of bank does not appear', self.problems(no_event))
        self.assertIn('need "contract"', self.problems(lambda d: d['instruments'][1].pop('contract')))

        def payment(d):
            next(t for t in d['transactions'] if t['id'] == 'bad_debt')['kind'] = 'payment'
        self.assertIn('must be a transaction of the kind "write_off"', self.problems(payment))


class Facts(unittest.TestCase):
    """VER-06. The series are made here, so the right answers are known."""

    def setUp(self):
        self.data = small.read_spec()
        self.data['indicators'] = [
            {'id': 'output', 'variables': ['firm.output']},
            {'id': 'consumption', 'variables': ['firm.sales']},
            {'id': 'inflation', 'variables': ['firm.price'], 'statistic': 'mean', 'growth': True},
            {'id': 'firm_size', 'variables': ['firm.output']}]

    def facts(self, periods=300, **more):
        rng, frames = np.random.default_rng(3), []
        for run in range(4):
            wave = np.zeros(periods)
            for t in range(1, periods):
                wave[t] = 0.85 * wave[t - 1] + rng.normal(0, 0.01)
            sizes = rng.lognormal(0, 1, 60)
            for n, size in enumerate(sizes):
                output = size * np.exp(0.002 * np.arange(periods) + wave)
                frames.append(pd.DataFrame({
                    'scenario': 'baseline', 'run': run, 'step': range(periods), 'agent_name': f'F{n}',
                    'output': output, 'sales': size * np.exp(0.002 * np.arange(periods) + 0.5 * wave),
                    'price': np.exp(np.cumsum(0.001 + 0.1 * np.roll(wave, 2)))}))
        found = {('agent', 'Firm'): pd.concat(frames, ignore_index=True)}
        self.assertEqual(schema_findings('model-spec', self.data), [])
        with mock.patch.object(runs, 'frames', lambda folder, **_: found):
            return empirical.facts(None, spec.Spec(self.data), **more)

    def test_known_series(self):
        result = self.facts()
        by = {f['fact']: f for f in result['facts']}
        volatility = by['Volatility of consumption, relative to output']
        self.assertAlmostEqual(volatility['measured'], 0.5, 6)
        self.assertEqual(volatility['verdict'], 'agrees')
        prices = by['Inflation and output: largest correlation']
        self.assertIn('2 periods after output', prices['result'])
        self.assertEqual(prices['verdict'], 'agrees')
        self.assertEqual(by['Sizes of firms are skewed to the right: skewness']['verdict'], 'agrees')
        self.assertEqual(by['Volatility of investment, relative to output']['verdict'], 'not defined')
        self.assertEqual({f['code'] for f in result['facts']}, {f'EM-0{n}' for n in range(1, 10)})
        for f in result['facts']:
            self.assertTrue(f['target'] and f['result'] and f['verdict'])

    def test_too_few_periods(self):
        result = self.facts(burn_in=250)
        self.assertEqual({f['verdict'] for f in result['facts']}, {'too few data', 'not defined'})

    def test_trend_is_removed(self):
        self.assertLess(np.abs(empirical.cycle(3 + 0.2 * np.arange(200.0), 1600.0)).max(), 1e-8)

    def test_of_a_real_run(self):
        with tempfile.TemporaryDirectory() as folder:
            def change(data):
                data['indicators'] = self.data['indicators']
            box = Toolbox(small.with_code(Path(folder) / 'model', change))
            run = box.start_run('baseline', runs=2, periods=130, purpose='analyse')['execution']
            self.assertEqual(box.wait(run), 'done')
            answer = call(box, 'stylized_facts', {'execution': run, 'burn_in': 20})
            self.assertEqual((answer['runs'], answer['periods']), (2, 110), answer)
            self.assertTrue((box.root / answer['path']).is_file())
            self.assertIn(answer['facts'][0]['verdict'], ('agrees', 'does not agree'))


if __name__ == '__main__':
    unittest.main()
