"""Tests of the change to ABMEcoSim: conversion of projects, seed, names.

    python -m unittest discover -s tests -v
"""
import contextlib
import io
import json
import re
import sys
import tempfile
import threading
import tomllib
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / 'tests'))

import pandas as pd  # noqa: E402
from ecosim_studio import cli, codegen, migrate, results  # noqa: E402
from ecosim_studio.projects import Workspace  # noqa: E402
from ecosim_studio.results import Executions  # noqa: E402
from ecosim_studio.server import Studio, make_handler  # noqa: E402
from test_studio import wait  # noqa: E402


def make_old(root):
    """Turn a new project into one written by version 0.0.5 for EcoSimpy."""
    for path in [*root.glob('agents/*.py'), *root.glob('spaces/*.py')]:
        path.write_text(path.read_text(encoding='utf-8').replace('ABMEcoSim', 'EcoSimpy')
                        .replace('EcoSimStudio', 'EcoSim Studio'), encoding='utf-8')
    manifest = {}
    for path in [*root.glob('agents/*.py'), *root.glob('spaces/*.py')]:
        text = re.sub(r'(EcoSim Studio on )[-\d]+ [\d:]+', r'\1<date>',
                      path.read_text(encoding='utf-8'))
        digest = codegen.hashlib.sha256(text.encode('utf-8')).hexdigest()
        manifest[path.relative_to(root).as_posix()] = {'generated': digest, 'written': digest}
    (root / codegen.MANIFEST).write_text(json.dumps(manifest), encoding='utf-8')


def files_of(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob('*')
            if p.is_file() and not {migrate.BACKUPS, '__pycache__'} & set(p.relative_to(root).parts)}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.workspace = Workspace(self.tmp / 'ws')


