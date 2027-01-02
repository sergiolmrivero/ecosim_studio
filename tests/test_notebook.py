"""The Notebook tab: JupyterLab for a project, and the module that its notebooks use."""
import contextlib
import io
import json
import subprocess
import sys
import unittest
import urllib.error
import urllib.request
from unittest import mock

import small
from ecosim_studio import lab
from ecosim_studio.notebook import Model
from ecosim_studio.projects import StudioError
from test_routes import Case

HAS_LAB = lab.installed()


def short(project, runs=2, periods=6):
    data = project.read_scenarios('scenarios.json')['data']
    for scenario in data['scenarios'].values():
        scenario['scenario_parameters'].update(no_of_runs=runs, no_of_steps=periods)
    data['scenarios']['Second'] = json.loads(json.dumps(next(iter(data['scenarios'].values()))))
    project.save_scenarios('scenarios.json', data)


def quiet(call, *args, **options):
    with contextlib.redirect_stdout(io.StringIO()) as text:
        return call(*args, **options), text.getvalue()


class Notebook(Case):
    def setUp(self):
        super().setUp()
        self.addCleanup(self.studio.notebooks.stop_all)
        self.project = self.studio.workspace.create_project('Demo', 'Household', 'Economy')
        short(self.project)

    def model(self):
        return Model(self.project.path)


class Helper(Notebook):
    def test_all_scenarios_run_and_the_tabs_see_them(self):
        model = self.model()
        self.assertEqual(model.scenarios(), dict.fromkeys(('Scenario1', 'Second'), {'runs': 2, 'periods': 6}))
        execution, text = quiet(model.run, seed=3)
        self.assertIn('done', text)
        listed = self.call('GET', '/api/projects/Demo/executions')['executions']
        self.assertEqual([(e['id'], e['label'], e['seed'], e['state']) for e in listed],
                         [(execution.id, 'Notebook', 3, 'done')])
        name = next(iter(execution.observers()))
        variable = execution.observers()[name][0]
        table = execution.series(name, [variable], 'sum')
        self.assertEqual(len(table), 2 * 2 * 6)  # scenarios, runs, periods
        raw = execution.data(name, [variable])
        self.assertAlmostEqual(raw[variable].sum(), table[variable].sum(), places=6)
        self.assertEqual(model.open().id, execution.id)
        with self.assertRaisesRegex(ValueError, 'no results of Bank'):
            execution.series('Bank')

    def test_one_scenario_and_another_length(self):
        execution, _ = quiet(self.model().run, 'Second', runs=1, periods=3)
        table = execution.series(next(iter(execution.observers())))
        self.assertEqual((set(table['scenario']), set(table['run']), len(table)), ({'Second'}, {0}, 3))

    def test_wrong_arguments_start_nothing(self):
        model = self.model()
        for options in ({'scenario': 'None'}, {'runs': 0}, {'periods': 2.5}, {'runs': True}):
            with self.assertRaises(ValueError):
                model.run(**options)
        self.assertEqual(self.call('GET', '/api/projects/Demo/executions')['executions'], [])

    def test_interrupting_stops_the_run(self):
        short(self.project, 1, 200000)
        model = self.model()
        # only the time of this module: before Python 3.15, waiting for a process to end calls time.sleep too
        interrupted = mock.Mock(sleep=mock.Mock(side_effect=KeyboardInterrupt))
        with mock.patch('ecosim_studio.notebook.time', interrupted), self.assertRaises(KeyboardInterrupt):
            quiet(model.run)
        self.assertEqual([e['state'] for e in self.call('GET', '/api/projects/Demo/executions')['executions']],
                         ['cancelled'])

    def test_a_folder_outside_a_workspace(self):
        with self.assertRaisesRegex(StudioError, 'not in a project'):
            Model('/')

    def test_generated_code_needs_permission_here_too(self):
        root = self.projects / 'Small'
        small.with_code(root, allow=False)
        with self.assertRaisesRegex(RuntimeError, 'must allow the first run'):
            quiet(Model(root).run)
        small.allow_run(root)
        execution, _ = quiet(Model(root).run, runs=1, periods=3)
        self.assertTrue((root / 'runs/executions' / execution.id).is_dir())  # shared with Claude Code


