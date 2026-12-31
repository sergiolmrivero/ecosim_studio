"""The routes of specification projects, with recorded agents."""
import importlib.util
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import small
from ecosim_studio import checks, documents, generate
from ecosim_studio.project import SPEC, write_json
from ecosim_studio.server import Studio, make_handler
from ecosim_studio.tools import Toolbox

SDK = str(Path(__file__).resolve().parent / 'recorded_sdk.py')


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.studio = Studio(folder.name)
        self.studio.jobs.options = ['--sdk', SDK]
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(self.studio))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.studio.jobs.stop_all)
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        self.projects = self.studio.workspace.projects_dir

    def call(self, method, path, body=None, status=200, token=True, raw=None):
        data = raw if raw is not None else None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data, method=method, headers={
            **({'X-Studio-Token': self.studio.token} if token else {})})
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:
                code, text = answer.status, answer.read()
        except urllib.error.HTTPError as error:
            with error:
                code, text = error.code, error.read()
        self.assertEqual(code, status, text[:500])
        return json.loads(text)

    def events(self, project, job, after=0):
        url = f'{self.url}/api/projects/{project}/jobs/{job}/events?token={self.studio.token}'
        request = urllib.request.Request(url, headers={'Last-Event-ID': str(after)})
        with urllib.request.urlopen(request, timeout=60) as answer:
            return [json.loads(line[6:]) for line in answer.read().decode().splitlines()
                    if line.startswith('data: ')]


class Folders(Case):
    """Choosing a folder for Import and Export."""

    def browse(self, path, status=200, **more):
        return self.call('GET', '/api/folders?' + urllib.parse.urlencode({'path': str(path)}),
                         status=status, **more)

    def test_names_of_folders_only(self):
        root = (self.projects / 'x').resolve()
        for name in ('Élan', 'b c', '.hidden', 'model/models'):
            (root / name).mkdir(parents=True)
        (root / 'secret.txt').write_text('x')
        found = self.browse(root)
        self.assertEqual(found['path'], str(root))
        self.assertEqual(found['parent'], str(root.parent))
        self.assertEqual([(f['name'], f['model']) for f in found['folders']],
                         [('b c', False), ('model', True), ('Élan', False)])
        self.assertEqual(self.browse(root / 'b c')['folders'], [])

    def test_other_paths(self):
        root = self.projects.resolve()
        self.assertEqual(self.browse(root / 'not' / 'there')['path'], str(root))
        for text in ('', 'relative/path'):
            self.assertEqual(self.browse(text)['path'], str(Path.home().resolve()))
        self.assertIsNone(self.browse(Path(root.anchor))['parent'])

    def test_only_for_the_page(self):
        self.browse(self.projects, status=403, token=False)


