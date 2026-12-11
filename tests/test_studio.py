"""Tests of EcoSim Studio (standard library unittest; no pytest needed).

    cd apps/ecosim_studio
    python -m unittest discover -s tests -v
"""
import json
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from ecosim_studio import codegen  # noqa: E402
from ecosim_studio.projects import (DISTRIBUTIONS, StudioError, Workspace, clean_model,  # noqa: E402
                                    clean_scenarios, convert_var_dists, test_distribution)
from ecosim_studio.results import Executions  # noqa: E402

OLD_MODEL = {
    'simulation_name': 'T', 'simulation_parameters': [], 'model_name': 'T',
    'schedule': [{'schedule_type': 'MixedSchedule', 'schedule_name': 'S'}],
    'spaces': [{'space_type': 'Market', 'space_name': 'Market', 'has_observer': True}],
    'agents_classes': ['Firm'],
    'agents': [{'agent_type': 'Firm', 'agent_prefix': 'Firm', 'agent_spaces': ['Market'],
                'no_of_agents': 5, 'has_observer': True}],
}
OLD_SCENARIOS = {'scenarios': [{
    'scenario_type': 'Scenario', 'scenario_name': 'S1',
    'scenario_parameters': [{'parameter_name': 'no_of_runs', 'parameter_value': 2}],
    'scenario_variables': {'Scenario': [{'var_name': 'g', 'var_type': 'deterministic', 'var_value': 0.1}]},
    'spaces_init': {'Market': [{'var_name': 'Y_t', 'var_type': 'deterministic', 'var_value': 0, 'observed': True}]},
    'agents_init': {'Firm': [{'var_name': 'Y_it', 'var_type': 'stochastic',
                              'var_dist': 'np.random.uniform(1, 2)', 'var_value': 1, 'observed': True}]},
}]}


def wait(executions, project, exec_id, timeout=120):
    start = time.time()
    while time.time() - start < timeout:
        status = executions.status(project, exec_id)
        if status['state'] not in ('starting', 'running'):
            return status
        time.sleep(0.2)
    raise TimeoutError(exec_id)


