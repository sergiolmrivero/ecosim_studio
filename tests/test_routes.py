"""The routes of specification projects, with recorded agents."""
import importlib.util
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import small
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


class Routes(Case):
    def test_from_upload_to_specification(self):
        self.call('POST', '/api/projects/document', {'name': 'paper'})
        base = '/api/projects/paper'
        self.assertTrue(self.call('GET', base)['from_document'])
        self.call('POST', f'{base}/documents?name=a.docx', raw=b'x', status=415)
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
        self.call('PUT', f'{base}/model', {'file': 'models/model.json', 'data': data['data']}, 400)
        self.assertEqual(self.call('POST', f'{base}/codegen/changes', {})['files'], [])
        self.call('POST', f'{base}/codegen/write', {'target': 'project', 'overwrite': True}, 400)
        self.call('POST', f'{base}/executions', {}, 409)
        small.allow_run(root)
        run = Toolbox(root).start_run('baseline', periods=3)['execution']
        Toolbox(root).wait(run)
        listed = self.call('GET', f'{base}/executions')['executions']
        self.assertEqual([(e['id'], e['state']) for e in listed], [(run, 'done')])
        self.assertTrue(self.call('GET', f'{base}/executions/{run}/summary'))

    def test_ordinary_project(self):
        """SPEC-06: nothing about specifications in a project without one."""
        self.call('POST', '/api/projects', {'name': 'plain'})
        self.assertFalse(self.call('GET', '/api/projects/plain')['from_document'])
        self.call('GET', '/api/projects/plain/workflow', status=404)
        self.assertFalse((self.projects / 'plain/.ecosimstudio').exists())

    def test_unreadable_specification(self):
        root = small.new(self.projects / 'bad')
        write_json(root / SPEC, {'agents': 3})
        answer = self.call('GET', '/api/projects/bad/spec')
        self.assertIsNone(answer['state'])
        self.assertTrue(answer['findings'])


if __name__ == '__main__':
    unittest.main()