class SourceTests(Case):
    """Conversion of single Python files."""

    def convert(self, source, mentions=(), name='agents/a.py'):
        root = self.tmp / 'p'
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = source if isinstance(source, bytes) else source.encode('utf-8')
        path.write_bytes(data)
        plan = migrate.plan(root)
        if not plan['code']:
            return plan, data
        result = migrate.apply(root, plan['token'], mentions)
        copy = root / migrate.BACKUPS / result['backup'] / 'files' / name
        self.assertEqual(copy.read_bytes(), data)
        return plan, path.read_bytes()

    def check(self, before, after):
        self.assertEqual(self.convert(before)[1].decode('utf-8'), after)

    def test_forms_of_import(self):
        self.check('import EcoSimpy\nx = EcoSimpy.Space\n', 'import ABMEcoSim\nx = ABMEcoSim.Space\n')
        self.check('import EcoSimpy as es, os\nes.Space\n', 'import ABMEcoSim as es, os\nes.Space\n')
        self.check('import os, EcoSimpy.agent\nEcoSimpy.agent.Agent()\n',
                   'import os, ABMEcoSim.agent\nABMEcoSim.agent.Agent()\n')
        self.check('from EcoSimpy import (Space,\n    Agent)\n', 'from ABMEcoSim import (Space,\n    Agent)\n')
        self.check('from EcoSimpy.space import Space\n', 'from ABMEcoSim.space import Space\n')
        self.check('from \\\n  EcoSimpy import Space\n', 'from \\\n  ABMEcoSim import Space\n')
        self.check('def f():\n    import EcoSimpy; return EcoSimpy.Space, f"{EcoSimpy.x}"\n',
                   'def f():\n    import ABMEcoSim; return ABMEcoSim.Space, f"{ABMEcoSim.x}"\n')

    def test_accents_line_ends_and_encoding_are_kept(self):
        self.check('import EcoSimpy\r\nx = "ação"; y = EcoSimpy.Space\r\n',
                   'import ABMEcoSim\r\nx = "ação"; y = ABMEcoSim.Space\r\n')
        for source in (b'\xef\xbb\xbfimport EcoSimpy\n',
                       '# -*- coding: latin-1 -*-\nx = "ação"; import EcoSimpy\n'.encode('latin-1')):
            self.assertEqual(self.convert(source)[1], source.replace(b'EcoSimpy', b'ABMEcoSim'))

    def test_other_uses_of_the_word_are_not_code(self):
        source = ('"""Model for EcoSimpy."""\nfrom EcoSimpy import Space\n'
                  'import EcoSimpy_tools\n# see EcoSimpy, /home/x/EcoSimpy/src\ns = "EcoSimpy"\n')
        plan, after = self.convert(source)
        self.assertEqual(after.decode(), source.replace('from EcoSimpy', 'from ABMEcoSim'))
        self.assertEqual([x['line'] for x in plan['mentions'][0]['lines']], [1, 4, 5])
        _, after = self.convert(source, ['agents/a.py'])
        self.assertEqual(after.decode(), '"""Model for ABMEcoSim."""\nfrom ABMEcoSim import Space\n'
                         'import EcoSimpy_tools\n# see ABMEcoSim, /home/x/EcoSimpy/src\ns = "ABMEcoSim"\n')

    def test_imports_from_a_text_are_reported_not_converted(self):
        for call in ('importlib.import_module("EcoSimpy")', '__import__("EcoSimpy.agent")',
                     'exec("from EcoSimpy import Space")'):
            source = f'import importlib\nm = {call}\n'
            plan, after = self.convert(source)
            self.assertEqual(after.decode(), source)
            self.assertEqual([(b['path'], b['line']) for b in plan['blockers']], [('agents/a.py', 2)])
            self.assertFalse(plan['mentions'])
            self.assertIn('agents/a.py, line 2', migrate.run_problem(self.tmp / 'p'))

    def test_package_that_needs_the_old_framework_is_reported(self):
        with mock.patch.object(migrate, '_dependent_packages', return_value={'oldlib': 'old-lib'}):
            plan, _ = self.convert('from oldlib.tools import x\n')
        self.assertEqual(plan['blockers'][0]['line'], 1)
        self.assertIn('old-lib', plan['blockers'][0]['reason'])

    def test_file_that_python_cannot_read_is_reported(self):
        plan, _ = self.convert('from EcoSimpy import Space\ndef f(:\n')
        self.assertEqual((plan['blockers'][0]['line'], plan['code']), (2, []))

    def test_notebooks_and_texts_are_mentions(self):
        root = self.tmp / 'p'
        (root / 'agents').mkdir(parents=True)
        (root / 'agents/a.py').write_text('import EcoSimpy\n')
        notebook = json.dumps({'cells': [{'source': ['import EcoSimpy\n', 'EcoSimpy.Space\n']}]})
        (root / 'n.ipynb').write_text(notebook)
        (root / 'config.json').write_text('{"app": "/x/EcoSimpy/y/", "d": "for EcoSimpy"}')
        plan = migrate.plan(root)
        self.assertEqual([m['path'] for m in plan['mentions']], ['config.json', 'n.ipynb'])
        migrate.apply(root, plan['token'], ['n.ipynb', 'config.json'])
        self.assertEqual((root / 'n.ipynb').read_text(), notebook.replace('EcoSimpy', 'ABMEcoSim'))
        self.assertEqual((root / 'config.json').read_text(),
                         '{"app": "/x/EcoSimpy/y/", "d": "for ABMEcoSim"}')

    def test_a_link_to_a_file_outside_the_project_is_not_written(self):
        root = self.tmp / 'p'
        (root / 'agents').mkdir(parents=True)
        outside = self.tmp / 'shared.py'
        outside.write_text('import EcoSimpy\n')
        try:
            (root / 'agents/a.py').symlink_to(outside)
        except OSError:
            self.skipTest('symbolic links are not available')
        plan = migrate.plan(root)
        self.assertEqual((plan['code'], len(plan['blockers'])), ([], 1))


