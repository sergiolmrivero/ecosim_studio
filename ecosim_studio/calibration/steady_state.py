"""The steady state: solved from the equations of the approved specification.

One economic agent stands for all of its type. Quantities, ratios and rates
are constant; everything that is measured in money grows at one rate, so a
value of last period is x / (1 + g). See decision 025.
"""
import ast
import copy
import math

import numpy as np

from .. import expressions
from ..expressions import ExpressionError
from ..project import blocking, finding

STARTS = (1.0, 100.0, 0.01, 1e4, 0.3)  # first guesses, one after the other
MEANS = {  # of random draws and of values drawn at the start
    'folded_normal': lambda p: _folded(p.get('loc', 0), p['scale']),
    'normal': lambda p: p.get('loc', 0), 'uniform': lambda p: (p['low'] + p['high']) / 2,
    'bernoulli': lambda p: p['p'],
    'lognormal': lambda p: math.exp(p['mean'] + p['sigma'] ** 2 / 2)}


def _folded(loc, scale):
    if not scale:
        return abs(loc)
    return (scale * math.sqrt(2 / math.pi) * math.exp(-loc ** 2 / (2 * scale ** 2))
            + loc * math.erf(loc / (scale * math.sqrt(2))))


class _WithoutRounding(ast.NodeTransformer):
    """floor(x) and ceil(x) become x: an average need not be a whole number."""

    def visit_Call(self, node):
        self.generic_visit(node)
        return node.args[0] if node.func.id in ('floor', 'ceil') else node


def _smooth(text):
    return ast.unparse(_WithoutRounding().visit(copy.deepcopy(expressions.parse(text))))


def implausible(variable, value):
    """A negative value of something that is not negative in an economy (CA-03)."""
    bounds = variable.get('bounds', {})
    return value < 0 and variable['nature'] != 'flow' and variable['nature'] != 'state' and \
        'min' not in bounds and 'exclusive_min' not in bounds


def find_variable(spec, name):
    """The id of a variable from its id, or from its short name if only one has it."""
    if name in spec.variables:
        return name
    found = [i for i, v in spec.variables.items() if v['code_name'] == name]
    return found[0] if len(found) == 1 else None


