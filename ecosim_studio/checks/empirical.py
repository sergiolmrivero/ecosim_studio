"""Stylized facts (EM-01 to EM-09), as in section 5.2 of Caiani et al. (2016).

The series come from the ``indicators`` of the specification and the files of a
finished run. Cycles are separated for each run, then the results are averaged.
"""
import numpy as np

from ..generate import ECONOMY
from ..project import finding
from . import runs

SMOOTHING = {'year': 6.25, 'quarter': 1600.0, 'month': 129600.0}  # Hodrick-Prescott filter
MIN_PERIODS, LAGS = 100, 4
LOGS = ('output', 'consumption', 'investment', 'unemployment', 'bank_leverage')
AGREES, DIFFERS, FEW, UNDEFINED = 'agrees', 'does not agree', 'too few data', 'not defined'


def cycle(values, smoothing):
    """Deviation from the trend of the Hodrick-Prescott filter."""
    size = len(values)
    second = np.diff(np.eye(size), 2, axis=0)
    trend = np.linalg.solve(np.eye(size) + smoothing * second.T @ second, values)
    return values - trend


def correlation(a, b):
    if min(np.std(a), np.std(b)) <= 1e-12 * max(1.0, np.abs(a).max(), np.abs(b).max()):
        return np.nan
    return float(np.corrcoef(a, b)[0, 1])


def cross(y, x, lag):
    """Correlation of y in a period with x ``lag`` periods later."""
    size = len(y) - abs(lag)
    return correlation(y[:size], x[lag:]) if lag >= 0 else correlation(y[-lag:], x[:size])


def _over_runs(values):
    values = [v for v in values if np.isfinite(v)]
    return float(np.mean(values)) if values else np.nan


class Series:
    """The indicators of one scenario, for each run."""

    def __init__(self, spec, data, scenario, burn_in):
        self.defined = {i['id']: i for i in spec.data.get('indicators', [])}
        self.frames = {}
        for owner, frame in runs._owners(spec, data):
            self.frames[owner] = frame[(frame['scenario'] == scenario) & (frame['step'] >= burn_in)]
        self.spec, self.scenario = spec, scenario
        self.smoothing = SMOOTHING.get(spec.data['metadata']['period']['unit'], 1600.0)
        if 'unemployment' not in self.defined:
            found = runs.unemployment(spec, data)
            if found:
                table = found[1]
                table = table[(table['scenario'] == scenario) & (table['step'] >= burn_in)]
                self.defined['unemployment'] = {'id': 'unemployment', 'table': table}
        some = next(iter(self.frames.values()))
        self.runs = sorted(some['run'].unique())
        self.periods = int(some['step'].nunique())
        self._cycles = {}

    def _parts(self, variable):
        """(table, column) for each agent type that has the variable."""
        owner, name = variable.split('.')
        return [(self.frames[m], name) for m in (self.spec.members(owner) or [owner])
                if m in self.frames and name in self.frames[m].columns]

    def not_recorded(self, name):
        """Variables of an indicator that the results do not have, e.g. those of an older run."""
        entry = self.defined[name]
        return [v for v in [*entry.get('variables', []), *entry.get('divided_by', [])] if not self._parts(v)]

    def _sum(self, variables, statistic):
        total = 0.0
        for variable in variables:
            for frame, name in self._parts(variable):
                total = total + getattr(frame.groupby(['run', 'step'])[name], statistic)()
        return total

    def level(self, name, run):
        """Values of an indicator in the periods of a run."""
        entry = self.defined[name]
        if 'table' in entry:
            table = entry['table']
            return table[table['run'] == run].sort_values('step')['rate'].to_numpy(float)
        if 'made' not in entry:
            made = self._sum(entry['variables'], entry.get('statistic', 'sum'))
            if entry.get('divided_by'):
                made = made / self._sum(entry['divided_by'], entry.get('statistic', 'sum'))
            entry = self.defined[name] = {**entry, 'made': made}
        values = entry['made'].loc[run].to_numpy(float)
        if entry.get('growth'):
            return np.concatenate([[np.nan], values[1:] / values[:-1] - 1])
        return values

    def cycle(self, name, run, change=False):
        """Cyclical part, or None if it cannot be calculated. Growth starts one period later."""
        key = name, run, change
        if key not in self._cycles:
            values = self.level(name, run)
            if change:
                values = np.concatenate([[np.nan], np.diff(values)])
            start = 1 if len(values) and np.isnan(values[0]) else 0
            values, result = values[start:], None
            if np.isfinite(values).all() and (name not in LOGS or (values > 0).all()):
                part = cycle(np.log(values) if name in LOGS else values, self.smoothing)
                result = np.concatenate([[np.nan] * start, part])
            self._cycles[key] = result
        return self._cycles[key]

    def pair(self, name, run, change=False):
        """Cycles of output and of another series, over the same periods."""
        y, x = self.cycle('output', run), self.cycle(name, run, change)
        if y is None or x is None:
            return None
        known = np.isfinite(y) & np.isfinite(x)
        return y[known], x[known]

    def volatility(self, name):
        """Standard deviation of the cycle, relative to output."""
        pairs = [self.pair(name, r) for r in self.runs]
        return _over_runs([np.std(x) / np.std(y) for y, x in filter(None, pairs) if np.std(y) > 0])

    def persistence(self, name):
        cycles = [self.cycle(name, r) for r in self.runs]
        return _over_runs([cross(c, c, 1) for c in cycles if c is not None])

    def comovement(self, name, change=False):
        """(largest correlation in size, its lag); a positive lag follows output."""
        pairs = [p for p in (self.pair(name, r, change) for r in self.runs) if p]
        found = {lag: _over_runs([cross(y, x, lag) for y, x in pairs]) for lag in range(-LAGS, LAGS + 1)}
        found = {lag: v for lag, v in found.items() if np.isfinite(v)}
        if not found:
            return np.nan, 0
        lag = max(found, key=lambda k: abs(found[k]))
        return found[lag], lag

    def shape(self, values):
        """(skewness, excess kurtosis)."""
        values = values[np.isfinite(values)]
        spread = np.std(values) if len(values) > 3 else 0
        if not spread > 1e-12 * max(1.0, np.abs(values).max() if len(values) else 1):
            return np.nan, np.nan
        z = (values - values.mean()) / spread
        return float((z ** 3).mean()), float((z ** 4).mean() - 3)

    def tables(self, name):
        """For each run and agent type: values with one row per firm and one column per period."""
        for variable in self.defined[name]['variables']:
            for frame, column in self._parts(variable):
                for run in self.runs:
                    yield frame[frame['run'] == run].pivot(
                        index='agent_name', columns='step', values=column).to_numpy(float)


