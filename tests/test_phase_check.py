"""The check of the phases of a PhaseSchedule against the model and the code of a project."""
import copy
import unittest

import small
from ecosim_studio import phases
from ecosim_studio.project import read_json
from ecosim_studio import generate
from test_routes import Case as Server

AGENTS = '''
from functools import cached_property
from ABMEcoSim import PhasedAgent
from outside import Strange


class Base(PhasedAgent):
    def plan(self):
        pass


class Firm(Base):
    def produce(self):
        pass

    def hire(self, workers):
        pass

    def pay(self, rate=1, *, late=False):
        pass

    def decide(self):
        pass

    def commit_decide(self):
        pass

    @property
    def size(self):
        return 1


class Bank(Strange):
    def lend(self):
        pass
'''
SPACES = '''
import ABMEcoSim
from ABMEcoSim import PhasedSpace, Space


class Labor(ABMEcoSim.PhasedSpace):
    def clear(self):
        pass


class Plain(Space):
    def clear(self):
        pass


class Own(PhasedSpace):
    def run_phase(self, phase):
        pass
'''
MODEL = {'agents': {'F': {'agent_type': 'Firm'}, 'B': {'agent_type': 'Bank'}, 'G': {'agent_type': 'Ghost'}},
         'spaces': {'Labor_Market': {'space_type': 'Labor'}, 'Plain': {}, 'Own': {}, 'Lost': {}}}


class Rules(Server):
    def setUp(self):
        super().setUp()
        self.root = self.projects / 'x'
        for package, source in (('agents', AGENTS), ('spaces', SPACES)):
            (self.root / package).mkdir(parents=True)
            (self.root / package / 'code.py').write_text(source)

    def check(self, *listed):
        model = {**MODEL, 'schedule': {'S': {'schedule_type': 'PhaseSchedule', 'phases': list(listed)}}}
        return phases.check(self.root, model)

    def one(self, phase):
        return [(f['level'], f['message']) for f in self.check(phase)['findings']]

    def test_right(self):
        for phase in ({'id': 'produce', 'agents': ['Firm']}, {'id': 'plan', 'agents': 'Firm', 'order': 'listed'},
                      {'id': 'pay', 'agents': ['Firm']}, {'id': 'decide', 'agents': ['Firm'], 'parallel': True},
                      {'id': 'clear', 'space': 'Labor_Market'}, {'id': 'anything', 'space': 'Own'},
                      {'id': 'lend', 'agents': ['Bank']}):
            self.assertEqual(self.one(phase), [], phase)

    def test_wrong(self):
        for phase, text in (
                ({'id': 'sell', 'agents': ['Firm']}, 'class Firm has no function sell'),
                ({'id': 'hire', 'agents': ['Firm']}, 'needs arguments'),
                ({'id': 'size', 'agents': ['Firm']}, 'is a value'),
                ({'id': 'decide', 'agents': ['Firm']}, 'only called in a parallel phase'),
                ({'id': 'plan', 'agents': ['Nobody']}, 'no agent type Nobody'),
                ({'id': 'plan', 'agents': ['Ghost']}, 'class Ghost is not in the code'),
                ({'id': 'plan', 'agents': []}, 'Choose the agents'),
                ({'id': '', 'agents': ['Firm']}, 'Choose the function'),
                ({'id': 'a b', 'agents': ['Firm']}, 'cannot be the name'),
                ({'id': 'plan', 'agents': ['Firm'], 'order': 'x'}, 'random or listed'),
                ({'id': 'open', 'space': 'Labor_Market'}, 'class Labor has no function open'),
                ({'id': 'clear', 'space': 'Nowhere'}, 'no space Nowhere'),
                ({'id': 'clear', 'space': 'Lost'}, 'class Lost is not in the code'),
                ({'id': 'clear', 'space': 'Plain'}, 'must be a PhasedSpace'),
                ({'id': 'clear'}, 'either agents or a space'), ('clear', 'must be an object'),
                ({'id': 'clear', 'space': 'Labor_Market', 'when': 1}, 'Unknown keys')):
            with self.subTest(phase):
                found = self.one(phase)
                self.assertEqual([level for level, _ in found], ['error'], found)
                self.assertIn(text, found[0][1])

    def test_not_certain(self):
        """A base class from outside the project may have the function."""
        self.assertEqual([level for level, _ in self.one({'id': 'save', 'agents': ['Bank']})], ['warning'])
        (self.root / 'agents/broken.py').write_text('def (')
        self.assertEqual(self.check({'id': 'plan', 'agents': ['Firm']})['findings'][0]['phase'], None)

    def test_choices_and_numbers(self):
        answer = self.check({'id': 'plan', 'agents': ['Firm']}, {'id': 'x', 'agents': ['Firm']})
        self.assertEqual([f['phase'] for f in answer['findings']], [1])
        self.assertEqual(answer['functions']['agents']['Firm'], ['decide', 'pay', 'plan', 'produce'])
        self.assertEqual(answer['functions']['spaces']['Labor_Market'], ['clear'])

    def test_no_phases_and_other_schedules(self):
        self.assertIn('at least one phase', self.check()['findings'][0]['message'])
        for model in (None, {}, {'schedule': {'S': {'schedule_type': 'MixedSchedule'}}}, {'agents': [], 'schedule': []}):
            self.assertEqual(phases.check(self.root, model)['findings'], [])

    def test_route_and_generated_model(self):
        root = small.with_code(self.projects / 'model')
        model = read_json(root / generate.CONFIG_FILES[0])
        url = '/api/projects/model/phases/check'
        self.assertEqual(self.call('POST', url, {'model': model})['findings'], [])
        wrong = copy.deepcopy(model)
        wrong['schedule']['Period']['phases'][0]['id'] = 'nothing_like_it'
        self.assertEqual(self.call('POST', url, {'model': wrong})['findings'][0]['phase'], 0)


if __name__ == '__main__':
    unittest.main()
