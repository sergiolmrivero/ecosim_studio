"""UI-09, SAF-04: the key for Claude that is typed in the interface. Nothing here calls Anthropic."""
import contextlib
import io
import json
import os
import shlex
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import small
from test_routes import SDK, Case as Routes
from ecosim_studio import access, claude_setup, claude_worker, migrate, workflow_routes

KEY = 'sk-ant-api03-key-of-the-test-not-real-WXYZ'
# an agent that says and writes down the key that it finds in its environment
TALKATIVE = f'''
__file__ = {SDK!r}
exec(compile(open({SDK!r}, encoding='utf-8').read(), {SDK!r}, 'exec'))
class _Talkative(ClaudeSDKClient):
    async def receive_response(self):
        yield AssistantMessage([TextBlock('The key is ' + os.environ.get('ANTHROPIC_API_KEY', 'absent'))])
        async for message in super().receive_response():
            yield message
ClaudeSDKClient = _Talkative
'''


class _Anthropic(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.seen.append((self.path, dict(self.headers)))
        self.send_response(self.server.status)
        if self.server.status == 302:
            self.send_header('Location', '/elsewhere')
        self.send_header('Content-Length', '2')
        self.end_headers()
        self.wfile.write(b'{}')

    def log_message(self, *args):
        pass


class KeyCase(Routes):
    def setUp(self):
        super().setUp()
        self.anthropic = ThreadingHTTPServer(('127.0.0.1', 0), _Anthropic)
        self.anthropic.status, self.anthropic.seen = 200, []
        threading.Thread(target=self.anthropic.serve_forever, daemon=True).start()
        self.addCleanup(self.anthropic.server_close)
        self.addCleanup(self.anthropic.shutdown)
        clean = {k: v for k, v in os.environ.items()
                 if not k.startswith(('ANTHROPIC_', 'CLAUDE_CODE_USE_')) and not k.lower().endswith('_proxy')}
        clean['ANTHROPIC_BASE_URL'] = f'http://127.0.0.1:{self.anthropic.server_port}'
        patch = mock.patch.dict(os.environ, clean, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def key(self, key=KEY, status=200):
        return self.call('POST', '/api/claude-key', {'key': key}, status)


class Typed(KeyCase):
    def test_set_and_remove(self):
        self.assertIsNone(self.call('GET', '/api/claude-key')['source'])
        state = self.key(f'  {KEY}\n')
        self.assertEqual((state['source'], state['ending'], state['note']), ('typed', 'WXYZ', None))
        path, headers = self.anthropic.seen[0]
        self.assertTrue(path.startswith('/v1/models'))
        self.assertEqual({k.lower(): v for k, v in headers.items()}['x-api-key'], KEY)
        self.assertNotIn(KEY, os.environ.values())
        for answer in (state, self.call('GET', '/api/claude-key')):
            self.assertNotIn(KEY, json.dumps(answer))
        self.assertNotIn(KEY, repr(self.studio.jobs.access))
        self.assertIsNone(self.call('DELETE', '/api/claude-key')['source'])

    def test_refused_and_unchecked(self):
        self.key()
        self.anthropic.status = 401
        self.assertIn('refused', self.key(KEY[:-4] + 'ABCD', 422)['error'])
        self.assertEqual(self.call('GET', '/api/claude-key')['ending'], 'WXYZ')  # the earlier one stays
        for status in (302, 500):
            self.anthropic.status, self.anthropic.seen[:] = status, []
            self.assertIn('could not be asked', self.key()['note'])
            self.assertEqual(len(self.anthropic.seen), 1)  # a redirect is not followed

    def test_not_a_key(self):
        for text in ('', None, 5, 'sk-ant', f'{KEY}\nX: y', KEY + 'é', 'sk-ant-admin01-' + 'x' * 30,
                     'sk-ant-oat01-' + 'x' * 30):
            error = self.key(text, 422)['error']
            if len(str(text)) > 20:
                self.assertNotIn(str(text), error)
        self.assertEqual(self.anthropic.seen, [])

    def test_only_for_the_page_on_this_computer(self):
        self.call('POST', '/api/claude-key', {'key': KEY}, 403, token=False)
        self.call('GET', '/api/claude-key', status=403, token=False)
        self.studio.jobs.access.local = False
        self.assertIn('Other computers', self.key(status=422)['error'])
        self.assertEqual(self.anthropic.seen, [])

    def test_before_the_environment(self):
        os.environ.update(ANTHROPIC_API_KEY='sk-ant-of-the-environment-1234', CLAUDE_CODE_USE_BEDROCK='1',
                          ANTHROPIC_AUTH_TOKEN='token')
        self.assertEqual(self.call('GET', '/api/claude-key')['source'], 'cloud')
        del os.environ['CLAUDE_CODE_USE_BEDROCK']
        self.assertEqual(self.call('GET', '/api/claude-key')['ending'], '1234')
        known = self.studio.jobs.access
        self.assertIsNone(known.environment('intake'))
        os.environ['CLAUDE_CODE_USE_BEDROCK'] = '1'
        self.key()
        given = known.environment('intake')
        self.assertEqual(given['ANTHROPIC_API_KEY'], KEY)
        self.assertFalse({'CLAUDE_CODE_USE_BEDROCK', 'ANTHROPIC_AUTH_TOKEN'} & set(given))
        self.assertIsNone(known.environment('generate_config'))


class Used(KeyCase):
    def project(self):
        self.call('POST', '/api/projects/document', {'name': 'paper'})
        base = '/api/projects/paper'
        self.call('POST', f'{base}/documents?name=model.tex', raw=(small.SMALL / small.TEX).read_bytes())
        self.call('POST', f'{base}/approvals', {'action': 'consent', 'name': 'Test'})
        return base

    def test_asked_for_when_a_step_needs_it(self):
        base = self.project()
        self.studio.jobs.options = []
        with mock.patch.object(claude_worker.importlib.util, 'find_spec', return_value=object()):
            self.assertTrue(self.call('GET', f'{base}/workflow')['asks_key'])
            self.assertIn('Claude access', self.call('POST', f'{base}/jobs', {'stage': 'intake'}, 503)['error'])
            self.key()
            flow = self.call('GET', f'{base}/workflow')
        self.assertEqual((flow['asks_key'], flow['claude_problem']), (False, None))
        with mock.patch.object(claude_worker.importlib.util, 'find_spec', return_value=None):
            flow = self.call('GET', f'{base}/workflow')
        self.assertFalse(flow['asks_key'])  # a key would not help
        self.assertIn('not installed', flow['claude_problem'])

    def test_reaches_the_agent_and_nothing_else(self):
        base = self.project()
        sdk = Path(self.studio.workspace.root) / 'talkative.py'
        sdk.write_text(TALKATIVE, encoding='utf-8')
        self.studio.jobs.options = ['--sdk', str(sdk)]
        shown = io.StringIO()
        with contextlib.redirect_stderr(shown), contextlib.redirect_stdout(shown):
            self.key()
            job = self.call('POST', f'{base}/jobs', {'stage': 'intake'})['id']
            events = self.events('paper', job)
        self.assertEqual(events[-1]['state'], 'done', events)
        self.assertIn('The key is ***', json.dumps(events))  # the agent had it, the log hides it
        self.assertNotIn(KEY, json.dumps(events) + shown.getvalue())
        files = [p for p in Path(self.studio.workspace.root).rglob('*') if p.is_file()]
        self.assertGreater(len(files), 5)
        self.assertEqual([p for p in files if KEY.encode() in p.read_bytes()], [])

    def test_stages_of_the_workflow(self):
        """Every stage that the page asks a key for can get one."""
        self.assertLessEqual(set(access.STAGES), set(workflow_routes.workflow.STAGES))


class Plan(KeyCase):
    """UI-10: the way through Claude Code, with the login of the user."""
    STATUS = {'loggedIn': True, 'authMethod': 'claude.ai', 'subscriptionType': 'pro',
              'email': 'person@example.org', 'orgName': 'Somebody'}

    def program(self, version='2.1.400', status=None):
        def run(command, **more):
            return mock.Mock(stdout=f'{version} (Claude Code)' if command[1] == '--version'
                             else json.dumps(self.STATUS if status is None else status))
        for name, value in (('which', '/bin/claude'), ('run', run)):
            patch = mock.patch.object(claude_setup, {'which': 'shutil', 'run': 'subprocess'}[name],
                                      mock.Mock(**{name: mock.Mock(side_effect=value) if name == 'run' else
                                                   mock.Mock(return_value=value)},
                                                TimeoutExpired=subprocess.TimeoutExpired, DEVNULL=-3))
            patch.start()
            self.addCleanup(patch.stop)

    def setUp(self):
        super().setUp()
        self.call('POST', '/api/projects/document', {'name': 'my-paper'})
        self.path = '/api/projects/my-paper/claude-code'
        self.root = self.studio.workspace.projects_dir / 'my-paper'

    def test_prepare(self):
        self.program()
        state = self.call('GET', self.path)
        self.assertEqual((state['installed'], state['recent'], state['signed_in'], state['plan']), (True, True, True, 'pro'))
        self.assertNotIn('example.org', json.dumps(state))
        self.assertNotIn('Somebody', json.dumps(state))
        self.assertIn('.mcp.json', state['new'])
        self.assertFalse((self.root / '.mcp.json').exists())  # looking writes nothing
        if os.name != 'nt':
            self.assertEqual(shlex.split(state['command']), ['cd', str(self.root.resolve())])
        (self.root / 'CLAUDE.md').write_text('mine')
        state = self.call('POST', self.path, {})
        self.assertEqual((state['new'], state['kept']), ([], ['CLAUDE.md']))
        self.assertEqual((self.root / 'CLAUDE.md').read_text(), 'mine')
        self.assertTrue((self.root / '.claude/agents/verifier.md').is_file())
        self.call('GET', self.path, status=403, token=False)

    def test_no_plan(self):
        self.program(status={'loggedIn': True, 'authMethod': 'api_key', 'subscriptionType': 'pro'})
        state = self.call('GET', self.path)
        self.assertEqual((state['signed_in'], state['plan'], state['environment_key']), (True, None, False))
        os.environ['ANTHROPIC_API_KEY'] = KEY
        self.program(status={'loggedIn': False})
        state = self.call('GET', self.path)
        self.assertEqual((state['signed_in'], state['environment_key']), (False, True))
        self.assertNotIn(KEY, json.dumps(state))
        self.program(status=[])
        self.assertIsNone(self.call('GET', self.path)['signed_in'])

    def test_old_or_missing(self):
        self.program(version='2.0.1')
        self.assertFalse(self.call('GET', self.path)['recent'])
        self.assertIn('claude update', self.call('POST', self.path, {}, 422)['error'])
        self.assertFalse((self.root / '.mcp.json').exists())
        with mock.patch.object(claude_setup.shutil, 'which', return_value=None):
            self.assertFalse(self.call('GET', self.path)['installed'])


class ImportCheck(unittest.TestCase):
    def test_code_of_the_project_sees_no_key(self):
        """SAF-04: also not when an old project is converted."""
        done = mock.Mock(returncode=0)
        with mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': KEY}), \
                mock.patch.object(migrate.subprocess, 'run', return_value=done) as run:
            self.assertIsNone(migrate.check_imports('.'))
        self.assertNotIn(KEY, run.call_args.kwargs['env'].values())


del Routes, KeyCase

if __name__ == '__main__':
    unittest.main()