class ProjectTests(Case):
    def setUp(self):
        super().setUp()
        self.project = self.workspace.create_project('Old', 'Firm', 'Market')
        self.root = self.project.path
        make_old(self.root)
        self.executions = Executions(self.workspace)

    def convert(self, mentions=()):
        return migrate.apply(self.root, migrate.plan(self.root)['token'], mentions)

    def test_new_project_needs_no_conversion(self):
        new = self.workspace.create_project('New', 'Firm', 'Market')
        plan = migrate.plan(new.path)
        self.assertEqual((plan['needed'], plan['mentions']), (False, []))
        self.assertIsNone(migrate.run_problem(new.path))

    def test_showing_the_plan_changes_nothing(self):
        before = files_of(self.root)
        self.assertTrue(migrate.plan(self.root)['needed'])
        self.assertEqual(files_of(self.root), before)
        self.assertFalse((self.root / migrate.BACKUPS).exists())

    def test_convert_run_and_restore(self):
        before = files_of(self.root)
        self.assertIn('Convert it first', migrate.run_problem(self.root))
        result = self.convert()
        folder = self.root / migrate.BACKUPS / result['backup'] / 'files'
        self.assertEqual(files_of(folder), {p: before[p] for p in result['converted']})
        self.assertIsNone(migrate.run_problem(self.root))
        self.assertIsNone(migrate.check_imports(self.root))
        exec_id = self.executions.start(self.project, 'model.json', 'scenarios.json', 1)
        status = wait(self.executions, 'Old', exec_id)
        self.assertEqual(status['state'], 'done', status)
        migrate.restore(self.root, result['backup'])
        self.assertEqual(files_of(self.root), before)

    def test_results_are_found_after_the_workspace_is_moved(self):
        self.convert()
        exec_id = self.executions.start(self.project, 'model.json', 'scenarios.json', 1)
        self.assertEqual(wait(self.executions, 'Old', exec_id)['state'], 'done')
        before = self.executions.summary('Old', exec_id)['observers']
        self.workspace.root.rename(self.tmp / 'moved')
        moved = Executions(Workspace(self.tmp / 'moved'))
        self.assertEqual(moved.summary('Old', exec_id)['observers'], before)

    def test_restore_keeps_later_edits_and_rejects_other_folders(self):
        result = self.convert()
        path = self.root / 'agents/firm.py'
        path.write_text(path.read_text() + '# mine\n')
        with self.assertRaisesRegex(migrate.MigrationError, 'changed after'):
            migrate.restore(self.root, result['backup'])
        self.assertTrue(path.read_text().endswith('# mine\n'))
        for name in ('../x', '', '20260101_000000_000000_migration'):
            with self.assertRaisesRegex(migrate.MigrationError, 'not found'):
                migrate.restore(self.root, name)

    def test_files_changed_after_the_plan_are_not_overwritten(self):
        token = migrate.plan(self.root)['token']
        path = self.root / 'agents/firm.py'
        path.write_text(path.read_text() + '# mine\n')
        before = files_of(self.root)
        with self.assertRaisesRegex(migrate.MigrationError, 'changed since'):
            migrate.apply(self.root, token)
        self.assertEqual(files_of(self.root), before)

    def test_failure_while_writing_leaves_the_originals(self):
        before = files_of(self.root)
        real, calls = migrate._write, []

        def failing(path, data):
            calls.append(path)
            if len(calls) == 2:
                raise OSError('disk full')
            real(path, data)
        with mock.patch.object(migrate, '_write', failing), \
                self.assertRaisesRegex(migrate.MigrationError, 'nothing was changed'):
            self.convert()
        self.assertEqual(files_of(self.root), before)

    def test_import_error_is_found_even_with_the_old_framework_installed(self):
        (self.root / 'agents/hidden.py').write_text('m = __import__("Eco" + "Simpy")\n')
        self.convert()
        self.assertIn('hidden.py', migrate.check_imports(self.root))

    def test_converted_files_are_not_taken_for_hand_edits(self):
        model = self.project.read_model('model.json')['data']
        scenarios = self.project.read_scenarios('scenarios.json')['data']
        self.convert()
        self.assertEqual(codegen.pending_changes(self.root, codegen.generate(model, scenarios)), [])
        path = self.root / 'agents/firm.py'
        clean = path.read_text(encoding='utf-8')
        scenarios['scenarios'][next(iter(scenarios['scenarios']))]['agents_init']['Firm']['extra'] = {
            'var_type': 'deterministic', 'var_value': 1}
        files = codegen.generate(model, scenarios)

        def edited():
            return {c['path']: c['edited'] for c in codegen.pending_changes(self.root, files)}
        self.assertEqual(edited(), {'agents/firm.py': False})
        path.write_text(clean + '# mine\n', encoding='utf-8')
        self.assertEqual(edited(), {'agents/firm.py': True})

    def test_command(self):
        before = files_of(self.root)
        args = ['migrate', 'Old', '--workspace', str(self.workspace.root)]

        def run(extra, answer=''):
            out = io.StringIO()
            with mock.patch('builtins.input', return_value=answer), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                return cli.main(args + extra), out.getvalue()
        code, out = run([], 'n')
        self.assertEqual((code, files_of(self.root)), (1, before))
        self.assertIn('+from ABMEcoSim import', out)
        code, out = run(['--texts'], 'y')
        self.assertEqual(code, 0, out)
        self.assertNotIn(b'EcoSimpy', b''.join(
            data for name, data in files_of(self.root).items() if name.endswith('.py')))
        self.assertEqual(run([])[0], 0)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(['migrate', 'Missing', '--workspace', str(self.tmp / 'no')]), 1)
        self.assertFalse((self.tmp / 'no').exists())


