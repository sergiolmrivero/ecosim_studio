"""The nine stages with recorded agents, and Claude Code alone (no network, no cost)."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import small
from ecosim_studio import guard, project, spec, tools, workflow
from ecosim_studio.project import SPEC, ProjectError, read_json, schema_findings, write_json

SDK = str(Path(__file__).resolve().parent / 'recorded_sdk.py')


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.recorded('')

    def recorded(self, flags):
        os.environ['RECORDED'] = flags
        self.addCleanup(os.environ.pop, 'RECORDED', None)

    def stage(self, root, stage, flags=None, **more):
        if flags is not None:
            self.recorded(flags)
        self.events = []
        return workflow.run_stage(root, stage, workflow.Worker(['--sdk', SDK]),
                                  echo=self.events.append, **more)

    def details(self, root, stage):
        return workflow.status(root)['details'][stage]

    def state(self, root, stage):
        return next(s['state'] for s in workflow.status(root)['stages'] if s['stage'] == stage)

    def jobs(self, root):
        return [read_json(p) for p in sorted((root / '.ecosimstudio/jobs').glob('*.json'))]

    def approve(self, root):
        data = spec.load(root)
        spec.confirm(data, None, 'Test')
        write_json(root / SPEC, data)
        return workflow.approve(root, 'Test', spec.content_hash(data))

    def at_code(self):
        """A project just before the generation of code."""
        root = small.with_spec(self.folder / 'model')
        state = workflow.load(root)
        for entry in state['stages'][:4]:
            entry.update(state='done', inputs_hash=workflow.inputs(root, entry['stage']))
        write_json(root / workflow.WORKFLOW, state)
        workflow.consent(root, 'Test')
        self.assertEqual(self.stage(root, 'generate_config'), 'done')
        return root


class OptionalQuestions(Case):
    """Questions that need no answer; found with real Claude agents (SPEC-03)."""

    def setUp(self):
        super().setUp()
        self.root = small.new(self.folder / 'model')
        workflow.consent(self.root, 'Test')
        for stage in ('intake', 'formalize'):
            self.assertEqual(self.stage(self.root, stage), 'done', self.events)
        self.assertEqual(self.stage(self.root, 'check', 'optional'), 'done',
                         self.details(self.root, 'check'))

    def answer(self, option):
        data = spec.load(self.root)
        spec.decide(data, 'markup', option, 'Test')
        write_json(self.root / SPEC, data)

    def test_open_question_is_reported_and_does_not_stop(self):
        self.assertIn('Still open: ', self.details(self.root, 'check')['message'])
        self.assertEqual(self.approve(self.root), 'done')

    def test_an_answer_cannot_be_skipped(self):
        self.answer('change')
        self.assertEqual(self.state(self.root, 'check'), 'stale')
        with self.assertRaisesRegex(ProjectError, 'needs'):
            self.approve(self.root)
        self.assertEqual(self.stage(self.root, 'check'), 'done', self.details(self.root, 'check'))
        price = next(e for e in spec.load(self.root)['equations'] if e['id'] == 'firm.price')
        self.assertEqual(price['cases'][0]['expression'], 'markup + wage / productivity')
        self.assertEqual(self.jobs(self.root)[-1]['role'], 'model-reviewer')
        self.assertEqual(self.approve(self.root), 'done')

    def test_an_answer_that_changes_nothing_needs_no_second_review(self):
        self.answer('keep')
        before = len(self.jobs(self.root))
        self.assertEqual(self.stage(self.root, 'check'), 'done')
        self.assertEqual([j['role'] for j in self.jobs(self.root)[before:]], ['document-reader'])
        self.assertEqual(self.approve(self.root), 'done')


class WholeWorkflow(Case):
    def test_all_stages(self):
        """WF-01, WF-02, AGT-02, AGT-05, AGT-08, SAF-03, SAF-04."""
        root = small.new(self.folder / 'model')
        with self.assertRaisesRegex(ProjectError, 'needs'):
            self.stage(root, 'generate_code')
        self.assertEqual(self.stage(root, 'intake'), 'needs_user')   # no consent yet
        self.assertIn('sent to Claude', self.details(root, 'intake')['message'])
        self.assertEqual(self.jobs(root) and list((root / workflow.HANDOFF).glob('*')), [])
        workflow.consent(root, 'Test')
        os.environ['ANTHROPIC_API_KEY'] = 'sk-secret-of-the-test'
        self.addCleanup(os.environ.pop, 'ANTHROPIC_API_KEY', None)
        self.assertEqual(self.stage(root, 'intake'), 'done', self.events)
        self.assertEqual(self.stage(root, 'formalize'), 'done', self.events)
        self.assertEqual(self.stage(root, 'check', 'question'), 'needs_user')
        self.assertFalse((root / 'agents').exists())
        with self.assertRaises(ProjectError):
            workflow.approve(root, 'Test', spec.content_hash(spec.load(root)))
        data = spec.load(root)
        spec.decide(data, 'markup', 'keep', 'Test')
        write_json(root / SPEC, data)
        self.assertEqual(self.stage(root, 'check'), 'done', self.details(root, 'check'))
        self.assertEqual(self.approve(root), 'done')
        self.assertEqual(self.stage(root, 'generate_config', ''), 'done')
        self.assertEqual(self.stage(root, 'generate_code'), 'done', self.details(root, 'generate_code'))
        self.assertEqual(self.stage(root, 'calibrate'), 'done')
        self.assertEqual(self.stage(root, 'verify'), 'needs_user')   # first run of new code
        need = next(n for n in workflow.approvals_needed(root) if n['action'] == 'first_run')
        self.assertIn('ABMEcoSim', need['text'])
        workflow.allow(root, 'first_run', need['content'], 'Test')
        self.assertEqual(self.stage(root, 'verify', 'forbidden'), 'done', self.details(root, 'verify'))
        self.assertTrue(any('Refused' in e['text'] for e in self.events))
        self.assertEqual(workflow.approvals_needed(root), [])
        with mock.patch.object(tools, 'MANY_RUNS', 1):  # as if this run were a large one
            self.assertEqual(self.stage(root, 'run_analyse', ''), 'needs_user')
            need, = workflow.status(root)['approvals_needed']
            self.assertEqual((need['action'], need['content']), (
                'large_run', {'scenario': None, 'runs': None, 'periods': None}))
            self.assertIn('runs, about', need['text'])
            workflow.allow(root, need['action'], need['content'], 'Test')
            self.assertEqual(workflow.approvals_needed(root), [])
            self.assertEqual(self.stage(root, 'run_analyse', ''), 'done', self.details(root, 'run_analyse'))
        status = workflow.status(root)
        self.assertEqual([s['state'] for s in status['stages']], ['done'] * 9)
        self.assertIsNone(status['next'])
        self.assertEqual(schema_findings('workflow-state', workflow.load(root)), [])
        self.assertGreater(workflow.load(root)['budget']['estimated_spent_usd'], 0)
        for path in (root / workflow.HANDOFF).glob('*.json'):
            self.assertEqual(schema_findings('handoff', read_json(path)), [], path)
        logs = [json.loads(line) for p in (root / workflow.LOG).glob('*_generate_code.jsonl')
                for line in p.read_text().splitlines()]
        self.assertIn('agents/equations/firm.py', {e.get('path') for e in logs})
        refused = [line for p in (root / workflow.LOG).glob('*_verify.jsonl')
                   for line in p.read_text().splitlines() if '"refused"' in line]
        self.assertEqual(len(refused), 1)
        for path in root.rglob('*'):  # the key is nowhere
            if path.is_file():
                self.assertNotIn(b'sk-secret-of-the-test', path.read_bytes(), path)

    def test_worker_options(self):
        """AGT-01: only the tools and skills of the role, no shell, no foreign settings."""
        root = small.new(self.folder / 'model')
        workflow.consent(root, 'Test')
        self.stage(root, 'intake')
        options = read_json(root / 'options.json')
        self.assertEqual(options['tools'], ['Read', 'Grep', 'Glob', 'Write', 'Edit', 'Skill'])
        self.assertEqual(options['setting_sources'], [])
        self.assertEqual(options['permission_mode'], 'dontAsk')
        self.assertTrue(options['strict_mcp_config'])
        self.assertIn('mcp__ecosimstudio__validate_spec', options['allowed_tools'])
        self.assertNotIn('mcp__ecosimstudio__start_run', options['allowed_tools'])
        self.assertIn('ecosimstudio:read-latex-model', options['skills'])


class Repair(Case):
    def test_wrong_sign_is_corrected(self):
        """GEN-03: a wrong equation is corrected before agents are written."""
        root = self.at_code()
        self.assertEqual(self.stage(root, 'generate_code', 'wrong_sign'), 'done')
        texts = [e['text'] for e in self.events]
        found = next(i for i, t in enumerate(texts) if '"Price' in t or 'firm.price' in t or 'UN-' in t
                     or 'gives' in t)
        agents = next(i for i, t in enumerate(texts) if t.startswith('Agents:'))
        self.assertLess(found, agents)

    def test_three_attempts(self):
        """AGT-03, GEN-03."""
        root = self.at_code()
        self.assertEqual(self.stage(root, 'generate_code', 'always_wrong'), 'needs_user')
        self.assertIn('Three attempts', self.details(root, 'generate_code')['message'])
        self.assertEqual(len(self.jobs(root)), 3)
        self.assertIn('NotImplementedError', (root / 'agents/firm.py').read_text())
        self.assertEqual(self.stage(root, 'generate_code', '', more_attempts=True), 'done')

    def test_resume(self):
        """WF-05, AGT-04, AGT-09."""
        root = self.at_code()
        self.assertEqual(self.stage(root, 'generate_code', 'crash'), 'failed')
        first = self.jobs(root)[0]['items']
        self.assertEqual(self.stage(root, 'generate_code', ''), 'done')
        second = self.jobs(root)[1]['items']
        self.assertEqual(second, first[5:])

    def test_network_and_missing_handover(self):
        root = self.at_code()
        self.assertEqual(self.stage(root, 'generate_code', 'offline'), 'failed')
        self.assertIn('network unreachable', self.details(root, 'generate_code')['message'])
        self.assertEqual(self.stage(root, 'generate_code', 'no_handover'), 'failed')
        for path in (root / workflow.HANDOFF).glob('*.json'):
            self.assertEqual(read_json(path)['result'], 'failed')

    def test_reading_during_work(self):
        """A page that asks for the state while a job begins or ends never sees "interrupted"."""
        root, seen, stop = self.at_code(), set(), threading.Event()

        def look():
            while not stop.is_set():
                state = workflow.status(root)['stages'][4]
                seen.add(state['state'])
        readers = [threading.Thread(target=look) for _ in range(3)]
        for reader in readers:
            reader.start()
        try:
            for _ in range(15):
                self.assertEqual(self.stage(root, 'generate_config'), 'done')
        finally:
            stop.set()
            for reader in readers:
                reader.join()
        self.assertLessEqual(seen, {'running', 'done'})
        self.assertEqual(self.state(root, 'generate_config'), 'done')

    def test_one_program_at_a_time(self):
        for left_over in (None, {'mode': 'studio', 'pid': 2 ** 22 + 5, 'since': '', 'run': 'old',
                                 'stage': 'check'}):
            with self.subTest(left_over=bool(left_over)):
                self.compete(left_over)

    def compete(self, left_over):
        root, results = small.with_spec(self.folder / f'model{bool(left_over)}'), []
        if left_over:
            write_json(root / workflow.LOCK, left_over)
        start = threading.Barrier(6)

        def take(number):
            start.wait()
            try:
                workflow._take_lock(root, workflow.Worker([]), f'run{number}', 'generate_config')
                results.append(number)
            except ProjectError as error:
                self.assertEqual(error.code, 'BUSY')
        threads = [threading.Thread(target=take, args=(n,)) for n in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(results), 1)
        self.assertEqual(workflow.lock_of(root)['run'], f'run{results[0]}')

    def test_user_edit_is_kept(self):
        """SAF-03: an edited function is not replaced without permission."""
        root = small.with_code(self.folder / 'model')
        path = root / 'agents/equations/firm.py'
        text = path.read_text()
        path.write_text(text.replace('return', 'result = 0  # mine\n        return', 1))
        name = guard.edited_functions(root, 'agents/equations/firm.py')
        self.assertEqual(name, ['FirmEquations.expected_sales'])
        write = {'file_path': str(path), 'content': text}
        self.assertIn('has changed', guard.refusal(root, 'code-generator', 'Write', write))
        other = path.read_text().replace('(1 + markup)', '(1.0 + markup)')
        write = {'file_path': str(path), 'content': other}
        self.assertIsNone(guard.refusal(root, 'code-generator', 'Write', write))
        path.write_text(other)
        guard.after_write(root, 'code-generator', 'Write', write)
        self.assertEqual(guard.edited_functions(root, 'agents/equations/firm.py'), name)

    def test_agent_corrects_its_own_test(self):
        """Seen with real agents: a verifier could not replace the test that it had just written."""
        root = small.with_code(self.folder / 'model')
        path = root / 'tests/test_more.py'
        for text in ('import os\n\n\ndef test_a():\n    pass\n', 'def test_a():\n    return 1\n'):
            write = {'file_path': str(path), 'content': text}
            self.assertIsNone(guard.refusal(root, 'verifier', 'Write', write))
            path.write_text(text)
            guard.after_write(root, 'verifier', 'Write', write)
        path.write_text('def test_a():\n    return 2\n')     # now by the user
        self.assertIn('has changed', guard.refusal(root, 'verifier', 'Write', write))

    def test_budget(self):
        root = self.at_code()
        workflow.set_options(root, budget=0.01)
        self.assertEqual(self.stage(root, 'generate_code'), 'needs_user')
        details = self.details(root, 'generate_code')
        self.assertIn('budget', details['message'])
        self.assertRegex(details['message'], r'\d+ functions are written and kept; \d+ are still')
        done = len(self.jobs(root)[0]['items'])
        workflow.set_options(root, budget=5)       # AGT-07: goes on where it stopped
        self.assertEqual(self.stage(root, 'generate_code'), 'done')
        self.assertGreater(done, 0)
        self.assertFalse(set(self.jobs(root)[0]['items']) & set(self.jobs(root)[1]['items']))

    def test_estimate_during_the_work(self):
        """AGT-07, AGT-10: tokens times price of the chosen model, each answer once."""
        root = self.at_code()
        workflow.set_options(root, model='claude-sonnet-5-6')
        self.assertEqual(self.stage(root, 'generate_code'), 'done')
        costs = [e['cost_usd'] for e in self.events if e['kind'] == 'cost']
        self.assertEqual(set(costs), {round((1000 * 2 + 200 * 10 + 10000 * 0.1) / 1e6, 4)})
        self.assertEqual(len(costs), len(self.jobs(root)))
        log = ''.join(p.read_text() for p in (root / workflow.LOG).glob('*_generate_code.jsonl'))
        self.assertIn('Model claude-sonnet-5-6', log)


class Cancel(Case):
    def test_cancel(self):
        """Cancelling ends the worker within ten seconds; the state says so."""
        root = small.new(self.folder / 'model')
        workflow.consent(root, 'Test')
        env = {**os.environ, 'RECORDED': 'slow',
               'PYTHONPATH': str(Path(workflow.__file__).resolve().parent.parent)}
        process = subprocess.Popen([sys.executable, '-m', 'ecosim_studio', 'stage', str(root),
                                    'intake', '--claude', '--worker-option=--sdk',
                                    f'--worker-option={SDK}'], env=env, stdout=subprocess.PIPE, text=True)
        for line in process.stdout:
            if 'Working on' in line:
                break
        with self.assertRaisesRegex(ProjectError, 'already'):
            workflow.run_stage(root, 'intake')
        started = time.time()
        process.terminate()
        process.communicate(timeout=15)
        self.assertLess(time.time() - started, 10)
        self.assertEqual(self.state(root, 'intake'), 'cancelled')
        self.assertIsNone(workflow.lock_of(root))


class ClaudeCodeAlone(Case):
    def test_same_states(self):
        """APP-07: the same stages, driven by commands as in a Claude Code session."""
        import asyncio
        import importlib.util
        loader = importlib.util.spec_from_file_location('recorded', SDK)
        sdk = importlib.util.module_from_spec(loader)
        loader.loader.exec_module(sdk)
        root = small.new(self.folder / 'model')

        def subagent(job):
            """What Claude Code does: run the subagent with the hooks of the settings."""
            def hook(kind):
                async def call(data, *_):
                    return guard.answer(root, {**data, 'agent_type': f'ecosimstudio:{job["role"]}'})
                return [sdk.HookMatcher(hooks=[call])]
            client = sdk.ClaudeSDKClient(sdk.ClaudeAgentOptions(cwd=str(root), hooks={
                'PreToolUse': hook(1), 'PostToolUse': hook(2), 'Stop': hook(3)}))

            async def play():
                await client.query(job['prompt'])
                async for _ in client.receive_response():
                    pass
            asyncio.run(play())
        for stage in project.STAGES:
            if stage == 'approve':
                self.assertEqual(self.approve(root), 'done')
                continue
            if stage == 'verify':
                small.allow_run(root)
            for _ in range(8):
                state = workflow.run_stage(root, stage, workflow.ClaudeCode())
                if state != 'running':
                    break
                with self.assertRaisesRegex(ProjectError, 'already'):
                    workflow.run_stage(root, stage)       # the application must wait
                subagent(workflow.current_job(root))
            self.assertEqual(state, 'done', (stage, self.details(root, stage)))
        self.assertIsNone(workflow.status(root)['next'])


if __name__ == '__main__':
    unittest.main()
