"""Executions (start, status, cancel) and the dashboard data from parquet files.

The aggregations follow Kaldor_Schumpeter_corrigido.ipynb: agent variables
are summarized across agents per scenario/run/step (mean by default, or
sum, median, std, min, max), space variables are one row per
scenario/run/step, replicas are kept apart and summarized across runs only
after the per-run aggregation, and distributions are taken across agents
at one step.

The files can be much larger than the memory. They are read block by block
(row groups of the parquet file), with the needed columns only, and only
aggregated tables are kept.
"""
import datetime as dt
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .projects import StudioError

KEYS = ['scenario', 'run', 'step']
# Pseudo-observer: the observed variables of every space observer together,
# named '<space>.<variable>' (one row per scenario/run/step).
ALL_SPACES = '__spaces__'
STATS = ('mean', 'sum', 'median', 'std', 'min', 'max')
PROGRESS_RE = re.compile(r'Scenario: (\S+) Run nr\.: (\d+):\s+(\d+)%')
CACHE_BYTES = 500_000_000  # aggregated tables kept in memory
CSV_ROWS = 50_000  # rows of a raw CSV file written at a time
ROUNDING = 1e-9  # differences below this share of the value (or of 1) are errors of rounding
# 97.5% points of the t distribution for 1 to 30 degrees of freedom
T_VALUES = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160,
            2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056,
            2.052, 2.048, 2.045, 2.042)
APP_DIR = Path(__file__).resolve().parent.parent


def _clean(values):
    """List of floats with NaN/inf as None (valid JSON)."""
    out = []
    for v in values:
        try:
            f = float(v)
        except (TypeError, ValueError):
            out.append(None)
            continue
        out.append(f if math.isfinite(f) else None)
    return out


def framework(metadata):
    """Name of the framework that produced an execution (EcoSimpy up to 0.0.5)."""
    return next((name for name in ('ABMEcoSim', 'EcoSimpy') if name in metadata), None)


SECRET_RE = re.compile(r'KEY|TOKEN|SECRET|PASSW|CREDENTIAL|AUTH|ANTHROPIC|CLAUDE', re.IGNORECASE)


def clean_environment(**more):
    """Environment for generated code: without anything that looks like a key.

    One thread for linear algebra: NumPy otherwise reserves memory for every processor core,
    which can exceed the memory limit before the model starts.
    """
    return {'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1',
            **{k: v for k, v in os.environ.items() if not SECRET_RE.search(k)}, **more}


def _is_running(status):
    """Is the process alive that another program started?"""
    if status.get('state') == 'starting':  # its number is not written yet
        age = dt.datetime.now() - dt.datetime.fromisoformat(status['created'])
        return age.total_seconds() < 15
    if status.get('state') != 'running' or not status.get('pid'):
        return False
    if os.name == 'nt':
        return False
    try:
        os.kill(status['pid'], 0)
        command = Path(f'/proc/{status["pid"]}/cmdline')
        # the number may belong to another program by now
        return not command.exists() or b'ecosim_studio.runner' in command.read_bytes()
    except OSError:
        return False


def read_metadata(path):
    """metadata.json of an execution, with the present places of its files."""
    metadata = json.loads(path.read_text(encoding='utf-8'))
    for observer in metadata['observers']:
        # the path is absolute: after the workspace is moved or renamed, the
        # file is still in the runs/ folder of its execution
        moved = path.parent / 'runs' / re.split(r'[\\/]', observer['file'])[-1]
        if not Path(observer['file']).is_file() and moved.is_file():
            observer['file'] = str(moved)
    return metadata


