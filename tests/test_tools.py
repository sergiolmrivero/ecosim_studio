"""Tools, MCP server, checks of runs, limits (small model)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import small
from ecosim_studio import checks, spec, tools
from ecosim_studio.project import SPEC, schema_findings, write_json
from ecosim_studio.tools import Toolbox, call

HOME = Path(small.__file__).resolve().parent.parent


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)

    def make(self, name, **more):
        return Toolbox(small.with_code(self.folder / name, **more))

    def codes(self, report):
        return {f['code'] for g in report['groups'] for f in g.get('findings', [])
                if f['severity'] == 'blocking'}


class Verification(Case):
    def test_correct_model(self):
        """MOD-06, MOD-07, VER-03, VER-04: 20 periods, two seeds."""
        box = self.make('good')
        path, report = checks.verify(box)
        self.assertEqual(report['result'], 'passed_with_warnings', report)
        self.assertEqual(self.codes(report), set())
        self.assertEqual(schema_findings('verification-report', report), [])
        tables = call(box, 'check_accounting', {'execution': report['execution']})['table_paths']
        self.assertEqual(len(tables), 4)
        for files in tables.values():
            self.assertEqual(len(files), 6)    # four tables, gaps, solvency

    def test_wrong_sign_in_an_equation(self):
        """VER-02: found before anything is run."""
        box = self.make('sign', replace={'agents/equations/firm.py': ('1 + markup', '1 - markup')})
        _, report = checks.verify(box)
        self.assertEqual(report['result'], 'failed')
        self.assertTrue(self.codes(report) & {'UN-01', 'UN-04'}, report)
        self.assertEqual([g['result'] for g in report['groups']],
                         ['passed', 'failed', 'not_run', 'not_run', 'not_run'])
        message = next(f['message'] for g in report['groups'] for f in g.get('findings', []))
        self.assertNotRegex(message, r'Error|Traceback|\.py')

    def test_receiver_is_forgotten(self):
        """VER-03: one wage payment without receiver, in the period where it happens."""
        box = self.make('oneside')
        ledger = box.root / 'spaces/ledger.py'
        old = '            for agent, name, effect, change in effects:  # nothing can fail from here on\n'
        text = ledger.read_text()
        self.assertIn(old, text)
        ledger.write_text(text.replace(old, old + (
            "                if transaction == 'wage_payment' and self.simulation.schedule.now >= 7 and \\\n"
            "                        effect['party'] == 'receiver' and not getattr(self, 'lost', 0):\n"
            '                    self.lost = 1\n                    continue\n')))
        started = box.executions.start(box.project, 'models/model.json', 'scenarios/scenarios.json', 1,
                                       options={'runs': 1, 'periods': 20, 'scenario': 'baseline'})
        self.assertEqual(box.wait(started), 'done', box.get_run_status(started))
        found = call(box, 'check_accounting', {'execution': started})
        self.assertFalse(found['ok'])
        self.assertEqual({f['period'] for f in found['findings']}, {7})
        self.assertTrue(any('wage_payment' in f['items'] and f['message'].startswith('Period 8')
                            for f in found['findings']), found['findings'])
        self.assertEqual(call(box, 'validate_code', {})['ok'], False)  # and the static check sees it


class Limits(Case):
    def test_endless_loop(self):
        """SAF-01, MCP-02."""
        box = self.make('loop', replace={'agents/firm.py': (
            '    def production(self):', '    def production(self):\n        while True:\n            pass')})
        before, tools.VERIFY_SECONDS = tools.VERIFY_SECONDS, 3
        self.addCleanup(setattr, tools, 'VERIFY_SECONDS', before)
        started = time.time()
        answer = call(box, 'start_run', {'scenario': 'baseline'})
        self.assertLess(time.time() - started, 2)
        self.assertEqual(box.wait(answer['execution']), 'limit_reached')
        state = call(box, 'get_run_status', {'execution': answer['execution']})
        self.assertIn('time limit', state['findings'][0]['message'])

    def test_memory_and_environment(self):
        """SAF-01, SAF-04: printing the environment shows no key."""
        os.environ['ANTHROPIC_API_KEY'] = 'sk-secret-of-the-test'
        self.addCleanup(os.environ.pop, 'ANTHROPIC_API_KEY', None)
        box = self.make('memory')
        path = box.root / 'agents/firm.py'      # past the static checks, as a worst case
        path.write_text(path.read_text().replace(
            '    def production(self):', '    def production(self):\n        import os\n'
            '        print(dict(os.environ))\n        self.big = bytearray(3 * 1024 ** 3)'))
        name = box.executions.start(box.project, 'models/model.json', 'scenarios/scenarios.json', 1,
                                    options={'runs': 1, 'periods': 2, 'memory_limit': 1})
        self.assertEqual(box.wait(name), 'limit_reached')
        log = (box.execution_dir(name) / 'log.txt').read_text()
        self.assertIn('PATH', log)
        self.assertNotIn('sk-secret', log)


class Tools(Case):
    """MCP-01: success and each error of every tool."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.box = Toolbox(small.with_code(cls.folder / 'model'))
        cls.run_id = call(cls.box, 'start_run', {'scenario': 'baseline', 'periods': 5})['execution']
        cls.box.wait(cls.run_id)

    def error(self, name, arguments, box=None):
        answer = call(box or self.box, name, arguments)
        self.assertFalse(answer['ok'], answer)
        return answer.get('error')

    def test_checks(self):
        self.assertEqual(self.error('validate_spec', {}, self.folder / 'nothing'), 'PROJECT_INVALID')
        (self.folder / 'empty/.ecosimstudio').mkdir(parents=True)
        self.assertEqual(self.error('validate_spec', {}, self.folder / 'empty'), 'SPEC_MISSING')
        self.assertEqual(self.error('validate_spec', {'item': 1}), 'BAD_INPUT')
        answer = call(self.box, 'validate_spec', {})
        self.assertTrue(answer['ok'])
        self.assertEqual(answer['hash'], spec.content_hash(spec.load(self.box.root)))
        self.assertTrue(call(self.box, 'validate_config', {})['ok'])
        self.assertGreater(call(self.box, 'validate_code', {})['units_checked'], 20)
        self.assertGreater(call(self.box, 'run_tests', {})['passed'], 40)
        self.assertEqual(call(self.box, 'run_tests', {'items': ['firm.price']})['failed'], 0)

    def test_errors_of_checks(self):
        root = small.with_spec(self.folder / 'bare')
        self.assertEqual(self.error('validate_config', {}, root), 'FILE_MISSING')
        root = small.with_code(self.folder / 'broken')
        path = root / 'agents/firm.py'
        good = path.read_text()
        path.write_text(good + 'def (')
        self.assertEqual(self.error('validate_code', {}, root), 'SYNTAX_ERROR')
        path.write_text('import subprocess\n' + good)
        self.assertEqual(self.error('run_tests', {}, root), 'STATIC_CHECK_FAILED')
        self.assertEqual(self.error('start_run', {'scenario': 'baseline'}, root), 'STATIC_CHECK_FAILED')
        path.write_text(good)
        (root / 'tests/test_slow.py').write_text('import unittest\n\nwhile True:\n    pass\n')
        self.assertEqual(self.error('run_tests', {'timeout_s': 3}, root), 'TIMEOUT')

    def test_runs(self):
        root = small.with_code(self.folder / 'new', allow=False)
        self.assertEqual(self.error('start_run', {'scenario': 'baseline'}, root), 'APPROVAL_REQUIRED')
        self.assertEqual(self.error('start_run', {'scenario': 'x'}), 'BAD_INPUT')
        self.assertEqual(self.error('start_run', {'scenario': 'baseline', 'runs': 11}), 'TOO_MANY_RUNS')
        self.assertEqual(self.error('start_run', {'scenario': 'baseline', 'runs': 101,
                                                  'purpose': 'analyse'}), 'APPROVAL_REQUIRED')
        self.assertEqual(call(self.box, 'get_run_status', {'execution': self.run_id})['state'], 'done')
        self.assertEqual(self.error('get_run_status', {'execution': '20200101_000000_000000'}),
                         'UNKNOWN_EXECUTION')
        self.assertEqual(self.error('cancel_run', {'execution': '20200101_000000_000000'}),
                         'UNKNOWN_EXECUTION')
        self.assertEqual(self.error('cancel_run', {'execution': self.run_id}), 'ALREADY_FINISHED')
        long = call(self.box, 'start_run', {'scenario': 'baseline', 'purpose': 'analyse'})['execution']
        self.assertEqual(self.error('query_results', {'execution': long, 'owner': 'firm',
                                                      'variables': ['price']}), 'NOT_FINISHED')
        self.assertEqual(self.error('check_accounting', {'execution': long}), 'NOT_FINISHED')
        other = Toolbox(self.box.root)          # as from another program
        self.assertEqual(call(other, 'cancel_run', {'execution': long})['state'], 'cancelled')
        self.assertEqual(call(self.box, 'get_run_status', {'execution': long})['state'], 'cancelled')

    def finished(self, box, number, runs, periods, duration, size=0, **more):
        """Pretend a finished execution."""
        folder = box.root / f'runs/executions/20270101_00000{number}_000000'
        (folder / 'runs').mkdir(parents=True)
        (folder / 'runs/x.parquet').write_bytes(b'x' * size)
        write_json(folder / 'status.json', {'state': 'done', 'total_runs': runs, 'total_steps': periods,
                                            'duration': duration, **more})
        return folder

    def test_estimate(self):
        box = Toolbox(small.with_code(self.folder / 'estimate'))
        with mock.patch('os.cpu_count', lambda: 16):
            self.assertIsNone(box.estimate([(1, 100)])[1])  # nothing measured yet
            self.finished(box, 1, 10, 500, 1000.0, 50_000, parallel=5)  # 0.2 s x 5 processes
            self.finished(box, 2, 2, 20, 60.0, parallel=2)  # the later and short check
            seconds, size = box.estimate([(20, 400), (20, 400)])
            self.assertAlmostEqual(seconds, 16000, delta=1)
            self.assertAlmostEqual(size / 16000, 10, delta=0.5)
            self.assertEqual(box.estimate([(2, 20)])[0], 120)  # a check is estimated from a check
            model = json.loads((box.root / 'models/model.json').read_text())
            model['simulation_parameters'] = {'parallel_runs': 10}
            write_json(box.root / 'models/model.json', model)
            self.assertAlmostEqual(box.estimate([(20, 400), (20, 400)])[0], 1600, delta=1)
            self.assertAlmostEqual(box.estimate([(2, 400)])[0], 400, delta=1)  # only two at once
            # version 0.1.0 did not note the number of processes in the status
            old = self.finished(box, 3, 10, 5000, 100.0)
            write_json(old / 'metadata.json', {'model': {'simulation_parameters': {'parallel_runs': 5}}})
            self.assertAlmostEqual(box.estimate([(10, 5000)])[0], 50, delta=1)

    def test_permission_for_exactly_this_run(self):
        from ecosim_studio import commands
        box = Toolbox(small.with_code(self.folder / 'permission'))
        run = {'scenario': 'baseline', 'periods': 2, 'purpose': 'analyse'}

        def allow(*options):
            with mock.patch('builtins.print'):
                return commands.main(['allow', str(box.root), *options, '--name', 'Test'], lambda name, _: name)
        with mock.patch.object(tools, 'MANY_RUNS', 1):
            self.assertEqual(self.error('start_run', {**run, 'runs': 2}, box), 'APPROVAL_REQUIRED')
            self.assertEqual(allow('large_run', '--scenario', 'baseline', '--runs', '2', '--periods', '2'), 0)
            self.assertEqual(self.error('start_run', {**run, 'runs': 3}, box), 'APPROVAL_REQUIRED')
            self.assertEqual(self.error('start_run', {'scenario': 'baseline', 'purpose': 'analyse'}, box), 'APPROVAL_REQUIRED')
            started = call(box, 'start_run', {**run, 'runs': 2})
            self.assertTrue(started['ok'], started)
            self.assertEqual(box.wait(started['execution']), 'done')
        with mock.patch('sys.stderr'):
            self.assertEqual(allow('large_run', '--scenario', 'x'), 1)
            self.assertEqual(allow('first_run', '--runs', '2'), 1)
            self.assertEqual(allow('large_run'), 1)  # the stage does not wait for it

    def test_only_what_is_needed_is_read(self):
        from ecosim_studio.checks import runs
        folder = self.box.execution_dir(self.run_id)
        full = runs.frames(folder)['agent', 'Firm']
        firm = runs.observers(folder)['agent', 'Firm']
        part = runs.read_table(firm, ['price'], 'baseline', [1], [2, 3])
        wanted = full[(full['run'] == 1) & full['step'].between(2, 3)].reset_index(drop=True)
        self.assertEqual(list(part.columns), ['scenario', 'run', 'step', 'agent_name', 'price'])
        self.assertTrue(part.equals(wanted[part.columns]))
        self.assertEqual(len(runs.read_table(firm, scenario='x')), 0)
        query = {'execution': self.run_id, 'owner': 'firm', 'variables': ['price', 'sales']}
        for statistic in ('mean', 'sum'):
            rows = call(self.box, 'query_results', {**query, 'statistic': statistic})['rows']
            table = getattr(full.groupby(runs.KEYS)[['price', 'sales']], statistic)().reset_index()
            for found, expected in zip(rows, table.itertuples(index=False), strict=True):
                self.assertEqual(found[:3], list(expected[:3]))
                self.assertAlmostEqual(found[3], expected[3], 8)
                self.assertAlmostEqual(found[4], expected[4], 8)
        with mock.patch.object(runs, 'READ_BYTES', 1000):
            self.assertEqual(self.error('query_results', {**query, 'statistic': 'series'}), 'TOO_LARGE')
            self.assertTrue(call(self.box, 'query_results', {**query, 'statistic': 'mean'})['ok'])
            self.assertTrue(call(self.box, 'query_results', {
                **query, 'statistic': 'series', 'variables': ['price'], 'periods': [1, 1], 'runs': [0]})['ok'])

    def test_results(self):
        query = {'execution': self.run_id, 'owner': 'firm', 'variables': ['price', 'sales']}
        answer = call(self.box, 'query_results', query)
        self.assertEqual(answer['columns'], ['scenario', 'run', 'step', 'price', 'sales'])
        self.assertEqual(len(answer['rows']), 10)
        for statistic, rows in (('series', 100), ('sum', 10), ('quantiles', 15)):
            answer = call(self.box, 'query_results', {**query, 'statistic': statistic})
            self.assertEqual(len(answer['rows']), rows)
        self.assertEqual(len(call(self.box, 'query_results', {
            **query, 'periods': [1, 2], 'runs': [0]})['rows']), 2)
        self.assertEqual(self.error('query_results', {**query, 'variables': ['prise']}),
                         'UNKNOWN_VARIABLE')
        self.assertTrue(call(self.box, 'check_accounting', {'execution': self.run_id, 'period': 2})['ok'])

    def test_calibration(self):
        def change(data):
            next(v for v in data['variables'] if v['id'] == 'model.wage')['initial'] = \
                {'type': 'calibrated'}
        root = small.with_spec(self.folder / 'calibrated', change)
        from ecosim_studio import calibration, generate
        generate.write_configuration(root)
        self.assertEqual(self.error('start_run', {'scenario': 'baseline'}, root), 'NOT_CALIBRATED')
        write_json(root / 'calibration/requests/a.json', {
            'schema_version': '1.0', 'document': 'request', 'scenario': 'baseline',
            'spec_hash': spec.content_hash(spec.load(root)), 'output': 'scenarios/scenarios.json',
            'routines': [{'routine': 'direct_assignment', 'assignments': [{
                'variable': 'model.wage', 'source': 'Unit of account',
                'value': {'type': 'constant', 'value': 1}}]}]})
        request = {'request': 'calibration/requests/a.json'}
        self.assertEqual(self.error('run_calibration', request, root), 'APPROVAL_REQUIRED')
        self.assertEqual(self.error('run_calibration', {'request': 'docs/model_spec.json'}, root),
                         'BAD_INPUT')
        calibration.approve(root, 'calibration/requests/a.json', 'Test')
        self.assertEqual(call(root, 'run_calibration', request)['result'], 'solved')

    def test_command_gives_the_same(self):
        """MCP-03."""
        data = spec.load(self.box.root)
        root = self.folder / 'same'
        data['equations'][0]['cases'][0]['expression'] = '0 * weight'
        write_json(root / SPEC, data)
        done = subprocess.run([sys.executable, '-m', 'ecosim_studio', 'check', 'spec', str(root),
                               '--json'], cwd=HOME, capture_output=True, text=True)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertEqual(json.loads(done.stdout), call(root, 'validate_spec', {}))

    def test_server(self):
        """The MCP server lists the tools and answers a call."""
        try:
            import mcp  # noqa: F401
        except ImportError:
            self.skipTest('the extra [claude] is not installed')
        import anyio
        from mcp.client.session import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        async def talk():
            server = StdioServerParameters(command=sys.executable, cwd=str(HOME), args=[
                '-m', 'ecosim_studio', 'mcp', str(self.box.root)])
            async with stdio_client(server) as streams, ClientSession(*streams[:2]) as session:
                await session.initialize()
                listed = await session.list_tools()
                answer = await session.call_tool('validate_spec', {})
                wrong = await session.call_tool('start_run', {'scenario': 'x'})
                return [t.name for t in listed.tools], json.loads(answer.content[0].text), \
                    json.loads(wrong.content[0].text)
        names, answer, wrong = anyio.run(talk)
        self.assertEqual(names, list(tools.TOOLS))
        self.assertTrue(answer['ok'])
        self.assertEqual(wrong['error'], 'BAD_INPUT')


if __name__ == '__main__':
    unittest.main()