class FormatTests(unittest.TestCase):
    def test_old_model_becomes_dict_format_without_repeated_names(self):
        model = clean_model(OLD_MODEL)
        self.assertNotIn('agents_classes', model)
        self.assertEqual(model['schedule'], {'S': {'schedule_type': 'MixedSchedule'}})
        self.assertEqual(model['agents']['Firm']['agent_spaces'], {'Market': True})
        self.assertNotIn('agent_prefix', model['agents']['Firm'])
        self.assertEqual(clean_model(model), model)  # idempotent

    def test_old_scenarios_become_dict_format(self):
        scenarios = clean_scenarios(OLD_SCENARIOS)
        s1 = scenarios['scenarios']['S1']
        self.assertEqual(s1['scenario_parameters'], {'no_of_runs': 2})
        self.assertEqual(s1['agents_init']['Firm']['Y_it']['var_dist'], 'np.random.uniform(1, 2)')
        self.assertNotIn('var_name', s1['agents_init']['Firm']['Y_it'])
        self.assertEqual(clean_scenarios(scenarios), scenarios)

    def test_distribution_test_and_rejections(self):
        r = test_distribution('np.random.normal(0, 1)', n=500)
        self.assertEqual(r['n'], 500)
        self.assertGreater(r['negative_share'], 0.2)
        for bad in ('__import__("os")', '', 'open("x")'):
            with self.assertRaises(StudioError):
                test_distribution(bad)


    def test_listed_distributions_evaluate(self):
        keys = [d['key'] for d in DISTRIBUTIONS]
        self.assertEqual(len(keys), len(set(keys)))
        for d in DISTRIBUTIONS:
            self.assertIn(d['group'], ('Continuous', 'Discrete'))
            self.assertTrue(set(d['parameters']) <= set(d['names']), d)
            r = test_distribution({'distribution': d['key'], 'parameters': d['parameters']}, n=200)
            if d['key'] == 'multinomial':
                self.assertEqual(r['vector_length'], 3)
            else:
                self.assertIsNone(r['vector_length'], d['key'])
        dice = {'distribution': 'randint', 'parameters': {'low': 1, 'high': 7}}
        self.assertGreaterEqual(test_distribution(dice, n=500)['min'], 1)
        self.assertLessEqual(test_distribution(dice, n=500)['max'], 6)
        r = test_distribution({'distribution': 'lognormal', 'parameters': [0.0, 0.1]}, n=200)
        self.assertGreater(r['min'], 0)
        for bad in ({'distribution': 'nope'}, {'parameters': {}},
                    {'distribution': 'normal', 'parameters': 3},
                    {'distribution': 'normal', 'parameters': {'bogus': 1}}):
            with self.assertRaises(StudioError):
                test_distribution(bad, n=10)

    def test_convert_var_dists(self):
        data = clean_scenarios(OLD_SCENARIOS)
        firm = data['scenarios']['S1']['agents_init']['Firm']
        firm['B'] = {'var_type': 'stochastic', 'var_dist': 'bool(np.random.random() < 0.08)'}
        firm['C'] = {'var_type': 'stochastic', 'var_dist': '5 * np.random.uniform(0, 1)'}
        r = convert_var_dists(data)
        self.assertEqual(r['converted'], 2)
        out = r['data']['scenarios']['S1']['agents_init']['Firm']
        self.assertEqual(out['Y_it']['var_dist'],
                         {'distribution': 'uniform', 'parameters': {'low': 1, 'high': 2}})
        self.assertEqual(out['B']['var_dist'], {'distribution': 'bernoulli', 'parameters': {'p': 0.08}})
        self.assertEqual(out['C']['var_dist'], '5 * np.random.uniform(0, 1)')
        self.assertEqual([k['where'] for k in r['kept']], ['S1/agents_init/Firm/C'])
        # the input is not changed
        self.assertEqual(firm['Y_it']['var_dist'], 'np.random.uniform(1, 2)')


class CodegenTests(unittest.TestCase):
    def test_skeleton_compiles_and_lists_variables(self):
        files = codegen.generate(clean_model(OLD_MODEL), clean_scenarios(OLD_SCENARIOS))
        self.assertEqual(set(files), {'agents/firm.py', 'spaces/market.py',
                                      'agents/__init__.py', 'spaces/__init__.py'})
        for path, source in files.items():
            compile(source, path, 'exec')
        self.assertIn('class Firm(DiscreteEventAgent)', files['agents/firm.py'])
        self.assertIn("self.Y_t = self.total(firms, 'Y_it')", files['spaces/market.py'])
        self.assertIn('scenario.g', files['agents/firm.py'])

    def test_write_project_keeps_existing_files_unless_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = codegen.generate(clean_model(OLD_MODEL), clean_scenarios(OLD_SCENARIOS))
            first = codegen.write_files(tmp, files, 'project')
            self.assertEqual(len(first['written']), 4)
            second = codegen.write_files(tmp, files, 'project')
            self.assertEqual(len(second['skipped']), 4)
            third = codegen.write_files(tmp, files, 'project', overwrite=True)
            self.assertEqual(len(third['backups']), 4)
            with self.assertRaises(ValueError):
                codegen.write_files(tmp, {'../evil.py': ''}, 'project')


