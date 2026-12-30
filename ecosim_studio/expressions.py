"""Expressions of a specification: parsed and calculated without ``eval``.

    calculate('max(0, sales * (1 + reserve) - stock)', {'sales': 18, ...})

Only numbers, input names, + - * / **, comparisons, and/or/not and the
functions of FUNCTIONS are accepted.
"""
import ast
import functools
import math
import operator

from .model_template.utils.rounding import ceil, floor

FUNCTIONS = {'min': min, 'max': max, 'abs': abs, 'exp': math.exp, 'log': math.log,
             'sqrt': math.sqrt, 'ceil': ceil, 'floor': floor}
OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
             ast.Div: operator.truediv, ast.Pow: operator.pow, ast.USub: operator.neg,
             ast.UAdd: operator.pos, ast.Not: operator.not_, ast.Lt: operator.lt,
             ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
             ast.Eq: operator.eq, ast.NotEq: operator.ne}
MAX_POWER = 1000


class ExpressionError(ValueError):
    """An expression that is not allowed or cannot be calculated."""


@functools.lru_cache(maxsize=4096)
def parse(text):
    """The checked syntax tree. It is shared: copy it before changing it."""
    try:
        tree = ast.parse(text.strip(), mode='eval').body
    except (SyntaxError, ValueError, RecursionError) as error:
        raise ExpressionError(f'"{text}" is not a formula ({error})') from None
    _check(tree, text)
    return tree


def _check(node, text):
    if isinstance(node, ast.Constant):
        ok = isinstance(node.value, (int, float))  # True and False are int
    elif isinstance(node, ast.Name):
        ok = node.id not in FUNCTIONS
    elif isinstance(node, ast.Call):
        ok = (isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS
              and node.args and not node.keywords)
        for child in node.args if ok else []:
            _check(child, text)
    elif isinstance(node, (ast.BinOp, ast.UnaryOp)):
        ok = type(node.op) in OPERATORS
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                _check(child, text)
    elif isinstance(node, ast.Compare):
        ok = all(type(op) in OPERATORS for op in node.ops)
        for child in (node.left, *node.comparators):
            _check(child, text)
    elif isinstance(node, ast.BoolOp):
        ok = True
        for child in node.values:
            _check(child, text)
    else:
        ok = False
    if not ok:
        part = ast.unparse(node) if isinstance(node, ast.AST) else str(node)
        raise ExpressionError(f'"{part}" is not allowed in the formula "{text}"')


def names(text):
    return {n.id for n in ast.walk(parse(text)) if isinstance(n, ast.Name)} - set(FUNCTIONS)


def _value(node, values):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in values:
            raise ExpressionError(f'{node.id} has no value')
        return values[node.id]
    if isinstance(node, ast.Call):
        return FUNCTIONS[node.func.id](*(_value(a, values) for a in node.args))
    if isinstance(node, ast.UnaryOp):
        return OPERATORS[type(node.op)](_value(node.operand, values))
    if isinstance(node, ast.BinOp):
        left, right = _value(node.left, values), _value(node.right, values)
        if isinstance(node.op, ast.Pow) and abs(right) > MAX_POWER:
            raise ExpressionError('exponent too large')
        return OPERATORS[type(node.op)](left, right)
    if isinstance(node, ast.BoolOp):
        results = (_value(v, values) for v in node.values)
        return all(results) if isinstance(node.op, ast.And) else any(results)
    left = _value(node.left, values)
    for op, other in zip(node.ops, node.comparators):
        right = _value(other, values)
        if not OPERATORS[type(op)](left, right):
            return False
        left = right
    return True


def calculate(text, values):
    try:
        result = _value(parse(text), values)
    except (ArithmeticError, ValueError, TypeError) as error:
        if isinstance(error, ExpressionError):
            raise
        raise ExpressionError(f'"{text}" cannot be calculated: {error}') from None
    if isinstance(result, complex):
        raise ExpressionError(f'"{text}" has no real value')
    return result


def calculate_cases(cases, values):
    """Value of an equation: the first case whose condition holds."""
    for case in cases:
        if 'when' not in case or calculate(case['when'], values):
            return calculate(case['expression'], values)
    raise ExpressionError('no case applies')


# ----------------------------------------------------------------------
# units, e.g. "money/worker"
# ----------------------------------------------------------------------

PLURALS = {'goods': 'good', 'workers': 'worker', 'periods': 'period', 'machines': 'machine'}
ANY = None  # a literal number fits every unit


def unit(text):
    """{'money': 1, 'worker': -1}, or raises ExpressionError."""
    result = {}
    for i, part in enumerate(text.replace(' ', '').split('/')):
        for name in part.split('*'):
            if not name.replace('_', '').isalnum():
                raise ExpressionError(f'unit "{text}" is not understood')
            if name != '1':
                name = PLURALS.get(name, name)
                result[name] = result.get(name, 0) + (1 if i == 0 else -1)
    return {k: v for k, v in result.items() if v}


def unit_text(value):
    above = '*'.join(k for k, v in value.items() for _ in range(max(v, 0))) or '1'
    below = ''.join(f'/{k}' for k, v in value.items() for _ in range(max(-v, 0)))
    return above + below


def unit_of(text, units):
    """Unit of an expression; raises ExpressionError when units do not fit."""
    return _unit(parse(text), units)


def _same(parts, node):
    known = [p for p in parts if p is not ANY]
    if any(p != known[0] for p in known):
        found = ' and '.join(dict.fromkeys(unit_text(p) for p in known))
        raise ExpressionError(f'"{ast.unparse(node)}" combines {found}')
    return known[0] if known else ANY


def _unit(node, units):
    if isinstance(node, ast.Constant):
        return ANY
    if isinstance(node, ast.Name):
        return units[node.id]
    if isinstance(node, ast.UnaryOp):
        return _unit(node.operand, units)
    if isinstance(node, ast.BoolOp):
        for value in node.values:
            _unit(value, units)
        return {}
    if isinstance(node, ast.Compare):
        _same([_unit(n, units) for n in (node.left, *node.comparators)], node)
        return {}
    if isinstance(node, ast.Call):
        parts = [_unit(a, units) for a in node.args]
        if node.func.id in ('ceil', 'floor', 'abs'):
            return parts[0]
        if node.func.id in ('min', 'max'):
            return _same(parts, node)
        _same([*parts, {}], node)
        return {}
    left, right = _unit(node.left, units), _unit(node.right, units)
    if isinstance(node.op, (ast.Add, ast.Sub)):
        return _same([left, right], node)
    if isinstance(node.op, ast.Pow):
        _same([right, {}], node)
        power = node.right.value if isinstance(node.right, ast.Constant) else None
        if not left:
            return left
        if not isinstance(power, int):
            raise ExpressionError(f'"{ast.unparse(node)}" has no clear unit')
        return {k: v * power for k, v in left.items()}
    if left is ANY and right is ANY:
        return ANY
    sign = 1 if isinstance(node.op, ast.Mult) else -1
    left, right = left or {}, right or {}
    result = {k: left.get(k, 0) + sign * right.get(k, 0) for k in {**left, **right}}
    return {k: v for k, v in result.items() if v}
