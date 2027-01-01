"""The schedule, past values and changes during a run that the framework carries out (PhaseSchedule)."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import credit
import small
from ecosim_studio import generate, spec, validation, values
from ecosim_studio.project import blocking, read_json, set_length, write_json
from ecosim_studio.tools import Toolbox

MODEL, SCENARIOS = generate.CONFIG_FILES
LATER = {'step': 20, 'variable': 'markup', 'value': 0.3}


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)


class Files(unittest.TestCase):
    def test_phases(self):
        for data in (small.read_spec(), credit.description()):
            s = spec.Spec(data)
            model = generate.model_json(s)
            schedule = model['schedule']['Period']
            self.assertEqual((schedule['schedule_type'], schedule['phase_log']), ('PhaseSchedule', True))
            self.assertEqual([p['id'] for p in schedule['phases']], [p['id'] for p in s.phases])
            for made, phase in zip(schedule['phases'], s.phases):
                if phase['kind'] == 'agents':
                    self.assertLessEqual(set(made['agents']), {a['agent_type'] for a in model['agents'].values()})
                else:
                    self.assertIn(made['space'], model['spaces'])
            self.assertEqual(len(model['agents']), len(data['agents']))  # no technical agent

    def test_history(self):
        """Every scenario has the same lengths, also for a calibrated value of the existing file."""
        data = small.read_spec()
        s = spec.Spec(data)
        name = next(n for n in s.history() if s.variables[n]['owner'] in s.agents)
        variable = s.variables[name]
        place = ('agents_init', s.agents[variable['owner']]['class_name'], variable['code_name'])
        old, _ = generate.scenarios_json(s)
        variable['initial'] = {'type': 'calibrated'}
        for scenario in old['scenarios']:  # a file of an earlier version
            entry = values._get(old, ('scenarios', scenario, *place))
            self.assertEqual(entry.pop('history'), s.history()[name])
        made, missing = generate.scenarios_json(s, old)
        self.assertEqual(missing, [])
        for scenario in made['scenarios']:
            self.assertEqual(values._get(made, ('scenarios', scenario, *place))['history'], s.history()[name])
            self.assertNotIn('history', str(made['scenarios'][scenario]['scenario_variables']))

    def test_changes(self):
        data = small.read_spec()
        made = generate.scenarios_json(spec.Spec(data))[0]['scenarios']
        self.assertNotIn('changes', made['baseline'])
        self.assertEqual(made['higher_markup']['changes'], [LATER])
        data['scenarios'][1]['changes'].append(
            {'variable': 'firm.sales', 'value': {'type': 'constant', 'value': 9.0}, 'from_period': 30})
        made = generate.scenarios_json(spec.Spec(data))[0]['scenarios']['higher_markup']
        self.assertEqual(made['changes'][1], {'step': 30, 'agents': 'Firm', 'variable': 'sales', 'value': 9.0})
        set_length(made, 1, 25)
        self.assertEqual((made['changes'], made['scenario_parameters']['no_of_runs']), ([LATER], 1))
        self.assertEqual(spec.check(data), [])
        data['scenarios'][1]['periods'] = 30
        self.assertIn('has no effect', blocking(spec.check(data))[0]['message'])


class Runs(Case):
    def test_change_and_shorter_runs(self):
        """The change acts from its period on; a run that ends before it is possible."""
        box = Toolbox(small.with_code(self.folder / 'model'))
        for periods in (5, 25):
            run = box.start_run('higher_markup', runs=1, periods=periods, purpose='analyse')['execution']
            self.assertEqual(box.wait(run), 'done', box.get_run_status(run))
        base = box.start_run('baseline', runs=1, periods=25, purpose='analyse')['execution']
        self.assertEqual(box.wait(base), 'done')
        before, after = ([r[-1] for r in box.query_results(x, 'firm', ['price'])['rows']] for x in (base, run))
        self.assertEqual(before[:20], after[:20])  # the same random numbers in both scenarios
        self.assertLess(before[20], after[20])

    def test_order_changed_by_hand(self):
        root = small.with_code(self.folder / 'model')
        data = read_json(root / MODEL)
        data['schedule']['Period']['phases'].reverse()
        write_json(root / MODEL, data)
        self.assertEqual([f['code'] for f in blocking(validation.check_configuration(root))], ['ST-10'])

    def test_project_of_an_earlier_version(self):
        """The old fixed part is taken away, with a copy; the behavior stays."""
        root = small.with_code(self.folder / 'model')
        old = root / 'agents/sequencer.py'
        old.write_text('from ABMEcoSim import EventAgent\n\n\nclass PeriodSequencer(EventAgent):\n    pass\n')
        firm = (root / 'agents/firm.py').read_bytes()
        self.assertIn('agents/sequencer.py', generate.write_skeleton(root)['written'])
        self.assertFalse(old.exists())
        self.assertEqual(len(list((root / '.studio_backups').glob('*agents__sequencer.py'))), 1)
        self.assertEqual((root / 'agents/firm.py').read_bytes(), firm)
        self.assertEqual(blocking(validation.check_code(root)), [])

    def test_framework_without_phases(self):
        import ABMEcoSim
        from ecosim_studio import runner
        root, folder = small.with_code(self.folder / 'model'), self.folder / 'run'
        folder.mkdir()
        with mock.patch.object(ABMEcoSim, 'PhaseSchedule', create=True):
            del ABMEcoSim.PhaseSchedule
            self.assertEqual(runner.main(['--project', str(root), '--exec-dir', str(folder)]), 1)
        self.assertIn('newer version of ABMEcoSim', read_json(folder / 'status.json')['error'])


if __name__ == '__main__':
    unittest.main()