class System:
    """The equations of the steady state, their unknowns and the values that are given."""

    def __init__(self, spec, growth, given, unknowns):
        self.spec, self.growth, self.findings = spec, growth, []
        self.given = dict(given)
        self.equations, self.unknowns = [], []
        steady = [e for e in spec.data['equations'] if e['kind'] == 'steady_state']
        own = {e['output']['variable']: e for e in spec.data['equations']
               if e['kind'] != 'steady_state'}
        determined = {e['output']['variable'] for e in steady}
        waiting = list(unknowns)
        for equation in steady:
            waiting += self._add(equation)
        while waiting:  # unknowns that no steady-state equation gives: the model's own equation
            name = waiting.pop(0)
            if name in self.unknowns or self._value(name, set(unknowns)) is not None:
                continue
            self.unknowns.append(name)
            if name not in determined and name in own:
                waiting += self._add(own[name])
        self._names = [{e['output']['variable'], *self._sources(e)} for e in self.equations]
        if not self.findings:
            self._match()

    def _add(self, equation):
        """Add an equation; returns the variables that it needs."""
        cases = [{k: _smooth(t) for k, t in c.items() if k in ('when', 'expression')}
                 for c in equation['cases']]
        self.equations.append({**equation, 'cases': cases})
        needed = [equation['output']['variable']]
        for entry in equation['inputs']:
            if 'variable' in entry:
                needed.append(entry['variable'])
                if self.growth and entry.get('lag', 0) + entry.get('window', 1) > 1:
                    try:
                        self._nominal(entry['variable'])
                    except ExpressionError as error:
                        self.findings.append(finding(
                            'CA-07', 'blocking', f'{self._label(entry["variable"])}: {error}. Without '
                            'a unit it is not known whether the value grows with prices',
                            [entry['variable'], equation['id']]))
            else:
                needed += [p for p in entry['random_draw']['parameters'].values()
                           if isinstance(p, str)]
        return needed

    def _value(self, name, unknowns):
        """A value that is known before solving, or None."""
        if name in self.given:
            return self.given[name]
        if name in unknowns:
            return None
        initial = self.spec.variables[name]['initial']
        value = initial.get('value') if initial['type'] == 'constant' else None
        if initial['type'] == 'distribution':
            family = MEANS.get(initial['dist']['distribution'])
            try:
                value = family and family(initial['dist']['parameters'])
            except (KeyError, TypeError):
                value = None
        if isinstance(value, (int, float)):
            self.given[name] = value
            return value
        return None

    def _label(self, name):
        return self.spec.variables[name]['description']

    def _nominal(self, name):
        return expressions.unit(self.spec.variables[name]['unit']).get('money', 0) > 0

    # which equation determines which unknown --------------------------------

    def _involved(self, equation):
        names = [equation['output']['variable'], *self._sources(equation)]
        return [n for n in self.unknowns if n in names]

    @staticmethod
    def _sources(equation):
        found = [i['variable'] for i in equation['inputs'] if 'variable' in i]
        return found + [p for i in equation['inputs'] if 'random_draw' in i
                        for p in i['random_draw']['parameters'].values() if isinstance(p, str)]

    def _match(self):
        """Give each unknown its own equation; equations without an unknown are tests."""
        involved = [self._involved(e) for e in self.equations]
        solves = {}  # unknown -> number of its equation

        def place(unknown, seen):
            order = sorted((i for i, names in enumerate(involved) if unknown in names),
                           key=lambda i: self.equations[i]['output']['variable'] != unknown)
            for i in order:
                if i in seen:
                    continue
                seen.add(i)
                holder = next((u for u, n in solves.items() if n == i), None)
                if holder is None or place(holder, seen):
                    solves[unknown] = i
                    return True
            return False
        for unknown in self.unknowns:
            if not place(unknown, set()):
                self.findings.append(finding(
                    'CA-01', 'blocking', f'Nothing determines {self._label(unknown).lower()}. Give it a '
                    'value or a target, or add a steady-state equation for it', [unknown]))
        self.tests = [i for i in range(len(self.equations)) if i not in solves.values()]
        self.blocks = self._blocks(solves, involved)

    @staticmethod
    def _blocks(solves, involved):
        """[(unknowns, equations)] in the order of their dependence (Tarjan's method)."""
        blocks, index, low, stack = [], {}, {}, []

        def visit(name):
            index[name] = low[name] = len(index)
            stack.append(name)
            for other in involved[solves[name]]:
                if other not in solves:
                    continue
                if other not in index:
                    visit(other)
                    low[name] = min(low[name], low[other])
                elif other in stack:
                    low[name] = min(low[name], index[other])
            if low[name] == index[name]:
                block = []
                while not block or block[-1] != name:
                    block.append(stack.pop())
                blocks.append((block, [solves[n] for n in block]))
        for name in solves:
            if name not in index:
                visit(name)
        return blocks

    # numbers ----------------------------------------------------------------

    def _input(self, entry, values):
        if 'random_draw' in entry:
            draw = entry['random_draw']
            return MEANS[draw['family']]({k: values[p] if isinstance(p, str) else p
                                          for k, p in draw['parameters'].items()})
        name, how = entry['variable'], entry.get('aggregate', 'none')
        window, value = entry.get('window', 1), values[name]
        agents = sum(self.spec.agents[a]['population']['value']
                     for a in self.spec.members(name.split('.')[0]))
        if how == 'count':
            return agents
        if self.growth and entry.get('lag', 0) + window > 1 and self._nominal(name):
            value *= sum((1 + self.growth) ** -(entry.get('lag', 0) + i) for i in range(window))
        else:
            value *= window
        if how == 'mean':
            return value / window
        if how == 'sum' and agents and ('over' in entry or 'window' not in entry):
            return value * agents
        return value

    def sides(self, number, values):
        """(value of the variable, value of the formula) of an equation."""
        equation = self.equations[number]
        inputs = {i['name']: self._input(i, values) for i in equation['inputs']}
        return (float(values[equation['output']['variable']]),
                float(expressions.calculate_cases(equation['cases'], inputs)))

    def gap(self, number, values):
        """Relative difference between both sides."""
        left, right = self.sides(number, values)
        return (left - right) / max(1.0, abs(left), abs(right))

    def _gaps(self, numbers, values):
        found = np.array([np.subtract(*self.sides(i, values)) for i in numbers], dtype=float)
        if not np.isfinite(found).all():
            raise ExpressionError('not a number')
        return found

    def _slopes(self, numbers, names, values):
        """Change of each gap for a change of each unknown."""
        slopes = np.zeros((len(numbers), len(names)))
        for column, name in enumerate(names):
            rows = [r for r, i in enumerate(numbers) if name in self._names[i]]
            step = 1e-6 * max(abs(values[name]), 1e-3)
            some = [numbers[r] for r in rows]
            up = self._gaps(some, {**values, name: values[name] + step})
            down = self._gaps(some, {**values, name: values[name] - step})
            slopes[rows, column] = (up - down) / (2 * step)
        return slopes

    def _solve_block(self, names, numbers, values, tolerance, from_here=False):
        """Newton's method with shorter steps where needed; returns (largest gap, values)."""
        best = (math.inf, None)
        for start in ('here',) if from_here else (None, *STARTS):
            now = dict(values)
            for name in names if start != 'here' else ():
                initial = self.spec.variables[name]['initial']
                guess = initial.get('value', initial.get('placeholder'))
                usable = isinstance(guess, (int, float)) and guess and start is None
                now[name] = float(guess) if usable else start or 1.0
            try:
                gaps = self._gaps(numbers, now)
                for _ in range(100):
                    worst = max(abs(self.gap(i, now)) for i in numbers)
                    if worst < best[0]:
                        best = (worst, now)
                    if worst <= tolerance * 1e-3:
                        break
                    step = np.linalg.lstsq(self._slopes(numbers, names, now), -gaps, rcond=None)[0]
                    share = 1.0
                    while share > 1e-6:
                        trial = {**now, **{n: now[n] + share * float(d) for n, d in zip(names, step)}}
                        try:
                            new = self._gaps(numbers, trial)
                            if np.linalg.norm(new) < np.linalg.norm(gaps):
                                break
                        except ExpressionError:
                            pass
                        share /= 2
                    else:
                        break  # no better point in this direction
                    now, gaps = trial, new
            except (ExpressionError, np.linalg.LinAlgError, OverflowError):
                pass
            if best[0] <= tolerance:
                break
        return best

    def solve(self, tolerance):
        """(values, findings, residuals). Without a solution, the closest point."""
        values, findings = {**{u: 1.0 for u in self.unknowns}, **self.given}, []
        for names, numbers in self.blocks:
            worst, found = self._solve_block(names, numbers, values, tolerance)
            if found is not None:
                values = found
            if worst > tolerance:
                together = self._all_together(values, tolerance)
                if together:
                    values = together
                    break
                findings.append(finding(
                    'CA-07', 'blocking', 'No steady state was found for '
                    + ', '.join(self._label(n).lower() for n in names[:5])
                    + (' and others' if len(names) > 5 else '') + '. Largest gap: '
                    + self._worst(numbers, values), [self.equations[i]['id'] for i in numbers]))
                break
        if not findings and any(self._fails(i, values, tolerance) for i in self.tests):
            values = self._all_together(values, tolerance) or values
        residuals = {}
        for i, equation in enumerate(self.equations):
            try:
                residuals[equation['id']] = self.gap(i, values)
            except ExpressionError:
                continue  # beyond the block without a solution
        if findings:
            return values, findings, residuals
        for i in self.tests:
            if self._fails(i, values, tolerance):
                try:
                    left, right = self.sides(i, values)
                except ExpressionError:
                    left = right = math.nan
                findings.append(finding(
                    'CA-07', 'blocking', f'"{self.equations[i]["name"]}" is not needed to solve the '
                    f'steady state, but contradicts it: {left:g} on the left, {right:g} on the right',
                    [self.equations[i]['id']]))
        return values, findings + self._only_one(values) + self._free(values), residuals

    def _fails(self, number, values, tolerance):
        try:
            return not abs(self.gap(number, values)) <= max(tolerance, 1e-9) * 10
        except ExpressionError:
            return True

    def _all_together(self, values, tolerance):
        """Solve all equations at once: the one that was left out may be needed after all."""
        worst, found = self._solve_block(self.unknowns, range(len(self.equations)), values, tolerance,
                                         from_here=True)
        return found if worst <= tolerance else None

    def _worst(self, numbers, values):
        worst, text = -1.0, 'the formula has no value'
        for i in numbers:
            try:
                left, right = self.sides(i, values)
            except ExpressionError:
                continue
            if abs(self.gap(i, values)) > worst:
                worst = abs(self.gap(i, values))
                text = f'"{self.equations[i]["name"]}", {left:g} instead of {right:g}'
        return text

    def _only_one(self, values):
        """CA-01: could the unknowns move without breaking an equation?"""
        if not self.unknowns:
            return []
        try:
            slopes = self._slopes(range(len(self.equations)), self.unknowns, values)
        except ExpressionError:
            return []
        slopes = slopes * np.array([max(abs(values[u]), 1e-9) for u in self.unknowns])
        slopes = slopes / np.maximum(np.abs(slopes).max(axis=1, keepdims=True), 1e-300)
        sizes, directions = np.linalg.svd(slopes)[1:]
        if len(sizes) == len(self.unknowns) and sizes[-1] > 1e-8 * sizes[0]:
            return []
        moving = [u for u, d in zip(self.unknowns, directions[-1]) if abs(d) > 0.1]
        return [finding('CA-01', 'blocking', 'The equations do not determine '
                        + ', '.join(self._label(u).lower() for u in moving[:5])
                        + ': other values fit as well. One equation follows from the others. Give one '
                        'more value or target', moving)]

    def _free(self, values):
        """CA-05: parameters called free that change the steady state."""
        found = []
        for name in sorted({n for e in self.equations for n in self._sources(e)}):
            variable = self.spec.variables[name]
            if variable.get('calibration_class') != 'free' or name in self.unknowns:
                continue
            moved = {**values, name: values[name] * 1.01 or 0.01}
            for i, equation in enumerate(self.equations):
                if name not in self._sources(equation):
                    continue
                try:
                    if abs(self.gap(i, moved) - self.gap(i, values)) < 1e-7:
                        continue
                except ExpressionError:
                    pass
                found.append(finding(
                    'CA-05', 'warning', f'{variable["description"]} is called free, but the steady state '
                    f'depends on it through "{equation["name"]}"', [name, equation['id']]))
                break
        return found


