"""Run a model and read its results in a notebook.

    from ecosim_studio.notebook import Model
    model = Model()
    execution = model.run()           # all scenarios
    execution.plot('Whole_Economy')

A run is the same as one of the Execution tab: same checks, a separate process, and results that the
tabs Execution and Dashboard show too. In a notebook of the Notebook tab, ``Model()`` is the project
of the notebook. Elsewhere, give its folder: ``Model('path/to/workspace/projects/MyModel')``.
"""
import os
import time
from pathlib import Path

import pyarrow.parquet as pq

from .project import ProjectError
from .projects import StudioError, Workspace
from .results import KEYS, Executions, start_checked

MAX_PLOTS = 12


def _place(folder):
    """(workspace folder, project name)"""
    if folder is None and os.environ.get('ECOSIMSTUDIO_PROJECT'):
        return os.environ['ECOSIMSTUDIO_WORKSPACE'], os.environ['ECOSIMSTUDIO_PROJECT']
    start = Path(folder or '.').resolve()
    for path in (start, *start.parents):
        if path.parent.name == 'projects' and (path.parent.parent / 'executions').is_dir():
            return path.parent.parent, path.name
    raise StudioError(f'{start} is not in a project of an EcoSimStudio workspace')


class Model:
    """A project of EcoSimStudio."""

    def __init__(self, folder=None):
        workspace, name = _place(folder)
        self._workspace = Workspace(workspace)
        self._project = self._workspace.project(name)
        self._executions = Executions(self._workspace)
        self.name, self.folder = name, Path(self._project.path)

    def __repr__(self):
        return f'Model({self.name!r})'

    def scenarios(self, file='scenarios.json'):
        """{scenario: {'runs': ..., 'periods': ...}} of a scenarios file."""
        found = self._project.read_scenarios(file)['data']['scenarios']
        return {name: {'runs': s.get('scenario_parameters', {}).get('no_of_runs', 1),
                       'periods': s.get('scenario_parameters', {}).get('no_of_steps')} for name, s in found.items()}

    def run(self, scenario=None, runs=None, periods=None, seed=42, label='Notebook',
            model_file='model.json', scenarios_file='scenarios.json'):
        """Run all scenarios, or one, and wait. ``runs`` and ``periods`` replace those of the file.

        Interrupting the cell stops the run."""
        if scenario is not None and scenario not in self.scenarios(scenarios_file):
            raise ValueError(f'There is no scenario {scenario}. Scenarios: '
                             f'{", ".join(self.scenarios(scenarios_file))}')
        for name, number in (('runs', runs), ('periods', periods)):
            if number is not None and (isinstance(number, bool) or not isinstance(number, int) or number < 1):
                raise ValueError(f'{name} must be a whole number above 0')
        try:
            exec_id = start_checked(self._executions, self._project, model_file, scenarios_file, seed, label,
                                    scenario=scenario, runs=runs, periods=periods)
        except ProjectError as error:
            reasons = [f['message'] for f in error.findings][:5]
            raise RuntimeError('\n- '.join([str(error), *reasons])) from None
        try:
            while (status := self._executions.status(self.name, exec_id))['state'] in ('starting', 'running'):
                print(f'\rExecution {exec_id}: {status["progress"]:.0%}', end='', flush=True)
                time.sleep(0.3)
        except KeyboardInterrupt:
            try:
                self._executions.cancel(self.name, exec_id)
            except StudioError:
                pass  # it ended in the meantime
            print(f'\rExecution {exec_id}: stopped')
            raise
        print(f'\rExecution {exec_id}: {status["state"]}')
        if status['state'] != 'done':
            raise RuntimeError('\n'.join([status.get('error') or 'The run was not completed', *status['log'][-15:]]))
        return Execution(self._executions, self.name, exec_id)

    def executions(self):
        """Ids of the executions with results, the newest first."""
        return [e['id'] for e in self._executions.list(self.name) if e['has_results']]

    def open(self, exec_id=None):
        """An earlier execution; without ``exec_id`` the newest."""
        found = self.executions()
        if not found:
            raise StudioError('This project has no execution with results')
        return Execution(self._executions, self.name, exec_id or found[0])


class Execution:
    """The results of a run."""

    def __init__(self, executions, project, exec_id):
        self._executions, self._project, self.id = executions, project, exec_id
        self._observers = {o['name']: o for o in executions.metadata(project, exec_id)['observers']}

    def __repr__(self):
        return f'Execution({self.id!r}, {", ".join(self._observers)})'

    def observers(self):
        """{economic agent or space: [observed variables]}"""
        return {name: list(o['vars']) for name, o in self._observers.items()}

    def _observer(self, name):
        if name not in self._observers:
            raise ValueError(f'There are no results of {name}. Results: {", ".join(self._observers)}')
        return self._observers[name]

    def data(self, name, variables=None):
        """All values, one row for each agent, period and run. Can be large: choose variables."""
        observer = self._observer(name)
        columns = None
        if variables is not None:
            present = pq.read_schema(observer['file']).names
            columns = [c for c in dict.fromkeys([*KEYS, observer.get('id_column'), *variables]) if c in present]
        return pq.read_table(observer['file'], columns=columns).to_pandas()

    def series(self, name, variables=None, stat='mean'):
        """One row for each scenario, run and period. ``stat`` summarizes the agents: mean, sum,
        median, std, min or max. It reads the file in parts, whatever its size."""
        observer = self._observer(name)
        return self._executions.aggregate(observer, stat, list(variables or observer['vars'])).reset_index(drop=True)

    def plot(self, name, variables=None, stat='mean', first_period=0):
        """One chart for each variable: mean of the runs, and the range from the 10th to the 90th percentile."""
        import matplotlib.pyplot as plt
        variables = list(variables or self._observer(name)['vars'][:MAX_PLOTS])
        table = self.series(name, variables, stat)
        table = table[table['step'] - table['step'].min() >= first_period]
        rows = -(-len(variables) // 3)
        figure, axes = plt.subplots(rows, min(3, len(variables)), figsize=(4.6 * min(3, len(variables)), 2.9 * rows),
                                    squeeze=False, layout='constrained')
        for axis, variable in zip(axes.flat, variables):
            for color, (scenario, part) in zip(COLORS * 5, table.groupby('scenario', sort=False)):
                runs = part.pivot(index='step', columns='run', values=variable)
                if runs.shape[1] > 1:
                    axis.fill_between(runs.index, runs.quantile(0.1, axis=1), runs.quantile(0.9, axis=1),
                                      color=color, alpha=0.18, linewidth=0)
                axis.plot(runs.index, runs.mean(axis=1), color=color, linewidth=1.6, label=scenario)
            axis.set_title(variable, loc='left', fontsize=10)
            axis.grid(axis='y', color='#e7e7e7', linewidth=0.8)
            axis.spines[['top', 'right', 'left']].set_visible(False)
            axis.tick_params(length=0, labelsize=8)
        for axis in axes.flat[len(variables):]:
            axis.set_visible(False)
        handles, labels = axes.flat[0].get_legend_handles_labels()
        if len(labels) > 1:
            figure.legend(handles, labels, loc='outside upper left', ncols=min(4, len(labels)), frameon=False)
        plt.close(figure)  # the notebook shows the figure that is returned, and not a second time
        return figure


COLORS = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647']