class Tab(Notebook):
    def test_only_for_the_page_of_this_server(self):
        for method in ('POST', 'DELETE'):
            self.call(method, '/api/projects/Demo/notebook', {}, 403, token=False)

    def test_without_jupyter_the_tab_says_how_to_install_it(self):
        with mock.patch('ecosim_studio.lab.installed', return_value=False):
            answer = self.call('POST', '/api/projects/Demo/notebook', {})
        self.assertEqual(answer['state'], 'missing')
        self.assertIn('pip install "jupyterlab', answer['command'])
        self.assertFalse((self.project.path / 'notebooks').exists())

    def test_not_offered_to_other_computers(self):
        self.studio.notebooks.local = False
        self.assertEqual(self.call('POST', '/api/projects/Demo/notebook', {}), {'state': 'not_local'})

    def test_a_notebook_of_the_user_is_not_changed(self):
        path = lab.write_notebook(self.project.path, 'Demo')
        content = json.loads(path.read_text(encoding='utf-8'))
        self.assertIn('Demo: run all scenarios', ''.join(content['cells'][0]['source']))
        for cell in content['cells']:
            if cell['cell_type'] == 'code':
                compile(''.join(cell['source']), 'cell', 'exec')
        path.write_text('mine', encoding='utf-8')
        lab.write_notebook(self.project.path, 'Demo')
        self.assertEqual(path.read_text(encoding='utf-8'), 'mine')


@unittest.skipUnless(HAS_LAB, 'JupyterLab is not installed')
class Live(Notebook):
    def get(self, answer, path, token=True):
        request = urllib.request.Request(f'http://127.0.0.1:{answer["port"]}{path}', headers={
            'Authorization': f'token {answer["token"]}'} if token else {})
        return urllib.request.urlopen(request, timeout=20)

    def test_it_serves_the_notebook_to_the_studio_only(self):
        self.studio.notebooks.studio_port = 8765
        answer = self.call('POST', '/api/projects/Demo/notebook', {})
        self.assertEqual(answer['state'], 'running')
        self.assertEqual(self.call('POST', '/api/projects/Demo/notebook', {}), answer)  # the same one
        with self.get(answer, '/api/contents') as found:
            self.assertEqual([f['name'] for f in json.load(found)['content']], ['run_scenarios.ipynb'])
        with self.get(answer, '/lab') as page:
            self.assertIn('http://127.0.0.1:8765', page.headers['Content-Security-Policy'])
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.get(answer, '/api/contents', token=False)
        refused.exception.close()
        self.assertEqual(refused.exception.code, 403)
        with self.get(answer, '/api/kernelspecs') as found:
            kernel = json.load(found)['kernelspecs']['python3']['spec']
        self.assertEqual(kernel['argv'][0], sys.executable)
        process = self.studio.notebooks.servers['Demo'].process
        self.assertNotIn(answer['token'], ' '.join(process.args))
        self.call('DELETE', '/api/projects/Demo/notebook')
        self.assertIsNotNone(process.poll())

    def test_it_ends_with_the_studio(self):
        """Also if the Studio is killed: then the other end of its standard input closes."""
        self.call('POST', '/api/projects/Demo/notebook', {})
        process = self.studio.notebooks.servers['Demo'].process
        process.stdin.close()
        self.assertIsNotNone(process.wait(timeout=20))

    def test_the_notebook_runs_from_top_to_bottom(self):
        path = lab.write_notebook(self.project.path, 'Demo')
        done = subprocess.run(
            [sys.executable, '-m', 'nbconvert', '--to', 'notebook', '--execute', '--stdout', str(path)],
            env=lab.notebook_environment(self.studio.workspace, 'Demo'), capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        outputs = [o for c in json.loads(done.stdout)['cells'] for o in c.get('outputs', [])]
        self.assertTrue(any('image/png' in o.get('data', {}) for o in outputs))
        self.assertEqual(len(self.call('GET', '/api/projects/Demo/executions')['executions']), 1)


if __name__ == '__main__':
    unittest.main()