class SteadyState:
    """Solves the steady state for the calibrated variables and the unknowns of the request."""

    @staticmethod
    def _prepare(part, spec, given):
        """(system or None, findings, targets by id)."""
        findings, targets = [], {}

        def named(name, what):
            found = find_variable(spec, name)
            if found is None:
                findings.append(finding('ST-01', 'blocking', f'The {what} "{name}" is not a variable of '
                                        'the model, or several variables have this name', [name]))
            return found
        for name, value in part['targets'].items():
            variable = named(name, 'target')
            if variable is None:
                continue
            targets[variable] = value
            initial = spec.variables[variable]['initial']
            if variable in given and given[variable] != value:
                findings.append(finding('ST-01', 'blocking', f'{variable} gets two values', [variable]))
            if initial['type'] == 'constant' and initial['value'] != value:
                findings.append(finding('CA-08', 'blocking', f'{spec.variables[variable]["description"]} '
                                        f'has the value {initial["value"]} in the specification, but '
                                        f'the target {value:g}. Change one of them', [variable]))
        unknowns = [u for u in (named(n, 'unknown') for n in part.get('unknowns', [])) if u]
        for name in sorted(set(unknowns) & set(targets)):
            findings.append(finding('ST-01', 'blocking', f'{name} is a target and an unknown', [name]))
        if part['growth_rate'] <= -1:
            findings.append(finding('CA-03', 'blocking', 'The growth rate must be above -100%'))
        if findings:
            return None, findings, targets
        known = {k: v for k, v in given.items() if k not in unknowns}
        unknowns += [i for i, v in spec.variables.items() if v['initial']['type'] == 'calibrated'
                     and i not in known and i not in targets and i not in unknowns]
        try:
            system = System(spec, part['growth_rate'], {**known, **targets}, unknowns)
        except ExpressionError as error:
            return None, [finding('CA-07', 'blocking', str(error))], targets
        return system, system.findings, targets

    @classmethod
    def check(cls, part, spec, given):
        system, findings, _ = cls._prepare(part, spec, given)
        if system and not system.unknowns:
            findings = [*findings, finding('CA-01', 'blocking', 'There is nothing to solve: every value '
                                           'is given. List the unknowns in the request')]
        return findings

    @classmethod
    def solve(cls, part, spec, given):
        from . import value_class
        system, findings, targets = cls._prepare(part, spec, given)
        if blocking(findings):
            return [], findings, {}
        numbers, more, residuals = system.solve(part.get('relative_tolerance', 1e-9))
        findings, values = findings + more, []
        solved = not blocking(more)
        for name in [*system.unknowns, *targets]:
            variable, number = spec.variables[name], numbers[name]
            if name in targets and variable['initial']['type'] != 'calibrated':
                continue
            entry = {'variable': name, 'value': {'type': 'constant', 'value': number},
                     'class': value_class(variable), 'routine': 'steady_state',
                     'source': 'Target of the steady state' if name in targets else 'Steady state'}
            initial = variable['initial']
            if initial['type'] == 'constant':
                entry['document_value'] = initial['value']
            values.append(entry)
            if solved:
                findings += cls._judge(variable, number, initial)
                entry['value'] = cls._spread(part, spec, variable, number, findings)
        return values, findings, residuals

    @staticmethod
    def _judge(variable, number, initial):
        """CA-03 and CA-04 for one value."""
        from . import limits
        found = limits(variable, number)
        given = initial.get('value') if initial['type'] == 'constant' else None
        if isinstance(given, (int, float)) and abs(number - given) > 0.01 * max(abs(given), 1e-12):
            found.append(finding('CA-04', 'warning', f'{variable["description"]}: the steady state gives '
                                 f'{number:g}, the document {given:g}. The model keeps the value of the '
                                 'document', [variable['id']], measured=number, threshold=float(given)))
        return found

    @staticmethod
    def _spread(part, spec, variable, mean, findings):
        """Step 4: equal shares, or a distribution with this mean."""
        initial = variable['initial']
        share = initial.get('dispersion', part.get('dispersion', 0))
        constant = {'type': 'constant', 'value': mean}
        agents = sum(spec.agents[a]['population']['value'] for a in spec.members(variable['owner']))
        if not share or initial['type'] != 'calibrated' or agents < 2:
            return constant
        account = spec.account(variable)
        if account and spec.instruments[account['instrument']]['kind'] == 'financial':
            if 'dispersion' in initial:
                findings.append(finding('CA-02', 'warning', f'{variable["description"]}: all start with '
                                        'the same amount. Drawn at random, the amounts would not add up '
                                        'to what the issuers owe', [variable['id']]))
            return constant
        if variable['nature'] in ('count', 'state') or mean <= 0:
            return constant
        if initial.get('dispersion_family') == 'normal':
            return {'type': 'distribution', 'dist': {
                'distribution': 'normal', 'parameters': {'loc': mean, 'scale': share * mean}}}
        sigma = math.sqrt(math.log(1 + share ** 2))
        return {'type': 'distribution', 'dist': {'distribution': 'lognormal', 'parameters': {
            'mean': math.log(mean) - sigma ** 2 / 2, 'sigma': sigma}}}