def _wanted(spec):
    """{(kind, entity): variables} that the indicators and the unemployment rate need."""
    wanted = {}
    for owner, key in [*((a['id'], ('agent', a['class_name'])) for a in spec.data['agents']),
                       ('model', ('space', ECONOMY)),
                       *((m['id'], ('space', m['space_name'])) for m in spec.data['markets'])]:
        owners = {owner, spec.agents.get(owner, {}).get('base')}
        names = {'unemployment_rate', *(name for i in spec.data.get('indicators', [])
                                        for v in [*i['variables'], *i.get('divided_by', [])]
                                        for place, name in [v.split('.')] if place in owners)}
        names &= {v['code_name'] for v in spec.variables_of(owner)}
        if owner in spec.markets:
            names |= {'traded_quantity', 'unsold_supply'}
        if names:
            wanted[key] = names
    if not set(wanted) - {('space', ECONOMY)}:  # older runs do not have it; another table shows the periods
        wanted[key if key[1] != ECONOMY else ('agent', spec.data['agents'][-1]['class_name'])] = set()
    return wanted


def facts(exec_dir, spec, scenario=None, burn_in=None):
    """[{'code', 'fact', 'target', 'result', 'measured', 'verdict'}] of one scenario."""
    data, chosen = {}, None
    for s in spec.data['scenarios']:
        if s['id'] == scenario or scenario is None:
            data = runs.frames(exec_dir, wanted=_wanted(spec), scenario=s['id'])
            if (next(iter(data.values()))['scenario'] == s['id']).any():
                chosen = s
                break
    if chosen is None:
        from ..project import ProjectError
        raise ProjectError('BAD_INPUT', f'This run has no scenario {scenario}')
    burn_in = chosen.get('burn_in', 0) if burn_in is None else burn_in
    series = Series(spec, data, chosen['id'], burn_in)
    found = []

    def add(code, fact, target, needs, measure, passes, show='{:.2f}'.format):
        entry = {'code': code, 'fact': fact, 'target': target}
        missing = [n for n in needs if n not in series.defined]
        absent = [v for n in needs if n not in missing for v in series.not_recorded(n)]
        if missing:
            entry.update(verdict=UNDEFINED, result='indicators missing: ' + ', '.join(missing))
        elif absent:
            entry.update(verdict=UNDEFINED, result='not recorded in this run: ' + ', '.join(dict.fromkeys(absent)))
        elif series.periods < MIN_PERIODS:
            entry.update(verdict=FEW, result=f'{series.periods} periods after the first {burn_in}; '
                                             f'at least {MIN_PERIODS} are needed')
        else:
            values = measure()
            values = values if isinstance(values, tuple) else (values,)
            if not np.isfinite(values[0]):
                entry.update(verdict=FEW, result='cannot be calculated: the series does not vary, or '
                                                 'has values that are not positive')
            else:
                entry.update(verdict=AGREES if passes(values[0]) else DIFFERS,
                             result=show(*values), measured=float(values[0]))
        found.append(entry)

    for code, name, target, passes in (
            ('EM-01', 'consumption', 'below 1 (paper 0.80)', lambda v: v < 1),
            ('EM-02', 'investment', 'above 2 (paper 4.61)', lambda v: v > 2),
            ('EM-03', 'unemployment', 'above 2 (paper 8.22)', lambda v: v > 2)):
        add(code, f'Volatility of {name}, relative to output', target, ('output', name),
            lambda n=name: series.volatility(n), passes)
    for name in ('output', 'consumption', 'investment', 'unemployment'):
        add('EM-04', f'The cycle of {name} lasts: first autocorrelation', 'above 0.5', (name,),
            lambda n=name: series.persistence(n), lambda v: v > 0.5)

    def lagged(value, lag):
        if abs(lag) == 1:
            return f'{value:.2f}, one period after output' if lag > 0 else f'{value:.2f}, one period before output'
        return f'{value:.2f}, in the same period' if not lag else f'{value:.2f}, {lag} periods after output' \
            if lag > 0 else f'{value:.2f}, {-lag} periods before output'
    for code, name, title, up, change in (
            ('EM-05', 'investment', 'Investment', True, False),
            ('EM-05', 'consumption', 'Consumption', True, False),
            ('EM-05', 'unemployment', 'Unemployment', False, False),
            ('EM-06', 'inflation', 'Inflation', True, False),
            ('EM-06', 'markup', 'Markup', False, False),
            ('EM-07', 'inventories', 'Changes of inventories', True, True),
            ('EM-07', 'inventories_to_sales', 'Inventories to sales', False, False),
            ('EM-08', 'bank_leverage', 'Bank leverage', True, False)):
        add(code, f'{title} and output: largest correlation', 'positive' if up else 'negative', ('output', name),
            lambda n=name, c=change: series.comovement(n, c), (lambda v: v > 0) if up else (lambda v: v < 0),
            lagged)

    def last(which):
        return _over_runs([series.shape(t[:, -1])[which] for t in series.tables('firm_size')])

    def growth():
        parts = []
        for t in series.tables('firm_size'):
            with np.errstate(divide='ignore', invalid='ignore'):
                parts.append(series.shape(np.diff(np.log(t), axis=1).ravel())[1])
        return _over_runs(parts)
    add('EM-09', 'Sizes of firms are skewed to the right: skewness', 'positive', ('firm_size',),
        lambda: last(0), lambda v: v > 0)
    add('EM-09', 'Sizes of firms have fat tails: excess kurtosis', 'positive', ('firm_size',),
        lambda: last(1), lambda v: v > 0)
    add('EM-09', 'Growth rates of firms are tent-shaped: excess kurtosis', 'positive', ('firm_size',),
        growth, lambda v: v > 0)
    add('EM-09', 'Investment of firms comes in lumps: excess kurtosis', 'positive', ('firm_investment',),
        lambda: _over_runs([series.shape(t.ravel())[1] for t in series.tables('firm_investment')]),
        lambda v: v > 0)
    return {'scenario': chosen['id'], 'burn_in': burn_in, 'periods': series.periods,
            'runs': len(series.runs), 'facts': found}


def findings(result):
    """Warnings for the facts that do not agree; a model may intend other behavior."""
    return [finding(f['code'], 'warning', f'{f["fact"]} is {f["result"]}. Expected: {f["target"]}')
            for f in result['facts'] if f['verdict'] == DIFFERS]
