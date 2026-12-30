"""Parameter sweeps (CAL-04)."""
import csv
import math
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

import small
import test_routes
from ecosim_studio import calibration, projects, spec, workflow
from ecosim_studio.calibration import sweep
from ecosim_studio.checks import runs
from ecosim_studio.project import ProjectError, blocking, read_json, schema_findings, write_json
from ecosim_studio.tools import Toolbox, call

HOME = Path(__file__).resolve().parent.parent
PART = {'routine': 'parameter_sweep', 'runs_per_point': 2, 'periods': 12, 'first_period': 4,
        'parameters': [{'variable': 'model.markup', 'from': 0.2, 'to': 0.3, 'step': 0.05}],
        'outcomes': ['firm.price', 'household.money:sum']}


def request(root, name='markup', **more):
    path = f'calibration/requests/{name}.json'
    write_json(root / path, {
        'schema_version': '1.0', 'document': 'request', 'scenario': 'baseline',
        'spec_hash': spec.content_hash(spec.load(root)), 'output': 'scenarios/scenarios.json',
        'routines': [{**PART, **more}]})
    return path


class Points(unittest.TestCase):
    def points(self, **part):
        return sweep.points_of(part, {'model.a': 1, 'model.b': 5})

    TWO = [{'variable': 'model.a', 'values': [1, 2]}, {'variable': 'model.b', 'from': 4, 'to': 6, 'step': 1}]

    def test_designs(self):
        self.assertEqual(sweep.values_of({'from': 0.1, 'to': 0.3, 'step': 0.1}), [0.1, 0.2, 0.3])
        self.assertEqual(self.points(parameters=self.TWO), [   # the usual point (1, 5) only once
            {'model.a': 1, 'model.b': 5}, {'model.a': 2, 'model.b': 5},
            {'model.a': 1, 'model.b': 4}, {'model.a': 1, 'model.b': 6}])
        self.assertEqual(len(self.points(parameters=self.TWO, design='grid')), 6)

    def test_latin_hypercube(self):
        part = {'design': 'latin_hypercube', 'points': 10, 'seed': 3, 'parameters': [
            {'variable': 'model.a', 'from': 0, 'to': 10}, {'variable': 'model.b', 'from': 0, 'to': 1}]}
        found = self.points(**part)
        self.assertEqual(found, self.points(**part))
        self.assertNotEqual(found, self.points(**{**part, 'seed': 4}))
        self.assertEqual(sorted(int(p['model.a']) for p in found), list(range(10)))
        self.assertEqual(sorted(int(p['model.b'] * 10) for p in found), list(range(10)))