class ServerTests(Case):
    def setUp(self):
        super().setUp()
        make_old(self.workspace.create_project('Old', 'Firm', 'Market').path)
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(Studio(self.tmp / 'ws')))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def request(self, method, path, body=None):
        request = urllib.request.Request(
            f'http://127.0.0.1:{self.httpd.server_port}{path}', method=method,
            data=None if body is None else json.dumps(body).encode())
        try:
            with mock.patch.object(sys, 'stderr', io.StringIO()), \
                    urllib.request.urlopen(request, timeout=60) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read().decode()

    def test_run_is_blocked_until_the_conversion(self):
        run = {'model_file': 'model.json', 'scenarios_file': 'scenarios.json', 'seed': 1}
        status, text = self.request('POST', '/api/projects/Old/executions', run)
        self.assertEqual(status, 400)
        self.assertIn('Convert it first', text)
        plan = json.loads(self.request('GET', '/api/projects/Old/migration')[1])
        self.assertEqual(self.request('POST', '/api/projects/Old/migration', {'token': 'x'})[0], 400)
        status, text = self.request('POST', '/api/projects/Old/migration', {'token': plan['token']})
        self.assertEqual((status, json.loads(text)['import_error']), (200, None))
        status, text = self.request('POST', '/api/projects/Old/executions', run)
        self.assertEqual(status, 200)
        exec_id, url = json.loads(text)['id'], '/api/projects/Old/executions/'
        for _ in range(300):
            state = json.loads(self.request('GET', url + exec_id)[1])['state']
            if state not in ('starting', 'running'):
                break
            threading.Event().wait(0.1)
        self.assertEqual(state, 'done')

    def test_page_shows_the_product_name(self):
        status, text = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn('<title>EcoSimStudio</title>', text)


class SeedTests(Case):
    def test_chosen_seed_is_used_when_the_model_has_one(self):
        project = self.workspace.create_project('Seeded', 'Firm', 'Market')
        model = project.read_model('model.json')['data']
        model['simulation_parameters'] = {'seed': 42}
        project.save_model('model.json', model)
        scenarios = project.read_scenarios('scenarios.json')['data']
        for scenario in scenarios['scenarios'].values():
            scenario['agents_init'] = {'Firm': {'x': {
                'var_type': 'stochastic', 'observed': True, 'var_value': 0.0,
                'var_dist': {'distribution': 'uniform', 'parameters': {'low': 0.0, 'high': 1.0}}}}}
        project.save_scenarios('scenarios.json', scenarios)
        executions = Executions(self.workspace)

        def draws(seed):
            exec_id = executions.start(project, 'model.json', 'scenarios.json', seed)
            status = wait(executions, 'Seeded', exec_id)
            self.assertEqual(status['state'], 'done', status)
            meta = executions.metadata('Seeded', exec_id)
            self.assertIn('ABMEcoSim', meta)
            observer = next(o for o in meta['observers'] if 'x' in o['vars'])
            return pd.read_parquet(observer['file'])['x'].tolist()
        first, second, again = draws(1), draws(2), draws(1)
        self.assertNotEqual(first, second)
        self.assertEqual(first, again)


class NameTests(unittest.TestCase):
    def test_old_name_only_in_the_conversion_and_the_metadata_reader(self):
        found = sorted(p.relative_to(HERE / 'ecosim_studio').as_posix()
                       for p in (HERE / 'ecosim_studio').rglob('*')
                       if p.is_file() and p.suffix != '.pyc' and b'EcoSimpy' in p.read_bytes())
        self.assertEqual(found, ['migrate.py', 'results.py'])

    def test_both_commands_and_the_dependency(self):
        project = tomllib.loads((HERE / 'pyproject.toml').read_text(encoding='utf-8'))['project']
        self.assertEqual(project['name'], 'ecosim-studio')
        self.assertEqual(project['scripts'], dict.fromkeys(
            ('ecosim-studio', 'ecosimstudio'), 'ecosim_studio.cli:main'))
        names = {re.match(r'[\w-]+', d).group() for d in project['dependencies']}
        self.assertEqual(names, {'ABMEcoSim', 'jsonschema', 'numpy', 'pandas', 'pyarrow'})

    def test_framework_of_old_and_new_executions(self):
        self.assertEqual(results.framework({'EcoSimpy': '/x'}), 'EcoSimpy')
        self.assertEqual(results.framework({'ABMEcoSim': '/x'}), 'ABMEcoSim')


if __name__ == '__main__':
    unittest.main()
