"""Timed changes and past values of the scenarios: the same answers as ABMEcoSim."""
import copy
import unittest
from types import SimpleNamespace

from ABMEcoSim.scenario import Scenario

import small
from ecosim_studio import generate, scenario_check
from ecosim_studio.project import read_json
from ecosim_studio.projects import StudioError, clean_scenarios
from test_routes import Case as Server

MODEL = {'agents': {'F': {'agent_type': 'Firm'}}, 'spaces': {'Market': {'space_type': 'Exchange'}, 'Bank': {}}}
SCENARIO = {
    'scenario_parameters': {'no_of_runs': 3, 'no_of_steps': 50, 'step_unit': 'step', 'step_interval': 1, 'tax': 0.1,
                            'reset_each_run': True, 'reset_spaces_each_run': True, 'reset_scenario_each_run': True},
    'scenario_variables': {'Scenario': {'omega': {'var_value': 0.2}}},
    'spaces_init': {'Exchange': {'avg_price': {'var_value': 2.0}}, 'Bank': {'rate': {'var_value': 0.1}}},
    'agents_init': {'Firm': {'cash': {'var_value': 1.0}, 'sales': {'var_value': 0.0, 'history': 1},
                             'price': {'var_value': 1.0, 'history': 20}}}}
DOCUMENTED = [{'step': 20, 'variable': 'omega', 'value': 0.3},
              {'step': 20, 'space': 'Market', 'variable': 'avg_price', 'value': 1.0},
              {'step': 30, 'agents': 'Firm', 'variable': 'cash', 'value': 0.0}]


def framework_accepts(scenario):
    spaces = {n: SimpleNamespace(name=n, type=d.get('space_type', n)) for n, d in MODEL['spaces'].items()}
    simulation = SimpleNamespace(spaces=spaces, check_agent_type=lambda t: t == 'Firm')
    try:
        made = Scenario(simulation, 'S', scenario['scenario_parameters'], scenario['scenario_variables'],
                        scenario['agents_init'], scenario['spaces_init'], scenario.get('changes'))
        made.check_changes()
        made.history_lengths()
    except ValueError:
        return False
    return True


def check(**scenarios):
    return scenario_check.check({'scenarios': scenarios}, MODEL)['findings']


class Changes(unittest.TestCase):
    def one(self, change, **parameters):
        scenario = copy.deepcopy(SCENARIO)
        scenario['scenario_parameters'].update(parameters)
        scenario['changes'] = [change]
        found = check(S=scenario)
        self.assertEqual(framework_accepts(scenario), not found, (change, parameters, found))
        return found

    def test_documented_example(self):
        self.assertEqual(check(S={**SCENARIO, 'changes': DOCUMENTED}), [])
        for change in [*DOCUMENTED, {'step': 0, 'variable': 'tax', 'value': 0},
                       {'step': 49, 'space': 'Bank', 'variable': 'rate', 'value': 1}]:
            self.assertEqual(self.one(change), [])

    def test_wrong(self):
        omega, price, cash = DOCUMENTED
        for change, parameters, text in (
                ({**omega, 'variable': 'nothing'}, {}, 'not a parameter or a variable'),
                ({**omega, 'variable': 'no_of_steps'}, {}, 'cannot change during it'),
                ({**omega, 'step': 50}, {}, 'ends before period 50'), ({**omega, 'step': -1}, {}, 'whole number'),
                ({**omega, 'step': 1.5}, {}, 'whole number'), ({**omega, 'step': True}, {}, 'whole number'),
                ({**omega, 'when': 1}, {}, 'Unknown keys'), ({**price, 'agents': 'Firm'}, {}, 'not of both'),
                ({**price, 'space': 'Exchange'}, {}, 'no space Exchange'), ({**price, 'variable': 'x'}, {}, 'not a variable of Market'),
                ({**cash, 'agents': 'F'}, {}, 'no agent type F'), ({**cash, 'variable': 'x'}, {}, 'not a variable of Firm'),
                ({**omega, 'step': 21}, {'step_interval': 2}, 'is not executed'),
                ({**omega, 'step': 30}, {'step_interval': 2, 'step_unit': 'time'}, 'ends before'),
                (omega, {'reset_scenario_each_run': False}, 'reset_scenario_each_run'),
                (price, {'reset_spaces_each_run': False}, 'reset_spaces_each_run')):
            with self.subTest(change, **parameters):
                found = self.one(change, **parameters)
                self.assertEqual([f['change'] for f in found], [0])
                self.assertIn(text, found[0]['message'])

    def test_resets_that_are_not_needed(self):
        omega, _, cash = DOCUMENTED
        self.assertEqual(self.one(omega, reset_scenario_each_run=False, no_of_runs=1), [])
        self.assertEqual(self.one(omega, reset_scenario_each_run=False, reset_each_run=False), [])
        self.assertEqual(self.one(cash, reset_scenario_each_run=False, reset_spaces_each_run=False), [])

    def test_unfinished(self):
        for change in ('x', {}, {'step': 1}, {'step': 1, 'variable': 'omega', 'value': ''}):
            self.assertEqual(len(check(S={**SCENARIO, 'changes': [change]})), 1, change)
        for data in (None, {}, {'scenarios': []}, {'scenarios': {'S': {'changes': 3}}}):
            scenario_check.check(data)


class Histories(unittest.TestCase):
    def test_lengths(self):
        for value in (0, -1, 1.5, '2', True, None):
            scenario = copy.deepcopy(SCENARIO)
            scenario['agents_init']['Firm']['cash']['history'] = value
            self.assertEqual([f['variable'] for f in check(S=scenario)], ['cash'], value)
            self.assertFalse(framework_accepts(scenario))
        scenario = copy.deepcopy(SCENARIO)
        scenario['scenario_variables']['Scenario']['omega']['history'] = 1
        self.assertEqual(check(S=scenario)[0]['section'], 'scenario_variables')
        self.assertFalse(framework_accepts(scenario))

    def test_same_in_every_scenario(self):
        other = copy.deepcopy(SCENARIO)
        self.assertEqual(check(A=SCENARIO, B=other), [])
        other['agents_init']['Firm']['price']['history'] = 5
        del other['agents_init']['Firm']['sales']
        other['spaces_init']['Exchange']['avg_price']['history'] = 2
        self.assertEqual([(f['scenario'], f['entity'], f['variable']) for f in check(A=SCENARIO, B=other)],
                         [('B', 'Firm', 'sales'), ('B', 'Firm', 'price'), ('B', 'Exchange', 'avg_price')])


class Files(Server):
    def test_route_and_generated_scenarios(self):
        root = small.with_code(self.projects / 'model')
        model, data = (read_json(root / f) for f in generate.CONFIG_FILES)
        url = '/api/projects/model/scenarios/check'
        self.assertEqual(self.call('POST', url, {'model': model, 'data': data})['findings'], [])
        next(s for s in data['scenarios'].values() if s.get('changes'))['changes'][0]['step'] = 10 ** 6
        self.assertEqual(len(self.call('POST', url, {'model': model, 'data': data})['findings']), 1)

    def test_saved_as_written(self):
        data = {'scenarios': {'S': {**SCENARIO, 'scenario_type': 'Scenario', 'changes': DOCUMENTED}}}
        self.assertEqual(clean_scenarios(data), data)
        with self.assertRaisesRegex(StudioError, 'step must be a whole number'):
            clean_scenarios({'scenarios': {'S': {**SCENARIO, 'changes': [{**DOCUMENTED[0], 'step': ''}]}}})


if __name__ == '__main__':
    unittest.main()