class Sweep(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = small.with_code(Path(folder.name) / 'model')
        cls.box = Toolbox(cls.root)

    def wrong(self, **more):
        data = read_json(self.root / request(self.root, 'wrong', **more))
        (self.root / 'calibration/requests/wrong.json').unlink()
        found = calibration.check_request(self.root, data)
        if not found:
            found = self.box.sweep_plan(data)['findings']
        self.assertTrue(blocking(found), found)
        return blocking(found)[0]['message']

    def test_three_values_two_runs(self):
        """CAL-04: six runs and one table with six rows."""
        root, before = self.root, read_json(self.root / 'scenarios/scenarios.json')
        path = request(root)
        self.assertEqual(call(root, 'run_calibration', {'request': path})['error'], 'APPROVAL_REQUIRED')
        need = next(n for n in workflow.approvals_needed(root) if n.get('request') == path)
        self.assertIn('Points: 3; runs: 6, each of 12 periods', need['notes'][0])
        workflow.allow(root, 'calibration', need['content'], 'Test')
        started = call(root, 'run_calibration', {'request': path})
        self.assertTrue(started['ok'], started)
        self.assertIn('CA-11', [f['code'] for f in started['findings']])
        execution = started['execution']
        self.assertEqual(self.box.wait(execution), 'done')
        found = call(root, 'sweep_results', {'execution': execution})
        self.assertTrue(found['ok'], found)
        with open(root / found['path'], encoding='utf-8', newline='') as file:
            rows = list(csv.DictReader(file))
        self.assertEqual([(r['point'], r['run'], r['model.markup']) for r in rows], [
            ('1', '0', '0.2'), ('1', '1', '0.2'), ('2', '0', '0.25'), ('2', '1', '0.25'),
            ('3', '0', '0.3'), ('3', '1', '0.3')])
        self.assertEqual(len(list((root / 'runs/executions' / execution / 'results/sfc').glob('*/run_*'))), 6)
        prices = [s for s in found['summary'] if s['outcome'] == 'firm.price']
        self.assertEqual([(s['value'], s['runs']) for s in prices], [(0.2, 2), (0.25, 2), (0.3, 2)])
        self.assertLess(prices[0]['mean'], prices[1]['mean'])
        self.assertLess(prices[1]['mean'], prices[2]['mean'])
        report = read_json(root / found['report'])
        self.assertEqual(schema_findings('calibration', report), [])
        # the table agrees with the files of the run, and the present value with the baseline
        frame = runs.frames(root / 'runs/executions' / execution)['agent', 'Firm']
        frame = frame[(frame['scenario'] == 'point_3') & (frame['run'] == 1) & (frame['step'] >= 4)]
        self.assertAlmostEqual(float(rows[5]['firm.price']), frame['price'].mean(), 12)
        base = self.box.start_run('baseline', runs=2, periods=12)['execution']
        self.assertEqual(self.box.wait(base), 'done')
        frame = runs.frames(root / 'runs/executions' / base)['agent', 'Firm']
        frame = frame[(frame['run'] == 1) & (frame['step'] >= 4)]
        self.assertAlmostEqual(float(rows[3]['firm.price']), frame['price'].mean(), 12)
        # nothing else has changed
        self.assertEqual(read_json(root / 'scenarios/scenarios.json'), before)
        self.assertFalse([p for p in projects.scan_definitions(root)['scenarios'] if 'sweeps' in p])
        self.assertEqual(calibration.solved_reports(root), [])

    def test_errors(self):
        self.assertIn('no variable', self.wrong(parameters=[{'variable': 'model.nothing', 'values': [1]}]))
        self.assertIn('calculated', self.wrong(parameters=[{'variable': 'firm.price', 'values': [1]}]))
        self.assertIn('economic agents', self.wrong(parameters=[{'variable': 'model.households', 'values': [5]}]))
        self.assertIn('step', self.wrong(parameters=[{'variable': 'model.markup', 'from': 0, 'to': 1}]))
        self.assertIn('not recorded', self.wrong(outcomes=['firm.unit_cost']))
        self.assertIn('outside its limits', self.wrong(parameters=[
            {'variable': 'model.propensity_income', 'values': [0.8, 1.2]}]))
        self.assertIn('is missing', self.wrong(parameters=[{'variable': 'firm.money', 'values': [9, 10]}]))
        self.assertIn('more than 10000', self.wrong(runs_per_point=5000))
        self.assertIn('12 periods', self.wrong(first_period=12))
        self.assertIn('number of points', self.wrong(design='latin_hypercube'))
        path = request(self.root, 'wrong')
        data = read_json(self.root / path)
        data['scenario'] = 'higher_markup'
        self.assertIn('during the run', self.box.sweep_plan(data)['findings'][0]['message'])
        data['routines'].append(data['routines'][0])
        self.assertIn('request of its own', calibration.check_request(self.root, data)[0]['message'])
        with self.assertRaises(ProjectError):
            calibration.run(self.root, path)
        self.assertEqual(call(self.root, 'sweep_results', {'execution': '20260101_000000_000000'})['error'],
                         'UNKNOWN_EXECUTION')

    def test_command(self):
        path = request(self.root, 'command', periods=5, first_period=0)
        calibration.approve(self.root, path, 'Test')
        done = subprocess.run([sys.executable, '-m', 'ecosim_studio', 'calibrate', str(self.root), path],
                              cwd=HOME, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('6 runs', done.stdout)
        self.assertIn('model.markup', done.stdout)


class SteadyStates(unittest.TestCase):
    def test_solved_again_for_each_point(self):
        """A parameter that the steady state depends on: each point starts in its own steady state."""
        from test_steady_state import SmallModel, calibrated
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = small.with_code(Path(folder.name) / 'model', calibrated)
        path = SmallModel.request(self, root, SmallModel.STEADY)
        calibration.approve(root, path, 'Test')
        report = calibration.run(root, path)
        box = Toolbox(root)
        data = read_json(root / request(root, parameters=[
            {'variable': 'model.propensity_income', 'values': [0.8, 0.85]}]))
        self.assertIn('CA-11', [f['code'] for f in box.sweep_plan(data)['findings']])  # not accepted yet
        for need in workflow.approvals_needed(root):
            if need['action'] == 'calibration_result':
                workflow.allow(root, need['action'], need['content'], 'Test')
        plan = box.sweep_plan(data)
        self.assertNotIn('CA-11', [f['code'] for f in plan['findings']])
        starts = [s['scenario_variables']['Scenario']['propensity_money']['var_value']
                  for s in plan['scenarios']['scenarios'].values()]
        solved = next(v['value']['value'] for v in report[1]['values'] if v['variable'] == 'model.propensity_money')
        self.assertAlmostEqual(starts[0], solved, 9)
        self.assertLess(starts[1], starts[0] - 0.01)



class Routes(test_routes.Case):
    def raw(self, path):
        with urllib.request.urlopen(f'{self.url}{path}', timeout=30) as answer:
            return answer.read().decode()

    def wait(self, base, execution):
        for _ in range(300):
            state = self.call('GET', f'{base}/executions/{execution}')['state']
            if state not in ('starting', 'running'):
                return state
            time.sleep(0.1)

    def test_sweep_from_the_form(self):
        root, base = small.with_code(self.projects / 'model'), '/api/projects/model'
        self.call('GET', f'{base}/sweeps', status=403, token=False)
        found = self.call('GET', f'{base}/sweeps')
        self.assertEqual((found['sweeps'], found['requests']), ([], []))
        self.assertNotIn('model.households', [p['id'] for p in found['choices']['parameters']])
        self.assertIn('firm.price', [o['id'] for o in found['choices']['outcomes']])
        part = {k: v for k, v in PART.items() if k != 'routine'}
        body = {'scenario': 'baseline', 'label': 'mark up!', 'name': 'Test', 'sweep': part}
        plan = self.call('POST', f'{base}/sweeps/plan', body)
        self.assertEqual((plan['ok'], plan['runs']), (True, 6))
        self.call('POST', f'{base}/sweeps/plan', {**body, 'sweep': {**part, 'outcomes': ['firm.nothing']}}, 422)
        self.call('POST', f'{base}/sweeps', {**body, 'name': ''}, 422)
        self.assertEqual(list((root / 'calibration/requests').glob('*.json')), [])
        started = self.call('POST', f'{base}/sweeps', body)
        self.assertEqual(self.wait(base, started['execution']), 'done')
        found = self.call('GET', f'{base}/sweeps')
        self.assertEqual([(s['name'], s['runs'], s['state']) for s in found['sweeps']], [('mark_up_1', 6, 'done')])
        result = self.call('GET', f'{base}/sweeps/{started["execution"]}')
        self.assertEqual(len(result['rows']), 6)
        text = self.raw(f'{base}/sweeps/{started["execution"]}/csv?token={self.studio.token}')
        self.assertEqual(len(text.splitlines()), 7)
        # a request that a Claude agent has written waits for the user
        path = request(root, 'claude', periods=5, first_period=0)
        self.assertEqual(self.call('GET', f'{base}/sweeps')['requests'],
                         [{'request': path, 'name': 'claude', 'approved': False}])
        started = self.call('POST', f'{base}/sweeps', {'request': path, 'name': 'Test'})
        self.assertEqual(self.wait(base, started['execution']), 'done')

    def test_comparison_of_scenarios(self):
        root, base = small.with_code(self.projects / 'model'), '/api/projects/model'
        execution = Toolbox(root).start_run(None, runs=4, periods=30, purpose='analyse')['execution']
        self.assertEqual(self.wait(base, execution), 'done')
        firm = next(o['name'] for o in self.call('GET', f'{base}/executions/{execution}/summary')['observers']
                    if o['entity'] == 'Firm')
        url = f'{base}/executions/{execution}/comparison?observer={firm}&vars=price&from=20&to=29'
        found = self.call('GET', url)
        self.assertEqual((found['base'], found['scenarios']), ('baseline', ['baseline', 'higher_markup']))
        frame = runs.frames(root / 'runs/executions' / execution)['agent', 'Firm']
        table = frame[frame['step'] >= 20].groupby(['scenario', 'run', 'step'])['price'].mean().groupby(
            ['scenario', 'run']).mean().unstack('scenario')
        gaps = table['higher_markup'] - table['baseline']
        first, second = found['rows']
        self.assertAlmostEqual(first['mean'], table['baseline'].mean(), 9)
        self.assertNotIn('difference', first)
        self.assertAlmostEqual(second['difference'], gaps.mean(), 9)
        self.assertAlmostEqual(second['high'] - second['difference'], 3.182 * gaps.std() / math.sqrt(4), 6)
        self.assertAlmostEqual(second['percent'], 100 * gaps.mean() / table['baseline'].mean(), 6)
        self.assertTrue(second['clear'])
        # before the change of the markup the scenarios are the same, run by run
        same = self.call('GET', url.replace('from=20&to=29', 'from=0&to=19'))['rows'][1]
        self.assertEqual((same['difference'], same['clear']), (0, False))
        # the total is added up in another order, which changes only its last digits
        places = url.replace(f'observer={firm}&vars=price', 'observer=__spaces__&vars=National_Accounts.gross_assets')
        total = self.call('GET', places)['rows'][1]
        self.assertEqual((total['difference'], total['clear']), (0, False))
        turned = self.call('GET', url + '&base=higher_markup')['rows'][0]
        self.assertAlmostEqual(turned['difference'], -gaps.mean(), 9)
        self.call('GET', url + '&base=nothing', status=400)
        self.call('GET', url.replace('from=20', 'from=x'), status=400)
        lines = self.raw(url + '&csv=1').splitlines()
        self.assertEqual((len(lines), lines[0].split(',')[:3]), (3, ['variable', 'scenario', 'runs']))


if __name__ == '__main__':
    unittest.main()