class CodegenTemplateTests(unittest.TestCase):
    """The text of the skeletons comes from codegen_templates.json."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / 'codegen_templates.json'
        self.templates = json.loads(codegen.TEMPLATES_FILE.read_text(encoding='utf-8'))
        self.original = codegen.TEMPLATES_FILE

    def tearDown(self):
        codegen.TEMPLATES_FILE = self.original
        self.tmp.cleanup()

    def use(self, templates):
        self.file.write_text(json.dumps(templates), encoding='utf-8')
        codegen.TEMPLATES_FILE = self.file

    def generate(self):
        return codegen.generate(clean_model(OLD_MODEL), clean_scenarios(OLD_SCENARIOS))

    def test_messages_change_without_code_change(self):
        t = self.templates
        t['variable']['observed_mark'] = ' [observed]'
        t['files']['agent']['blocks']['observed']['lines'] = ['', '        # TODO: update ${items}']
        t['files']['agent']['blocks']['observed']['item'] = ['self.${name}']
        t['files']['space']['lines'].insert(1, '# Model ${model_name}, space ${space_type}')
        self.use(t)
        files = self.generate()
        firm = files['agents/firm.py']
        self.assertIn('Y_it: stochastic, np.random.uniform(1, 2) [observed]', firm)
        self.assertIn('        # TODO: update self.Y_it\n', firm)
        self.assertIn('# Model T, space Market\n', files['spaces/market.py'])
        for path, source in files.items():
            compile(source, path, 'exec')

    def test_optional_line_and_variants(self):
        files = self.generate()
        market = files['spaces/market.py']
        self.assertIn('# observed variables from Firm: Y_it', market)       # optional line kept
        self.assertIn("# self.Y_t = self.total(firms, 'Y_it')", market)   # 'aggregated' variant
        t = self.templates
        t['files']['space']['blocks']['observed']['item']['aggregated'] = ['        # sum of ${source_repr}']
        self.use(t)
        self.assertIn("        # sum of 'Y_it'\n", self.generate()['spaces/market.py'])

    def test_stamp_and_date_format_are_ignored_by_the_hash(self):
        t = self.templates
        t['stamp'] = 'Made by the Studio [${date}] for review'
        t['date_format'] = '%d/%m/%Y %H:%M:%S'
        self.use(t)
        source = self.generate()['agents/firm.py']
        self.assertRegex(source, r'Made by the Studio \[\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2}\] for review')
        other = re.sub(r'\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2}', '01/01/2000 00:00:00', source)
        self.assertNotEqual(source, other)
        self.assertEqual(codegen._hash(source), codegen._hash(other))

    def test_errors_name_the_entry(self):
        t = self.templates
        t['files']['agent']['blocks']['parameters']['item'] = ['self.${nome}']
        self.use(t)
        with self.assertRaisesRegex(codegen.TemplateError, r'files\.agent\.blocks\.parameters.*\$\{nome\}'):
            codegen.generate(clean_model(OLD_MODEL), clean_scenarios({'scenarios': {'S1': {
                'agents_init': {'Firm': {'k': {'var_type': 'deterministic', 'var_value': 1}}}}}}))
        del t['stamp']
        self.use(t)
        with self.assertRaisesRegex(codegen.TemplateError, 'stamp'):
            self.generate()

    def test_templates_that_break_python_are_refused(self):
        t = self.templates
        t['files']['agent']['blocks']['observed']['lines'][2] = 'self.${items}'
        self.use(t)
        with self.assertRaisesRegex(codegen.TemplateError, r'invalid Python in agents/firm\.py, line \d+'):
            self.generate()


class EndToEndTests(unittest.TestCase):
    def test_new_project_runs_and_produces_dashboard_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            project = ws.create_project('Demo', 'Household', 'Economy')
            scenarios = project.read_scenarios('scenarios.json')['data']
            scenarios['scenarios']['Scenario1']['scenario_parameters'].update(no_of_runs=2, no_of_steps=5)
            project.save_scenarios('scenarios.json', scenarios)
            self.assertTrue((project.path / '.studio_backups').is_dir())

            executions = Executions(ws)
            exec_id = executions.start(project, 'model.json', 'scenarios.json', seed=3)
            status = wait(executions, 'Demo', exec_id)
            self.assertEqual(status['state'], 'done', status.get('traceback'))
            self.assertEqual(status['progress'], 1.0)

            summary = executions.summary('Demo', exec_id)
            kinds = {o['kind']: o for o in summary['observers']}
            self.assertEqual(kinds['agent']['entities'], 50)
            self.assertEqual(kinds['agent']['runs'], [0, 1])
            series = executions.series('Demo', exec_id, kinds['agent']['name'], 'sum')
            data = series['scenarios']['Scenario1']
            self.assertEqual(len(data['steps']), 5)
            self.assertEqual(set(data['runs']), {'0', '1'})
            dist = executions.distribution('Demo', exec_id, kinds['agent']['name'], 'Y_it', run=0)
            self.assertEqual(dist['n'], 50)
            self.assertEqual(sum(dist['counts']), 50)
            csv = executions.csv('Demo', exec_id, kinds['space']['name'])
            self.assertTrue(csv.startswith('scenario,run,step'))
            json.dumps(series, allow_nan=False)  # what the server sends

            listed = executions.list('Demo')
            self.assertEqual([e['id'] for e in listed], [exec_id])
            executions.delete('Demo', exec_id)
            self.assertEqual(executions.list('Demo'), [])

    def test_import_copy_and_bad_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(Path(tmp) / 'ws')
            src = ws.create_project('Src')
            copy = ws.import_project(src.path, 'Copia', 'copy')
            self.assertTrue((copy.path / 'models' / 'model.json').is_file())
            with self.assertRaises(StudioError):
                ws.import_project(src.path, 'Copia', 'copy')
            with self.assertRaises(StudioError):
                ws.project('../etc')
            with self.assertRaises(StudioError):
                copy.save_model('../x.json', {})


class OtherFoldersTests(unittest.TestCase):
    """Model and scenario files outside models/ and scenarios/."""

    def _layout(self, root):
        """A project without models/ and scenarios/: files in experiments/ and setup/."""
        ws = Workspace(Path(root) / 'ws')
        src = ws.create_project('Base', 'Household', 'Economy')
        other = Path(root) / 'other_model'
        for sub in ('agents', 'spaces'):
            shutil.copytree(src.path / sub, other / sub)
        model = json.loads((src.path / 'models' / 'model.json').read_text())
        scenarios = json.loads((src.path / 'scenarios' / 'scenarios.json').read_text())
        scenarios['scenarios']['Scenario1']['scenario_parameters'].update(no_of_runs=1, no_of_steps=3)
        (other / 'experiments' / 'v2').mkdir(parents=True)
        (other / 'setup').mkdir()
        (other / 'experiments' / 'v2' / 'model.json').write_text(json.dumps(model))
        (other / 'setup' / 'short.json').write_text(json.dumps(scenarios))
        (other / 'setup' / 'notes.json').write_text(json.dumps({'not': 'a model'}))
        (other / 'runs').mkdir()
        (other / 'runs' / 'ignored.json').write_text(json.dumps(model))
        return ws, other

    def test_files_found_in_any_folder_and_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, other = self._layout(tmp)
            project = ws.import_project(other, 'Other', 'link')
            info = project.info()
            self.assertEqual(info['models'], ['experiments/v2/model.json'])
            self.assertEqual(info['scenarios'], ['setup/short.json'])
            self.assertEqual(project.read_model('experiments/v2/model.json')['file'],
                             'experiments/v2/model.json')

            executions = Executions(ws)
            exec_id = executions.start(project, 'experiments/v2/model.json', 'setup/short.json', seed=1)
            status = wait(executions, 'Other', exec_id)
            self.assertEqual(status['state'], 'done', status.get('traceback'))
            self.assertEqual(status['model_file'], 'experiments/v2/model.json')
            config = json.loads((ws.executions_of('Other') / exec_id / 'config_resolved.json').read_text())
            self.assertEqual(Path(config['paths']['models']), (other / 'experiments' / 'v2').resolve())
            self.assertEqual(Path(config['paths']['scenarios']), (other / 'setup').resolve())

    def test_save_in_new_folder_and_bad_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, other = self._layout(tmp)
            project = ws.import_project(other, 'Other', 'link')
            data = project.read_model('experiments/v2/model.json')['data']
            project.save_model('experiments/v3/model.json', data)
            self.assertIn('experiments/v3/model.json', project.list_json('models'))
            project.save_model('experiments/v3/model.json', data)  # backup of the old one
            self.assertTrue(any('experiments__v3__model.json' in p.name
                                for p in (other / '.studio_backups').iterdir()))
            project.save_model('bare.json', data)  # a bare name goes to models/
            self.assertTrue((other / 'models' / 'bare.json').is_file())
            for bad in ('../x.json', 'a/../../x.json', '/etc/x.json', 'runs/x.json',
                        '.hidden/x.json', 'experiments/x.txt'):
                with self.assertRaises(StudioError, msg=bad):
                    project.save_model(bad, data)
            with self.assertRaises(StudioError):
                Executions(ws).start(project, 'experiments/nope.json', 'setup/short.json')

    def test_default_folders_are_classified_by_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(Path(tmp) / 'ws')
            project = ws.create_project('Demo')
            models, scen = project.path / 'models', project.path / 'scenarios'
            shutil.copy(scen / 'scenarios.json', models / 'misplaced_scenarios.json')
            shutil.copy(models / 'model.json', scen / 'misplaced_model.json')
            (models / 'parameters.json').write_text('{"alpha": 0.3}')
            (models / 'broken.json').write_text('{"agents": ')
            info = project.info()
            self.assertEqual(info['models'], ['models/broken.json', 'models/model.json',
                                              'scenarios/misplaced_model.json'])
            # files of the kind's default folder come first
            self.assertEqual(info['scenarios'], ['scenarios/scenarios.json',
                                                 'models/misplaced_scenarios.json'])
            # a broken file is listed so it can be opened; reading says what is wrong
            with self.assertRaises(StudioError):
                project.read_model('models/broken.json')
            # files in the "other" default folder run like any other
            ex = Executions(ws)
            sc = project.read_scenarios('models/misplaced_scenarios.json')['data']
            sc['scenarios']['Scenario1']['scenario_parameters'].update(no_of_runs=1, no_of_steps=2)
            project.save_scenarios('models/misplaced_scenarios.json', sc)
            exec_id = ex.start(project, 'scenarios/misplaced_model.json', 'models/misplaced_scenarios.json', seed=1)
            status = wait(ex, 'Demo', exec_id)
            self.assertEqual(status['state'], 'done', status.get('traceback'))

    def test_folder_without_definitions_is_not_a_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(Path(tmp) / 'ws')
            empty = Path(tmp) / 'empty'
            (empty / 'data').mkdir(parents=True)
            (empty / 'data' / 'x.json').write_text('{"a": 1}')
            with self.assertRaises(StudioError):
                ws.import_project(empty, 'Empty', 'link')


class ExportDeleteTests(unittest.TestCase):
    """Export a project to another folder; delete it from the workspace."""

    def test_export_copies_model_and_retargets_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(Path(tmp) / 'ws')
            project = ws.create_project('Demo')
            (project.path / 'runs' / 'out.parquet').write_bytes(b'x')
            (project.path / 'data').mkdir()
            (project.path / 'data' / 'input.csv').write_text('a,b\n1,2\n')
            (project.path / '.studio_backups').mkdir(exist_ok=True)
            (project.path / 'agents' / '__pycache__').mkdir(exist_ok=True)
            dest = Path(tmp) / 'dest'
            dest.mkdir()

            path = Path(project.export(str(dest)))
            self.assertEqual(path, dest.resolve() / 'Demo')
            self.assertTrue((path / 'models' / 'model.json').is_file())
            self.assertTrue((path / 'data' / 'input.csv').is_file())  # model data is kept
            self.assertTrue((path / 'runs').is_dir())
            self.assertEqual(list((path / 'runs').iterdir()), [])     # outputs left out
            self.assertFalse((path / '.studio_backups').exists())
            self.assertFalse((path / 'agents' / '__pycache__').exists())
            paths = json.loads((path / 'config.json').read_text())['paths']
            self.assertTrue(all(v.startswith(str(path)) for v in paths.values()), paths)

            # the copy is a project: it can be imported back
            again = ws.import_project(path, 'Again', 'link')
            self.assertIn('models/model.json', again.info()['models'])

            full = Path(project.export(str(dest), 'WithRuns', include_outputs=True))
            self.assertTrue((full / 'runs' / 'out.parquet').is_file())

            for bad in (('',), ('relative/dir',), (str(dest / 'missing'),), (str(dest),),
                        (str(project.path),), (str(dest), '../x')):
                with self.assertRaises(StudioError, msg=bad):
                    project.export(*bad)

    def test_import_copy_keeps_data_files_and_retargets_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(Path(tmp) / 'ws')
            src = ws.create_project('Src')
            outside = Path(tmp) / 'outside'
            shutil.copytree(src.path, outside)
            from ecosim_studio.projects import write_config
            write_config(outside)
            (outside / 'data').mkdir()
            (outside / 'data' / 'input.csv').write_text('a,b\n1,2\n')
            (outside / 'data' / 'prices.parquet').write_bytes(b'x')
            (outside / 'results' / 'old.csv').write_text('x\n')
            (outside / 'agents' / '__pycache__').mkdir(exist_ok=True)

            copy = ws.import_project(outside, 'Copied', 'copy')
            self.assertTrue((copy.path / 'data' / 'input.csv').is_file())
            self.assertTrue((copy.path / 'data' / 'prices.parquet').is_file())
            self.assertEqual(list((copy.path / 'results').iterdir()), [])
            self.assertFalse((copy.path / 'agents' / '__pycache__').exists())
            paths = json.loads((copy.path / 'config.json').read_text())['paths']
            self.assertTrue(all(v.startswith(str(copy.path)) for v in paths.values()), paths)
            # the original is untouched
            paths = json.loads((outside / 'config.json').read_text())['paths']
            self.assertTrue(all(v.startswith(str(outside)) for v in paths.values()), paths)
            # a folder that holds the workspace cannot be copied into it
            (Path(tmp) / 'models').mkdir()
            shutil.copy(outside / 'models' / 'model.json', Path(tmp) / 'models')
            (Path(tmp) / 'scenarios').mkdir()
            shutil.copy(outside / 'scenarios' / 'scenarios.json', Path(tmp) / 'scenarios')
            with self.assertRaises(StudioError):
                ws.import_project(tmp, 'Whole', 'copy')

    def test_delete_workspace_project_and_executions(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(Path(tmp) / 'ws')
            project = ws.create_project('Demo')
            (ws.executions_of('Demo') / 'x').mkdir()
            result = ws.delete_project('Demo')
            self.assertTrue(result['deleted_folder'])
            self.assertFalse(project.path.exists())
            ws.delete_executions('Demo')
            self.assertFalse((ws.executions_dir / 'Demo').exists())
            self.assertEqual(ws.list_projects(), [])
            with self.assertRaises(StudioError):
                ws.delete_project('Demo')
            with self.assertRaises(StudioError):
                ws.delete_project('../etc')

    def test_delete_linked_project_keeps_its_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(Path(tmp) / 'ws')
            src = ws.create_project('Src')
            outside = Path(tmp) / 'outside'
            shutil.copytree(src.path, outside)
            ws.import_project(outside, 'Linked', 'link')
            result = ws.delete_project('Linked')
            self.assertFalse(result['deleted_folder'])
            self.assertTrue((outside / 'models' / 'model.json').is_file())
            self.assertEqual([p['name'] for p in ws.list_projects()], ['Src'])

    def test_running_execution_blocks_deletion(self):
        from ecosim_studio import server
        with tempfile.TemporaryDirectory() as tmp:
            studio = server.Studio(Path(tmp) / 'ws')
            studio.workspace.create_project('Demo')
            studio.executions.running = lambda name: ['20260101_000000_000000']
            with self.assertRaises(StudioError):
                server.delete_project(studio, {}, {}, 'Demo')
            self.assertTrue((studio.workspace.projects_dir / 'Demo').is_dir())
            del studio.executions.running
            result = server.delete_project(studio, {}, {'executions': False}, 'Demo')
            self.assertTrue(result['deleted_folder'])
            self.assertFalse(result['deleted_executions'])


if __name__ == '__main__':
    unittest.main()
