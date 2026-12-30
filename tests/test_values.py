"""Values changed in the forms or in the files (SPEC-05)."""
import copy
import unittest

import small
from ecosim_studio import calibration, generate, spec, values, workflow
from ecosim_studio.project import (SPEC, ProjectError, record_approval, read_json, schema_findings,
                                   write_json)
from test_revision import Case, fingerprints

MODEL, SCENARIOS = generate.CONFIG_FILES


class FormCase(Case):
    def form(self, root, file, *changes):
        data = read_json(root / file)
        for path, value in changes:
            values._put(data, path, value)
        return values.save(root, file, data, 'Test')

    def entry(self, root, scenario, path):
        return values._get(read_json(root / SCENARIOS), ('scenarios', scenario, *path))


class Forms(FormCase):
    def test_population(self):
        """The form changes model.json and the specification; no code; calibration is repeated."""
        root = self.model()
        before = fingerprints(root)
        changed = self.form(root, MODEL, (('agents', 'HH', 'no_of_agents'), 80))
        self.assertEqual([(c['old'], c['new']) for c in changed], [(100, 80)])
        data = spec.load(root)
        self.assertEqual(next(a for a in data['agents'] if a['id'] == 'household')['population']['value'],
                         80)
        self.assertEqual(read_json(root / MODEL)['agents']['HH']['no_of_agents'], 80)
        self.assertEqual(self.entry(root, 'baseline', ('scenario_variables', 'Scenario', 'households'))
                         ['var_value'], 80)      # the same number as a parameter of equations
        self.assertEqual(spec.effective_state(data), 'approved')
        self.assertEqual(fingerprints(root), before)
        self.assertEqual({s: v for s, v in self.states(root).items() if v != 'done'},
                         {'calibrate': 'stale', 'verify': 'stale', 'run_analyse': 'stale'})
        self.assertIn('| Household | 80 |', (root / 'README.md').read_text())
        self.assertIn('"by": "Test"', (root / values.LOG).read_text())

    def test_values_of_scenarios(self):
        root = self.model()
        markup = ('scenario_variables', 'Scenario', 'markup')
        sales = ('agents_init', 'Firm', 'sales')
        data = read_json(root / SCENARIOS)['scenarios']
        self.form(root, SCENARIOS,
                  (('scenarios', 'baseline', *markup, 'var_value'), 0.2),
                  (('scenarios', 'higher_markup', *sales, 'var_value'), 17.0),
                  (('scenarios', 'higher_markup', 'scenario_parameters', 'no_of_runs'), 4),
                  (('scenarios', 'higher_markup', 'scenario_parameters', 'change__model__markup__20'), 0.4))
        saved = spec.load(root)
        self.assertEqual(spec.Spec(saved).variables['model.markup']['initial']['value'], 0.2)
        self.assertEqual(spec.Spec(saved).variables['firm.sales']['initial']['value'], 18.0)
        other = saved['scenarios'][1]
        self.assertEqual(other['runs'], 4)
        self.assertEqual([(c['variable'], c['value']['value']) for c in other['changes']],
                         [('model.markup', 0.4), ('firm.sales', 17.0)])
        self.assertEqual(self.entry(root, 'higher_markup', markup)['var_value'], 0.2)  # follows
        self.assertEqual(schema_findings('model-spec', saved), [])
        self.form(root, SCENARIOS, (('scenarios', 'higher_markup', *sales, 'var_value'), 18.0))
        self.assertEqual(len(spec.load(root)['scenarios'][1]['changes']), 1)
        dist = {'distribution': 'uniform', 'parameters': {'low': 0.1, 'high': 0.3}}
        entry = {**data['baseline']['scenario_variables']['Scenario']['markup'],
                 'var_type': 'stochastic', 'var_dist': dist}
        self.form(root, SCENARIOS, (('scenarios', 'baseline', *markup), entry))
        self.assertEqual(self.entry(root, 'baseline', markup)['var_dist'], dist)

    def test_refused(self):
        """Structure, impossible values and drafts: nothing is written."""
        root = self.model()
        files = {p: (root / p).read_bytes() for p in (MODEL, SCENARIOS, SPEC)}
        wage = ('scenarios', 'baseline', 'scenario_variables', 'Scenario', 'wage')
        for file, change in ((MODEL, (('agents', 'HH', 'agent_type'), 'Person')),
                             (MODEL, (('agents', 'XX'), {'no_of_agents': 3})),
                             (MODEL, (('agents', 'HH', 'no_of_agents'), 0)),
                             (SCENARIOS, (('scenarios', 'other'), {})),
                             (SCENARIOS, ((*wage, 'observed'), not self.entry(root, 'baseline', wage[2:]).get(
                                 'observed'))),
                             (SCENARIOS, ((*wage, 'var_value'), 'much')),
                             (SCENARIOS, ((*wage, 'var_value'), -1)),
                             (SCENARIOS, (('scenarios', 'baseline', 'scenario_parameters', 'no_of_runs'), 0))):
            with self.subTest(change), self.assertRaises(ProjectError):
                self.form(root, file, change)
        data = spec.load(root)
        data['equations'][0]['latex'] = 'x'
        write_json(root / SPEC, data)
        with self.assertRaisesRegex(ProjectError, 'not approved'):
            self.form(root, MODEL, (('agents', 'HH', 'no_of_agents'), 80))
        self.assertEqual({p: (root / p).read_bytes() for p in (MODEL, SCENARIOS)},
                         {p: files[p] for p in (MODEL, SCENARIOS)})

    def test_technical_option(self):
        root = self.model()
        self.form(root, MODEL, (('simulation_parameters', 'parallel_runs'), 2))
        self.assertEqual(read_json(root / MODEL)['simulation_parameters'], {'parallel_runs': 2})
        self.assertEqual(set(self.states(root).values()) - {'done'}, {'stale'})  # the runs, not the code
        self.assertEqual(self.states(root)['calibrate'], 'done')

    def test_calibrated_value(self):
        """The user's own value is remembered, and the next calibration says that it replaces it."""
        root = small.with_spec(self.folder / 'model', lambda d: next(
            v for v in d['variables'] if v['id'] == 'model.markup').update(initial={'type': 'calibrated'}))
        generate.write_configuration(root)

        def request(value):
            data = {'schema_version': '1.0', 'document': 'request', 'scenario': 'baseline',
                    'spec_hash': spec.content_hash(spec.load(root)), 'output': SCENARIOS,
                    'routines': [{'routine': 'direct_assignment', 'assignments': [{
                        'variable': 'model.markup', 'source': 'Test',
                        'value': {'type': 'constant', 'value': value}}]}]}
            path = f'{calibration.REQUESTS}/r{int(value * 100)}.json'
            write_json(root / path, data)
            record_approval(root, 'calibration', data, 'Test')
            return path, data
        calibration.run(root, request(0.25)[0])
        self.assertEqual(values.drift(root), [])
        place = ('scenario_variables', 'Scenario', 'markup')
        self.form(root, SCENARIOS, (('scenarios', 'baseline', *place, 'var_value'), 0.22))
        initial = spec.Spec(spec.load(root)).variables['model.markup']['initial']
        self.assertEqual((initial['override']['value']['value'], initial['override']['previous']['value']),
                         (0.22, 0.25))
        self.assertEqual(self.entry(root, 'baseline', place)['var_value'], 0.22)
        self.assertEqual(schema_findings('model-spec', spec.load(root)), [])
        path, data = request(0.3)
        self.assertEqual([f['code'] for f in calibration.check_request(root, data)], ['CA-10'])
        calibration.run(root, path)
        self.assertEqual(self.entry(root, 'baseline', place)['var_value'], 0.3)
        data = spec.load(root)
        self.assertEqual(spec.Spec(data).variables['model.markup']['initial'], {'type': 'calibrated'})
        self.assertEqual(spec.effective_state(data), 'approved')


