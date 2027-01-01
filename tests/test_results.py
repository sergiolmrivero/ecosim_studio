"""The dashboard reads result files block by block, whatever their size."""
import http.client
import json
import math
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import quote

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from ecosim_studio import results  # noqa: E402
from ecosim_studio.projects import StudioError, Workspace  # noqa: E402
from ecosim_studio.server import Studio, make_handler  # noqa: E402

KEYS = ['scenario', 'run', 'step']
EXECUTION = '20270101_000000_000000'


def table(scenarios=('B', 'A'), runs=3, steps=7, agents=11):
    """Results as ABMEcoSim writes them, with values that differ everywhere."""
    frame = pd.DataFrame([(s, r, t, f'Firm_{a}') for s in scenarios for r in range(runs)
                          for t in range(steps) for a in range(agents)], columns=[*KEYS, 'agent_name'])
    draw = np.random.default_rng(1)
    frame.insert(0, 'simulation', 'T')
    frame['x'], frame['y'] = draw.lognormal(size=len(frame)), draw.normal(size=len(frame))
    frame.loc[5, 'y'] = math.nan
    frame['label'] = 'text'
    return frame


def write_execution(workspace, frame, **options):
    """An execution with one agent observer; returns the path of its file."""
    folder = Path(workspace) / 'executions' / 'P' / EXECUTION
    (folder / 'runs').mkdir(parents=True)
    path = folder / 'runs' / 'T_Firm_obs1.parquet'
    if frame is not None:
        pq.write_table(pa.Table.from_pandas(frame, preserve_index=False), path, **options)
    (folder / 'status.json').write_text(json.dumps({'state': 'done'}), encoding='utf-8')
    (folder / 'metadata.json').write_text(json.dumps({
        'scenarios': {'scenarios': {'B': {}, 'A': {}}},
        'observers': [{'name': 'Firm_obs1', 'kind': 'agent', 'entity': 'Firm', 'id_column': 'agent_name',
                       'vars': ['x', 'y', 'label'], 'file': str(path)}]}), encoding='utf-8')
    return path


class ResultTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.frame = table()

    def open(self, frame=None, **options):
        write_execution(self.folder, self.frame if frame is None else frame, **options)
        return results.Executions(Workspace(self.folder))

    def test_blocks_that_cross_runs_give_the_values_of_a_full_read(self):
        # one run has 77 rows: blocks inside a run, across runs, equal to a run, and one for all
        mixed = self.frame.sample(frac=1, random_state=1)  # rows of all runs in every block
        for number, (frame, size) in enumerate([(self.frame, 10), (self.frame, 50), (self.frame, 77),
                                                (self.frame, 200), (self.frame, 10_000), (mixed, 50)]):
            self.folder = self.folder / str(number)
            executions = self.open(frame, row_group_size=size)
            for stat in results.STATS:
                with self.subTest(size=size, stat=stat):
                    wanted = frame.groupby(KEYS, as_index=False)[['x', 'y']].agg(stat)
                    found = executions._values('P', EXECUTION, 'Firm_obs1', stat)[1]
                    pd.testing.assert_frame_equal(found, wanted, check_dtype=False, rtol=1e-12)

    def test_summary(self):
        found = self.open(row_group_size=50).summary('P', EXECUTION)['observers'][0]
        self.assertEqual({k: found[k] for k in ('vars', 'rows', 'entities', 'scenarios', 'runs', 'steps')}, {
            'vars': ['x', 'y'], 'rows': len(self.frame), 'entities': 11, 'scenarios': ['A', 'B'],
            'runs': [0, 1, 2], 'steps': [0, 6]})

    def test_empty_file(self):
        executions = self.open(self.frame.head(0))
        self.assertEqual(executions.summary('P', EXECUTION)['observers'][0]['rows'], 0)
        self.assertEqual(executions.series('P', EXECUTION, 'Firm_obs1')['scenarios'], {})
        with self.assertRaises(StudioError):
            executions.compare('P', EXECUTION, 'Firm_obs1')
        with self.assertRaises(StudioError):
            executions.distribution('P', EXECUTION, 'Firm_obs1', 'x')

    def test_distribution(self):
        executions, f = self.open(row_group_size=50), self.frame
        for scenario, run, step in (('A', 1, 3), ('A', 'all', None), (None, None, 0)):
            rows = f[(f['step'] == (6 if step is None else step))
                     & (f['scenario'].eq(scenario) if scenario else True)
                     & (f['run'].eq(run) if isinstance(run, int) else True)]
            found = executions.distribution('P', EXECUTION, 'Firm_obs1', 'x', step, scenario, run)
            self.assertEqual(found['n'], len(rows))
            self.assertAlmostEqual(found['mean'], rows['x'].mean())
            self.assertEqual(found['steps'], [0, 6])
        for more in ({'run': 9}, {'scenario': 'C'}, {'step': 99}):
            with self.assertRaises(StudioError):
                executions.distribution('P', EXECUTION, 'Firm_obs1', 'x', **more)

    def test_means_without_replicas(self):
        executions = self.open()
        full = executions.series('P', EXECUTION, 'Firm_obs1')['scenarios']
        short = executions.series('P', EXECUTION, 'Firm_obs1', replicas=False)['scenarios']
        self.assertEqual(short, {name: {**values, 'runs': {}} for name, values in full.items()})
        self.assertEqual(len(full['A']['runs']), 3)

    def test_only_missing_variables_are_read(self):
        executions = self.open()
        with mock.patch.object(executions, 'read_aggregate', wraps=executions.read_aggregate) as read:
            executions.series('P', EXECUTION, 'Firm_obs1', variables=['x'])
            executions.series('P', EXECUTION, 'Firm_obs1', variables=['y', 'x'])
            executions.series('P', EXECUTION, 'Firm_obs1', variables=['y'])
        self.assertEqual([call.args[3] for call in read.call_args_list], [['x'], ['y']])

    def test_equal_requests_at_the_same_time_read_once(self):
        executions, answers = self.open(), []
        with mock.patch.object(executions, 'read_aggregate', wraps=executions.read_aggregate) as read:
            threads = [threading.Thread(target=lambda: answers.append(
                executions.series('P', EXECUTION, 'Firm_obs1'))) for _ in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(read.call_count, 1)
        self.assertEqual(answers, answers[:1] * 6)

    def test_cache_has_a_limit_in_bytes(self):
        executions = self.open()
        with mock.patch.object(results, 'CACHE_BYTES', 1):
            for stat in results.STATS:
                executions.series('P', EXECUTION, 'Firm_obs1', stat)
                self.assertEqual(len(executions._cache), 1)

    def request(self, executions, query):
        studio = Studio(self.folder)
        studio.executions = executions
        server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(studio))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=20)
        self.addCleanup(connection.close)
        connection.request('GET', f'/api/projects/P/executions/{EXECUTION}/csv?{query}')
        return connection.getresponse()

    def test_raw_csv_is_sent_in_parts_and_complete(self):
        executions = self.open(row_group_size=50)
        with mock.patch.object(results, 'CSV_ROWS', 20):
            answer = self.request(executions, f'observer={quote("Firm_obs1")}&raw=1')
            text = answer.read().decode('utf-8')
        self.assertEqual(answer.getheader('Transfer-Encoding'), 'chunked')
        self.assertEqual(text, self.frame.to_csv(index=False))

    def test_interrupted_raw_csv_is_not_taken_for_complete(self):
        executions = self.open()

        def broken(*_):
            yield 'a,b\n'
            raise OSError('disk')
        with mock.patch.object(executions, 'raw_csv', broken), mock.patch('traceback.print_exc'):
            answer = self.request(executions, 'observer=Firm_obs1&raw=1')
            with self.assertRaises(http.client.IncompleteRead):
                answer.read()

    @unittest.skipUnless(sys.platform == 'linux', 'reads the highest memory from /proc')
    def test_memory_does_not_grow_with_the_file(self):
        """A file that needs about 2 GB as a table is shown with much less."""
        runs, rows, names = 40, 250_000, [f'v{i}' for i in range(20)]
        path = write_execution(self.folder, None)
        steps, values = np.repeat(np.arange(50), rows // 50), np.arange(rows, dtype=float)
        columns = {'scenario': pa.array(['A'] * rows), 'step': pa.array(steps),
                   'agent_name': pa.array([f'Firm_{i}' for i in range(rows // 50)] * 50),
                   **{name: pa.array(values) for name in names}}
        writer = None
        for run in range(runs):
            part = pa.table({**columns, 'run': pa.array(np.full(rows, run))})
            writer = writer or pq.ParquetWriter(path, part.schema)
            writer.write_table(part)
        writer.close()
        metadata = path.parent.parent / 'metadata.json'
        data = json.loads(metadata.read_text(encoding='utf-8'))
        data['observers'][0]['vars'] = names
        metadata.write_text(json.dumps(data), encoding='utf-8')
        code = f'''
import sys
from ecosim_studio.projects import Workspace
from ecosim_studio.results import Executions
def highest():
    return next(int(l.split()[1]) for l in open('/proc/self/status') if l.startswith('VmHWM')) / 1024
e, a, before = Executions(Workspace(sys.argv[1])), ('P', '{EXECUTION}', 'Firm_obs1'), highest()
e.summary(*a[:2]); e.series(*a); e.compare(*a); e.distribution(*a, 'v0'); e.csv(*a)
for part in zip(range(20), e.raw_csv(*a)): pass
print(highest() - before)
'''
        done = subprocess.run([sys.executable, '-c', code, str(self.folder)], cwd=HERE, text=True,
                              capture_output=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertLess(float(done.stdout.split()[-1]), 1000)  # megabytes


if __name__ == '__main__':
    unittest.main()