class Executions:
    """Start and follow simulation subprocesses of the workspace."""

    def __init__(self, workspace):
        self.workspace = workspace
        self.processes = {}
        self.started = set()  # by this program; the others are known by their process number
        self.lock = threading.Lock()
        self._cache = OrderedDict()
        # one request at a time reads files: equal requests then find the result in the
        # cache, and the memory needed does not grow with the number of requests
        self._reading = threading.RLock()

    # ------------------------------------------------------------------
    # execution lifecycle
    # ------------------------------------------------------------------

    def start(self, project, model_file, scenarios_file, seed=42, label='', options=None):
        """Start a run. ``options``: further arguments of the runner, e.g. {'periods': 20}."""
        # relative paths inside the project: models/ and scenarios/ or any other folder
        model_file = project.resolve('models', model_file)
        scenarios_file = project.resolve('scenarios', scenarios_file)
        project.file_path('models', model_file)
        project.file_path('scenarios', scenarios_file)
        exec_id = dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        exec_dir = self.workspace.executions_of(project.name) / exec_id
        exec_dir.mkdir(parents=True)
        (exec_dir / 'status.json').write_text(json.dumps({
            'state': 'starting', 'label': label, 'project': project.name,
            'model_file': model_file, 'scenarios_file': scenarios_file,
            'seed': int(seed), 'created': dt.datetime.now().isoformat()}, indent=2),
            encoding='utf-8')
        log = open(exec_dir / 'log.txt', 'w', encoding='utf-8')
        env = clean_environment(PYTHONUNBUFFERED='1', PYTHONDONTWRITEBYTECODE='1')
        process = subprocess.Popen(
            [sys.executable, '-m', 'ecosim_studio.runner', '--project', str(project.path),
             '--exec-dir', str(exec_dir), '--model', model_file,
             '--scenarios', scenarios_file, '--seed', str(int(seed)),
             *(text for name, value in (options or {}).items() if value is not None
               for text in (f'--{name.replace("_", "-")}', str(value)))],
            cwd=str(APP_DIR), stdout=log, stderr=subprocess.STDOUT, env=env)
        with self.lock:
            self.processes[(project.name, exec_id)] = (process, log)
            self.started.add((project.name, exec_id))
        return exec_id

    def _dir(self, project_name, exec_id):
        if not re.match(r'^\d{8}_\d{6}_\d{6}$', exec_id or ''):
            raise StudioError('Invalid execution')
        path = self.workspace.executions_of(project_name) / exec_id
        if not path.is_dir():
            raise StudioError('Execution not found')
        return path

    def _poll(self, project_name, exec_id):
        """Close finished processes; True while the process is alive."""
        with self.lock:
            entry = self.processes.get((project_name, exec_id))
            if entry is None:
                return False
            process, log = entry
            if process.poll() is None:
                return True
            log.close()
            del self.processes[(project_name, exec_id)]
            return False

    def status(self, project_name, exec_id, log_lines=40):
        path = self._dir(project_name, exec_id)
        status = json.loads((path / 'status.json').read_text(encoding='utf-8'))
        alive = self._poll(project_name, exec_id) or (
            (project_name, exec_id) not in self.started and _is_running(status))
        if status.get('state') in ('starting', 'running') and not alive:
            status.update(state='error', error=status.get('error')
                          or 'The process ended before the run was complete (interrupted?)')
        status['id'] = exec_id
        log_text = (path / 'log.txt').read_text(encoding='utf-8', errors='replace') \
            if (path / 'log.txt').is_file() else ''
        status['progress'] = self._progress(log_text, status)
        lines = [line for line in re.split(r'[\r\n]+', log_text) if line.strip()]
        compact = []
        for line in lines:  # keep only the last tqdm refresh of each run
            if compact and PROGRESS_RE.search(line) and PROGRESS_RE.search(compact[-1]) \
                    and PROGRESS_RE.search(line).group(1, 2) == PROGRESS_RE.search(compact[-1]).group(1, 2):
                compact[-1] = line
            else:
                compact.append(line)
        status['log'] = compact[-log_lines:]
        status['has_results'] = (path / 'metadata.json').is_file()
        return status

    @staticmethod
    def _progress(log_text, status):
        if status.get('state') == 'done':
            return 1.0
        total = status.get('total_runs') or 0
        runs = {}
        for match in PROGRESS_RE.finditer(log_text):
            runs[match.group(1, 2)] = int(match.group(3))
        if not total or not runs:
            return 0.0
        done = sum(1 for p in runs.values() if p >= 100)
        current = [p for p in runs.values() if p < 100]
        return min(1.0, (done + (current[-1] / 100 if current else 0)) / total)

    def list(self, project_name):
        folder = self.workspace.executions_of(project_name)
        items = []
        for path in sorted(folder.iterdir(), reverse=True):
            if path.is_dir() and (path / 'status.json').is_file():
                try:
                    status = self.status(project_name, path.name, log_lines=0)
                except (StudioError, json.JSONDecodeError):
                    continue
                status.pop('log', None)
                status.pop('traceback', None)
                items.append(status)
        return items

    def running(self, project_name):
        """Ids of the executions of a project whose process is still alive."""
        with self.lock:
            keys = [key for key in self.processes if key[0] == project_name]
        return [key[1] for key in keys if self._poll(*key)]

    def cancel(self, project_name, exec_id):
        self._dir(project_name, exec_id)
        with self.lock:
            entry = self.processes.get((project_name, exec_id))
        status = self.status(project_name, exec_id, log_lines=0)
        while entry is None and status['state'] == 'starting':
            time.sleep(0.1)  # started by another program, which will soon write its number
            status = self.status(project_name, exec_id, log_lines=0)
        if entry is not None:
            entry[0].terminate()
            try:
                entry[0].wait(timeout=5)
            except subprocess.TimeoutExpired:
                entry[0].kill()
        elif status['state'] == 'running' and status.get('pid'):
            os.kill(status['pid'], signal.SIGTERM)  # started by another program (Claude Code)
        else:
            raise StudioError('The execution is not running')
        self._poll(project_name, exec_id)
        path = self._dir(project_name, exec_id)
        status = json.loads((path / 'status.json').read_text(encoding='utf-8'))
        status.update(state='cancelled', finished=dt.datetime.now().isoformat())
        (path / 'status.json').write_text(json.dumps(status, indent=2), encoding='utf-8')

    def delete(self, project_name, exec_id):
        path = self._dir(project_name, exec_id)
        if self._poll(project_name, exec_id):
            # the runner writes the final state just before its process exits
            state = json.loads((path / 'status.json').read_text(encoding='utf-8')).get('state')
            with self.lock:
                entry = self.processes.get((project_name, exec_id))
            if entry and state not in ('starting', 'running'):
                try:
                    entry[0].wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
            if self._poll(project_name, exec_id):
                raise StudioError('Cancel the execution before deleting it')
        shutil.rmtree(path)

    def label(self, project_name, exec_id, label):
        path = self._dir(project_name, exec_id)
        status = json.loads((path / 'status.json').read_text(encoding='utf-8'))
        status['label'] = str(label)[:120]
        (path / 'status.json').write_text(json.dumps(status, indent=2), encoding='utf-8')

    # ------------------------------------------------------------------
    # results
    # ------------------------------------------------------------------

    def metadata(self, project_name, exec_id):
        path = self._dir(project_name, exec_id) / 'metadata.json'
        if not path.is_file():
            raise StudioError('This execution has no results yet')
        return read_metadata(path)

    def _observer(self, project_name, exec_id, observer_name):
        for observer in self.metadata(project_name, exec_id)['observers']:
            if observer['name'] == observer_name:
                return observer
        raise StudioError(f'Observer {observer_name} not found')

    @staticmethod
    def _file(observer):
        path = Path(observer['file'])
        if not path.is_file():
            raise StudioError(f'A file with results is missing: {path.name}')
        return path

    def _cached(self, key):
        with self.lock:
            if key in self._cache:
                self._cache.move_to_end(key)
            return self._cache.get(key)

    def _keep(self, key, value):
        def size(item):
            return int(item.memory_usage(deep=True).sum()) if isinstance(item, pd.DataFrame) else 0
        with self.lock:
            self._cache[key] = value
            self._cache.move_to_end(key)
            total = sum(size(item) for item in self._cache.values())
            while total > CACHE_BYTES and len(self._cache) > 1:
                total -= size(self._cache.popitem(last=False)[1])

    def _contents(self, observer):
        """What a file holds: number of rows and entities, names of the numeric variables and, for
        each (scenario, run), its rows, its first and last step and the blocks with its rows."""
        path = self._file(observer)
        key = (str(path), path.stat().st_mtime, 'contents')
        with self._reading:
            found = self._cached(key)
            if found is None:
                found = self.read_contents(path, observer)
                self._keep(key, found)
        return found

    @staticmethod
    def read_contents(path, observer):
        runs, entities = {}, set()
        with pq.ParquetFile(path) as file:
            schema, details = file.schema_arrow, file.metadata
            id_column = observer['id_column'] if observer['id_column'] in schema.names else None
            for block in range(file.num_row_groups):
                table = file.read_row_group(block, columns=KEYS + ([id_column] if id_column else []))
                if id_column:
                    entities.update(pc.unique(table[id_column]).to_pylist())
                steps = table.group_by(['scenario', 'run']).aggregate(
                    [('step', 'min'), ('step', 'max'), ('step', 'count')])
                for row in steps.to_pylist():
                    run = runs.setdefault((row['scenario'], row['run']), {
                        'first': row['step_min'], 'last': row['step_max'], 'rows': 0, 'blocks': []})
                    run['first'] = min(run['first'], row['step_min'])
                    run['last'] = max(run['last'], row['step_max'])
                    run['rows'] += row['step_count']
                    run['blocks'].append(block)
            numeric = []
            for name in observer['vars']:
                if name not in schema.names:
                    continue
                kind = schema.field(name).type
                if pa.types.is_integer(kind) or pa.types.is_floating(kind):
                    numeric.append(name)
                elif pa.types.is_boolean(kind) and not any(
                        column.null_count for block in range(file.num_row_groups)
                        for column in [file.read_row_group(block, columns=[name]).column(0)]):
                    numeric.append(name)  # with gaps it would be a column of objects
            return {'rows': details.num_rows, 'runs': runs, 'numeric': numeric,
                    'entities': len(entities - {None})}

    def aggregate(self, observer, stat, variables):
        """One row per scenario/run/step: the statistic across agents, or the values of a space."""
        if observer['kind'] != 'agent':
            stat = 'mean'
        elif stat not in STATS:
            raise StudioError(f'Invalid statistic: {stat}')
        path = self._file(observer)
        key = (str(path), path.stat().st_mtime, stat)
        with self._reading:
            table = self._cached(key)
            missing = [v for v in variables if table is None or v not in table]
            if missing:
                new = self.read_aggregate(path, self._contents(observer)['runs'], stat, missing)
                table = new if table is None else pd.concat([table, new[missing]], axis=1)
                self._keep(key, table)
        return table[KEYS + variables]

    @staticmethod
    def read_aggregate(path, runs, stat, variables):
        """Each block is read once; a run is aggregated when its last block has been read."""
        parts, waiting = [], []
        with pq.ParquetFile(path) as file:
            if not runs:
                return file.schema_arrow.empty_table().select(KEYS + variables).to_pandas(ignore_metadata=True)
            for block in range(file.num_row_groups):
                waiting.append(file.read_row_group(block, columns=KEYS + variables)
                               .to_pandas(ignore_metadata=True))
                complete = [key for key, run in runs.items() if run['blocks'][-1] == block]
                if not complete:
                    continue
                frame = pd.concat(waiting, ignore_index=True) if len(waiting) > 1 else waiting[0]
                waiting = []
                if any(run['blocks'][0] <= block < run['blocks'][-1] for run in runs.values()):
                    ready = pd.MultiIndex.from_frame(frame[['scenario', 'run']]).isin(complete)
                    waiting, frame = [frame[~ready]], frame[ready]
                parts.append(frame.groupby(KEYS, as_index=False)[variables].agg(stat))
        return pd.concat(parts).sort_values(KEYS, ignore_index=True)

    def summary(self, project_name, exec_id):
        meta = self.metadata(project_name, exec_id)
        status = self.status(project_name, exec_id, log_lines=0)
        observers = []
        for observer in meta['observers']:
            found = self._contents(observer)
            runs = found['runs']
            observers.append({
                'name': observer['name'], 'kind': observer['kind'],
                'entity': observer['entity'], 'id_column': observer['id_column'],
                'vars': found['numeric'], 'rows': found['rows'], 'entities': found['entities'],
                'scenarios': sorted({str(scenario) for scenario, _ in runs}),
                'runs': sorted({int(run) for _, run in runs}),
                'steps': [int(min(r['first'] for r in runs.values())),
                          int(max(r['last'] for r in runs.values()))] if runs else [0, 0],
            })
        spaces = [o for o in observers if o['kind'] == 'space']
        if len(spaces) > 1:
            observers.insert(0, {
                'name': ALL_SPACES, 'kind': 'spaces', 'entity': 'all spaces',
                'id_column': 'space_name',
                'vars': [f"{o['entity']}.{v}" for o in spaces for v in o['vars']],
                'rows': sum(o['rows'] for o in spaces),
                'entities': sum(o['entities'] for o in spaces),
                'scenarios': sorted({s for o in spaces for s in o['scenarios']}),
                'runs': sorted({r for o in spaces for r in o['runs']}),
                'steps': [min(o['steps'][0] for o in spaces),
                          max(o['steps'][1] for o in spaces)],
            })
        return {'id': exec_id, 'status': status, 'observers': observers,
                'agents': meta.get('agents', {}), 'model_file': meta.get('model_file'),
                'scenarios_file': meta.get('scenarios_file'), 'seed': meta.get('seed'),
                'framework': framework(meta)}

    def _spaces_frame(self, project_name, exec_id):
        """All space observers merged: KEYS + '<space>.<variable>' columns."""
        merged = None
        for observer in self.metadata(project_name, exec_id)['observers']:
            if observer['kind'] != 'space':
                continue
            names = self._contents(observer)['numeric']
            if not names:
                continue
            data = self.aggregate(observer, 'mean', names).rename(
                columns={v: f"{observer['entity']}.{v}" for v in names})
            merged = data if merged is None else merged.merge(data, on=KEYS, how='outer')
        if merged is None:
            raise StudioError('This execution has no space observers')
        return merged.sort_values(KEYS, ignore_index=True)

    def _values(self, project_name, exec_id, observer_name, stat, variables=None):
        """(observer, aggregated table, its variables) of an observer or of all spaces.

        ``variables``: the wanted ones (all numeric variables without them); unknown ones are left out.
        """
        if observer_name == ALL_SPACES:
            observer, frame = {'kind': 'spaces'}, self._spaces_frame(project_name, exec_id)
            available = [c for c in frame.columns if c not in KEYS]
        else:
            observer = self._observer(project_name, exec_id, observer_name)
            available = self._contents(observer)['numeric']
        variables = list(dict.fromkeys(v for v in (variables or available) if v in available))
        if observer['kind'] == 'spaces':
            return observer, frame[KEYS + variables], variables
        return observer, self.aggregate(observer, stat, variables), variables

    def compare(self, project_name, exec_id, observer_name, stat='mean', variables=None, base=None,
                first=None, last=None):
        """Each scenario against a base scenario, by the average of each run over the chosen periods.

        Run n of every scenario draws the same random numbers, so runs with the same number are
        compared with each other. The interval holds the true difference in 95 of 100 cases.
        """
        _, frame, variables = self._values(project_name, exec_id, observer_name, stat, variables)
        scenarios = [str(s) for s in dict.fromkeys(self.metadata(project_name, exec_id)['scenarios']['scenarios'])
                     if str(s) in set(frame['scenario'].astype(str))]
        if not scenarios:
            raise StudioError('There are no results for these periods')
        base = base or scenarios[0]
        if base not in scenarios:
            raise StudioError(f'There is no scenario {base} in this execution')
        first = int(frame['step'].min()) if first in (None, '') else int(first)
        last = int(frame['step'].max()) if last in (None, '') else int(last)
        frame = frame[frame['step'].between(first, last)]
        if frame.empty or not variables:
            raise StudioError('There are no results for these periods')
        data = frame.assign(scenario=frame['scenario'].astype(str)).replace([np.inf, -np.inf], np.nan)
        by_run = data.groupby(['scenario', 'run'])[variables].mean()
        rows = []
        for variable in variables:
            table = by_run[variable].unstack('scenario')
            for scenario in scenarios:
                values = table[scenario].dropna()
                row = {'variable': variable, 'scenario': scenario, 'runs': len(values),
                       'mean': values.mean(), 'std': values.std()}
                if scenario != base:
                    gaps = (table[scenario] - table[base]).dropna()
                    # sums of the same numbers in another order differ in the last digits
                    gaps[gaps.abs() <= ROUNDING * table[base].abs().clip(lower=1).reindex(gaps.index)] = 0.0
                    middle, count = gaps.mean(), len(gaps)
                    half = (T_VALUES[min(count - 1, 30) - 1] * gaps.std() / math.sqrt(count)
                            if count > 1 else math.nan)
                    reference = table[base].reindex(gaps.index).mean()
                    row.update(difference=middle, low=middle - half, high=middle + half,
                               percent=100 * middle / abs(reference) if reference else math.nan,
                               clear=bool(abs(middle) > half) if count > 1 else None)
                rows.append({k: _clean([v])[0] if isinstance(v, float) else v for k, v in row.items()})
        return {'base': base, 'scenarios': scenarios, 'first': first, 'last': last, 'stat': stat, 'rows': rows}

    def comparison_csv(self, *args):
        found = self.compare(*args)
        columns = ['variable', 'scenario', 'runs', 'mean', 'std', 'difference', 'low', 'high', 'percent', 'clear']
        return pd.DataFrame(found['rows']).reindex(columns=columns).to_csv(index=False)

    def series(self, project_name, exec_id, observer_name, stat='mean',
               variables=None, scenario=None, replicas=True):
        """Values by period. ``replicas=False``: only mean and deviation across runs, which is much less."""
        observer, data, variables = self._values(project_name, exec_id, observer_name, stat, variables)
        if scenario:
            data = data[data['scenario'].astype(str) == scenario]
        if data.empty or not variables:
            return {'observer': observer_name, 'stat': stat, 'scenarios': {}}
        result = {}
        for scenario_name, scenario_data in data.groupby('scenario'):
            steps = sorted(int(s) for s in scenario_data['step'].unique())
            runs = {}
            for run, run_data in scenario_data.groupby('run') if replicas else ():
                run_data = run_data.set_index('step').reindex(steps)
                runs[str(int(run))] = {v: _clean(run_data[v].tolist()) for v in variables}
            across = scenario_data.groupby('step')[variables]
            mean = across.mean().reindex(steps)
            std = across.std().reindex(steps)
            result[str(scenario_name)] = {
                'steps': steps, 'runs': runs,
                'mean': {v: _clean(mean[v].tolist()) for v in variables},
                'std': {v: _clean(std[v].tolist()) for v in variables},
            }
        return {'observer': observer_name, 'kind': observer['kind'], 'stat': stat,
                'variables': variables, 'scenarios': result}

    def distribution(self, project_name, exec_id, observer_name, variable,
                     step=None, scenario=None, run=None, bins=25):
        observer = self._observer(project_name, exec_id, observer_name)
        if observer['kind'] != 'agent':
            raise StudioError('Distributions are available only for agent observers')
        path = self._file(observer)
        runs = {key: found for key, found in self._contents(observer)['runs'].items()
                if (not scenario or str(key[0]) == scenario)
                and (run in (None, '', 'all') or key[1] == int(run))}
        with self._reading, pq.ParquetFile(path) as file:
            if variable not in file.schema_arrow.names:
                raise StudioError(f'Variable {variable} was not observed')
            if not runs:
                raise StudioError('There are no data for this filter')
            steps = [int(min(r['first'] for r in runs.values())), int(max(r['last'] for r in runs.values()))]
            step = steps[1] if step in (None, '', 'last') else int(step)
            parts = []
            for block in sorted({b for r in runs.values() for b in r['blocks']}):
                table = file.read_row_group(block, columns=list(dict.fromkeys([*KEYS, variable])))
                frame = table.filter(pc.equal(table['step'], step)).to_pandas(ignore_metadata=True)
                chosen = pd.MultiIndex.from_frame(frame[['scenario', 'run']]).isin(list(runs))
                parts.append(frame.loc[chosen, variable].to_numpy(dtype=float))
        values = np.concatenate(parts)
        values = values[np.isfinite(values)]
        if values.size == 0:
            raise StudioError(f'No finite values for {variable} at period {step}')
        counts, edges = np.histogram(values, bins=max(1, min(int(bins), 100)))
        positive = values[values > 0]
        sorted_values = np.sort(values)
        n = values.size
        gini = None
        if positive.size == n and values.sum() > 0:
            index = np.arange(1, n + 1)
            gini = float((2 * index - n - 1).dot(sorted_values) / (n * sorted_values.sum()))
        total = values.sum()
        return {
            'variable': variable, 'step': step, 'n': int(n),
            'counts': counts.tolist(), 'edges': _clean(edges.tolist()),
            'mean': float(values.mean()), 'median': float(np.median(values)),
            'std': float(values.std(ddof=1)) if n > 1 else 0.0,
            'min': float(values.min()), 'max': float(values.max()),
            'top_share': float(values.max() / total) if total > 0 and positive.size == n else None,
            'gini': gini,
            'steps': steps,
        }

    def csv(self, project_name, exec_id, observer_name, stat='mean'):
        """The aggregated table of an observer, or the values of all spaces."""
        return self._values(project_name, exec_id, observer_name, stat)[1].to_csv(index=False)

    def raw_csv(self, project_name, exec_id, observer_name):
        """Every row of an observer, as a series of texts: the whole file may not fit in the memory."""
        if observer_name == ALL_SPACES:
            return iter([self.csv(project_name, exec_id, observer_name)])
        path = self._file(self._observer(project_name, exec_id, observer_name))

        def texts():
            with pq.ParquetFile(path) as file:
                yield file.schema_arrow.empty_table().to_pandas().to_csv(index=False)
                for batch in file.iter_batches(batch_size=CSV_ROWS):
                    yield batch.to_pandas().to_csv(index=False, header=False)
        return texts()


def start_checked(executions, project, model_file='model.json', scenarios_file='scenarios.json', seed=42,
                  label='', **options):
    """Start a run that the user asked for, or raise the reason why it cannot run."""
    from . import migrate
    from .project import is_spec_project
    problem = migrate.run_problem(project.path)
    if problem:
        raise StudioError(problem)
    if is_spec_project(project.path):  # generated code: checked, permitted and limited
        from .tools import MEMORY_GB, Toolbox
        Toolbox(project.path).run_obstacles()
        options['memory_limit'] = MEMORY_GB
    return executions.start(project, model_file, scenarios_file, seed, label, options)