class Routes(Case):
    def test_the_file_window_offers_what_can_be_read(self):
        script = (Path(documents.__file__).parent / 'static/spec.js').read_text(encoding='utf-8')
        offered = script.split("const ACCEPT = '", 1)[1].split("'", 1)[0].split(',')
        self.assertEqual(set(offered), documents.TEXT | documents.IMAGES | documents.WORD | {'.zip'})

    def test_from_upload_to_specification(self):
        self.call('POST', '/api/projects/document', {'name': 'paper'})
        base = '/api/projects/paper'
        self.assertTrue(self.call('GET', base)['from_document'])
        self.call('POST', f'{base}/documents?name=a.doc', raw=b'x', status=415)
        self.call('POST', f'{base}/documents?name=model.tex', raw=b'x', status=403, token=False)
        self.call('POST', f'{base}/documents?name=model.tex', raw=(small.SMALL / small.TEX).read_bytes())
        self.call('POST', f'{base}/jobs', {'stage': 'intake'}, 403)
        self.call('POST', f'{base}/approvals', {'action': 'consent', 'name': ''}, 422)
        self.call('POST', f'{base}/approvals', {'action': 'consent', 'name': 'Test'})
        self.call('POST', f'{base}/jobs', {'stage': 'generate_code'}, 409)
        job = self.call('POST', f'{base}/jobs', {'stage': 'intake'})['id']
        events = self.events('paper', job)
        self.assertEqual((events[-1]['kind'], events[-1]['state']), ('end', 'done'))
        self.assertEqual([e['n'] for e in events], list(range(1, len(events) + 1)))
        self.assertEqual(self.events('paper', job, 2), events[2:])   # after a reload of the page
        self.assertEqual(self.call('GET', f'{base}/inventory')['findings'], [])
        job = self.call('POST', f'{base}/jobs', {'stage': 'formalize'})['id']
        self.assertEqual(self.events('paper', job)[-1]['state'], 'done')
        flow = self.call('GET', f'{base}/workflow')
        self.assertEqual(flow['next'], 'check')
        self.call('POST', f'{base}/workflow/options', {'budget': -1}, 422)

        spec = self.call('GET', f'{base}/spec')
        price = next(e for e in spec['spec']['equations'] if e['id'] == 'firm.price')
        path = f'{base}/spec/items/equations/firm.price'
        self.call('PUT', path, {'before': {**price, 'name': 'x'}, 'item': price}, 409)
        self.call('PUT', path, {'before': price, 'item': {**price, 'cases': []}}, 422)
        spec = self.call('PUT', path, {'before': price, 'item': {**price, 'name': 'Pricing'}})
        price = next(e for e in spec['spec']['equations'] if e['id'] == 'firm.price')
        self.assertEqual((price['name'], price['provenance']['status']), ('Pricing', 'confirmed'))
        self.call('POST', f'{base}/spec/approval', {'hash': spec['hash'], 'name': 'Test'}, 409)

    @unittest.skipUnless(importlib.util.find_spec('pypdfium2'), 'pypdfium2 is not installed')
    def test_pages_of_a_pdf(self):
        """The page shows what the reader saw; the server itself never opens a PDF."""
        forbidden = mock.patch('ecosim_studio.pdf._open', side_effect=AssertionError('opened'))
        forbidden.start()   # the stage runs in another process and is not affected
        self.addCleanup(forbidden.stop)
        self.call('POST', '/api/projects/document', {'name': 'paper'})
        base = '/api/projects/paper'
        self.call('POST', f'{base}/documents?name=model.pdf',
                  raw=(small.SMALL / 'pdf/model.pdf').read_bytes())
        self.call('POST', f'{base}/approvals', {'action': 'consent', 'name': 'Test'})
        self.call('GET', f'{base}/documents/pages/1.png', status=404)
        job = self.call('POST', f'{base}/jobs', {'stage': 'intake'})['id']
        self.assertEqual(self.events('paper', job)[-1]['state'], 'done')
        self.assertEqual(self.call('GET', f'{base}/inventory')['findings'], [])
        for page, status in (('99.png', 404), ('1.txt', 404), ('..%2Fscan.json', 404)):
            self.call('GET', f'{base}/documents/pages/{page}', status=status)
        url = f'{self.url}{base}/documents/pages/1.png'
        with urllib.request.urlopen(f'{url}?token={self.studio.token}') as answer:
            self.assertEqual(answer.headers['Content-Type'], 'image/png')
            self.assertEqual(answer.read(4), b'\x89PNG')
        with self.assertRaises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(url)
        refused.exception.close()
        self.assertEqual(refused.exception.code, 403)

    def test_cancel_and_busy(self):
        os.environ['RECORDED'] = 'slow'
        self.addCleanup(os.environ.pop, 'RECORDED', None)
        self.call('POST', '/api/projects/document', {'name': 'paper'})
        base = '/api/projects/paper'
        self.call('POST', f'{base}/documents?name=model.tex', raw=(small.SMALL / small.TEX).read_bytes())
        self.call('POST', f'{base}/approvals', {'action': 'consent', 'name': 'Test'})
        job = self.call('POST', f'{base}/jobs', {'stage': 'intake'})['id']
        self.call('POST', f'{base}/jobs', {'stage': 'intake'}, 409)
        self.call('DELETE', base, {}, 400)
        self.assertEqual(self.call('GET', f'{base}/workflow')['job'], job)
        started = time.time()
        flow = self.call('POST', f'{base}/jobs/{job}/cancel', {})
        self.assertLess(time.time() - started, 10)
        self.assertEqual(flow['stages'][0]['state'], 'cancelled')
        self.call('POST', f'{base}/jobs/{job}/cancel', {}, 409)

    def test_generated_model_in_the_other_tabs(self):
        """Forms cannot contradict the specification; runs need a permission and are shared."""
        root = small.with_code(self.projects / 'model', allow=False)
        base = '/api/projects/model'
        data = self.call('GET', f'{base}/model?file=models/model.json')
        self.call('PUT', f'{base}/model', {'file': 'models/model.json', 'data': data['data']})
        renamed = json.loads(json.dumps(data['data']))
        renamed['agents']['XX'] = renamed['agents'].pop('HH')
        self.call('PUT', f'{base}/model', {'file': 'models/model.json', 'data': renamed}, 422)
        self.call('PUT', f'{base}/model', {'file': 'models/other.json', 'data': data['data']}, 422)
        self.assertEqual(self.call('POST', f'{base}/codegen/changes', {})['files'], [])
        self.call('POST', f'{base}/codegen/write', {'target': 'project', 'overwrite': True}, 400)
        self.call('POST', f'{base}/executions', {}, 409)
        small.allow_run(root)
        run = Toolbox(root).start_run('baseline', periods=3)['execution']
        Toolbox(root).wait(run)
        listed = self.call('GET', f'{base}/executions')['executions']
        self.assertEqual([(e['id'], e['state']) for e in listed], [(run, 'done')])
        self.assertTrue(self.call('GET', f'{base}/executions/{run}/summary'))

    def test_correct_an_equation_on_the_document_screen(self):
        """UI-02, DOC-08: the sign of an equation is corrected next to the original."""
        self.call('POST', '/api/projects/document', {'name': 'paper'})
        base = '/api/projects/paper'
        self.call('POST', f'{base}/documents?name=model.tex', raw=(small.SMALL / small.TEX).read_bytes())
        self.call('POST', f'{base}/approvals', {'action': 'consent', 'name': 'Test'})
        for stage in ('intake', 'formalize'):
            job = self.call('POST', f'{base}/jobs', {'stage': stage})['id']
            self.assertEqual(self.events('paper', job)[-1]['state'], 'done')
        read = self.call('GET', f'{base}/inventory')
        item = next(i for i in read['inventory']['items'] if i['id'] == 'firm_price')
        self.assertEqual(read['links']['firm_price'], 'firm.price')
        place = item['locations'][0]
        lines = self.call('GET', f'{base}/documents/lines?file={place["file"]}&from={place["line_start"]}'
                                 f'&to={place["line_end"]}')
        self.assertIn('theta', '\n'.join(lines['lines']))
        self.call('GET', f'{base}/documents/lines?file=docs/model_spec.json&from=1&to=2', status=404)
        spec = self.call('GET', f'{base}/spec')['spec']
        price = next(e for e in spec['equations'] if e['id'] == 'firm.price')
        cases = [{'expression': '(1 - markup) * wage / productivity'}]
        found = self.call('POST', f'{base}/spec/calculate', {
            'cases': cases, 'samples': [price['examples'][0]['inputs'], {'wage': 1}]})['results']
        self.assertEqual(found[0]['value'], 0.375)
        self.assertIn('error', found[1])
        path, content = f'{base}/inventory/items/firm_price', item['content'].replace('+', '-')
        self.call('PUT', path, {'before': item['content'], 'content': content, 'name': 'Test'}, 422)
        body = {'before': item['content'], 'content': content, 'name': 'Test', 'equation': {
            'before': price, 'cases': cases,
            'examples': [{'inputs': price['examples'][0]['inputs'], 'expected': 0.375}]}}
        read = self.call('PUT', path, body)
        self.call('PUT', path, body, 409)
        item = next(i for i in read['inventory']['items'] if i['id'] == 'firm_price')
        self.assertEqual((item['content'], item['user_check']), (content, 'corrected'))
        spec = self.call('GET', f'{base}/spec')['spec']
        price = next(e for e in spec['equations'] if e['id'] == 'firm.price')
        self.assertEqual((price['latex'], price['provenance']['status']), (content, 'confirmed'))
        states = {s['stage']: s['state'] for s in self.call('GET', f'{base}/workflow')['stages']}
        self.assertEqual((states['intake'], states['formalize']), ('done', 'done'))
        read = self.call('POST', f'{base}/inventory/accept', {'items': None, 'name': 'Test'})
        for i in read['inventory']['items']:
            self.assertEqual(i.get('user_check', 'pending') != 'pending',
                             i['confidence'] == 'high', i['id'])
        # a change of the model itself keeps the printed equation beside it
        body = {'before': price, 'name': 'Test', 'equation': {**price, 'latex': 'p=2',
                                                              'cases': [{'expression': '2'}], 'examples': []}}
        spec = self.call('PUT', f'{base}/spec/equations/firm.price', body)['spec']
        price = next(e for e in spec['equations'] if e['id'] == 'firm.price')
        self.assertEqual((price['latex'], price['source_latex']), ('p=2', content))

    def test_trace_and_tables(self):
        """UI-05, UI-06."""
        root = small.with_code(self.projects / 'model')
        base = '/api/projects/model'
        found = self.call('GET', f'{base}/trace/firm.price')
        self.assertIn('(1 + markup)', found['code']['source'])
        self.assertEqual([c['unit'] for c in found['callers']], ['Firm.firm_plans'])
        self.assertEqual([t['unit'] for t in found['tests']], ['EquationExamples.test_firm_price'])
        self.assertFalse(found['tested'])
        self.call('GET', f'{base}/trace/firm.nothing', status=404)
        self.call('GET', f'{base}/verification/tables', status=404)
        self.assertEqual(self.call('GET', f'{base}/conflicts')['conflicts'], [])
        checks.verify(Toolbox(root))
        self.assertTrue(self.call('GET', f'{base}/trace/firm.price')['tested'])
        found = self.call('GET', f'{base}/verification/tables')
        self.assertEqual({t['name'] for t in found['tables']} >= {'balance_sheet_final',
                                                                  'flow_matrix_final'}, True)
        self.assertFalse(self.call('GET', f'{base}/verification')['current'])

    def test_stylized_facts(self):
        """UI-05, VER-06: the table in the tab Verification."""
        root = small.with_code(self.projects / 'model', lambda data: [
            s.update(periods=30, runs=1) for s in data['scenarios']])
        base = '/api/projects/model/verification/facts'
        found = self.call('GET', base)
        self.assertEqual((found['runs'], found['results'], found['defined']), ([], [], False))
        box = Toolbox(root)
        run = box.start_run('baseline', runs=1, periods=20)['execution']
        self.assertEqual(box.wait(run), 'done')
        found = self.call('GET', base)
        self.assertEqual(found['runs'], [{'execution': run, 'periods': {'baseline': 20}}])
        whole = box.start_run(None, purpose='analyse')['execution']  # with the periods of the scenarios themselves
        self.assertEqual(box.wait(whole), 'done')
        periods = {r['execution']: r['periods'] for r in self.call('GET', base)['runs']}
        self.assertEqual(periods[whole], {'baseline': 30, 'higher_markup': 30})
        body = {'execution': run, 'scenario': 'baseline', 'burn_in': 5}
        result = self.call('POST', base, body)
        self.assertLessEqual({f['verdict'] for f in result['facts']}, {'not defined', 'too few data'})
        saved = self.call('GET', base)['results']
        self.assertEqual([{k: result[k] for k in r} for r in saved], saved)  # the page shows either of them
        self.assertEqual((result['execution'], len(saved)), (run, 1))
        self.call('POST', base, {**body, 'burn_in': -1}, 422)
        self.call('POST', base, {**body, 'scenario': 'none'}, 422)

    def test_drift(self):
        root = small.with_code(self.projects / 'model')
        base, path = '/api/projects/model', root / 'models/model.json'
        path.write_text(path.read_text().replace('"no_of_agents": 100', '"no_of_agents": 90'))
        found = self.call('GET', f'{base}/workflow')['drift']
        self.assertEqual([(d['known'], d['found']) for d in found], [(100, 90)])
        self.call('POST', f'{base}/drift', {'take': [], 'name': 'Test'}, 409)
        flow = self.call('POST', f'{base}/drift', {'take': ['specification'], 'name': 'Test'})
        self.assertEqual(flow['drift'], [])
        self.assertIn('"no_of_agents": 100', path.read_text())

    def test_ordinary_project(self):
        """SPEC-06: nothing about specifications in a project without one."""
        self.call('POST', '/api/projects', {'name': 'plain'})
        self.assertFalse(self.call('GET', '/api/projects/plain')['from_document'])
        self.call('GET', '/api/projects/plain/workflow', status=404)
        self.assertFalse((self.projects / 'plain/.ecosimstudio').exists())

    def test_files_written_while_the_project_is_open(self):
        """The specification is no scenarios file; the files are listed as soon as they exist."""
        root = small.with_spec(self.projects / 'model')
        found = self.call('GET', '/api/projects/model')
        self.assertEqual((found['models'], found['scenarios']), ([], []))
        generate.write_configuration(root)
        found = self.call('GET', '/api/projects/model')
        self.assertEqual((found['models'], found['scenarios']),
                         (['models/model.json'], ['scenarios/scenarios.json']))
        for kind in ('model', 'scenarios'):
            name = found['models' if kind == 'model' else kind][0]
            self.assertTrue(self.call('GET', f'/api/projects/model/{kind}?file={name}')['data'])

    def test_unreadable_specification(self):
        root = small.new(self.projects / 'bad')
        write_json(root / SPEC, {'agents': 3})
        answer = self.call('GET', '/api/projects/bad/spec')
        self.assertIsNone(answer['state'])
        self.assertTrue(answer['findings'])


if __name__ == '__main__':
    unittest.main()