class Drift(FormCase):
    def test_choose_for_each_entry(self):
        root = self.model()
        self.assertEqual(values.drift(root), [])
        data = read_json(root / MODEL)
        data['agents']['HH']['no_of_agents'] = 90
        data['agents']['F']['no_of_agents'] = 7
        write_json(root / MODEL, data)
        found = values.drift(root)
        self.assertEqual([d['found'] for d in found], [90, 7], data['agents'])
        self.done(root, 'generate_config')
        self.assertEqual(self.stage(root, 'generate_config'), 'needs_user')
        self.assertEqual(read_json(root / MODEL), data)          # nothing is chosen silently
        values.resolve_drift(root, ['file', 'specification'], 'Test')
        self.assertEqual(values.drift(root), [])
        saved = {a['prefix']: a['population']['value'] for a in spec.load(root)['agents']}
        self.assertEqual((saved['HH'], saved['F']),
                         (90, read_json(root / MODEL)['agents']['F']['no_of_agents']))
        self.assertNotEqual(saved['F'], 7)

    def test_structure_and_broken_files(self):
        root = self.model()
        good = (root / MODEL).read_text()
        data = copy.deepcopy(read_json(root / MODEL))
        data['agents']['NEW'] = data['agents'].pop('HH')
        write_json(root / MODEL, data)
        with self.assertRaisesRegex(ProjectError, 'structure'):
            values.resolve_drift(root, ['file'] * len(values.drift(root)), 'Test')
        self.assertEqual(read_json(root / MODEL), data)
        (root / MODEL).write_text('{')
        self.assertIn('not valid', values.drift(root)[0]['text'])
        values.resolve_drift(root, ['specification'], 'Test')
        self.assertEqual((root / MODEL).read_text(), good)


if __name__ == '__main__':
    unittest.main()
