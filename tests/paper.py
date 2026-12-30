"""The steady state of Caiani et al. (2016), Appendix A, as a specification (test helper).

Values are those of one economic agent. The equations of the paper are written
with values of last period; the factors 1 / (1 + g) come from the program.
Differences from the printed equations: docs/01-source-review.md, section 6.
"""
from ecosim_studio.spec import Spec

SIZES = {'household': 8000, 'cg_firm': 100, 'kg_firm': 20, 'bank': 10, 'government': 1, 'central_bank': 1}
GIVEN = {  # Table 3 and section A.4
    'model.wage': (5, 'money/worker', 'price'), 'model.duration': (20, 'period', 'count'),
    'model.inventory_ratio': (0.1, '1', 'ratio'), 'model.utilization': (0.8, '1', 'ratio'),
    'model.kg_markup': (0.075, '1', 'ratio'), 'model.total_markup': (0.1, '1', 'ratio'),
    'model.tax': (0.18, '1', 'rate'), 'model.payout': (0.9, '1', 'ratio'),
    'model.bank_payout': (0.6, '1', 'ratio'), 'model.liquidity': (1, '1', 'ratio'),
    'model.loan_rate': (0.0075, '1', 'rate'), 'model.deposit_rate': (0.0025, '1', 'rate'),
    'model.bond_rate': (0.0025, '1', 'rate'), 'model.alpha_wealth': (0.25, '1', 'ratio'),
    'model.bank_capital': (0.08, '1', 'ratio'), 'model.dole': (0.4, '1', 'ratio'),
    'model.default_probability': (0.02, '1', 'ratio'), 'model.capital_productivity': (1, '1', 'ratio'),
    'cg_firm.workers': (50, 'workers', 'count'), 'kg_firm.workers': (50, 'workers', 'count'),
    'cg_firm.capital': (400, 'goods', 'stock'), 'government.workers': (1360, 'workers', 'count')}
SOLVED = {  # unit and nature of what is solved
    'model.alpha_income': ('1', 'ratio'), 'model.labor_productivity': ('goods/worker', 'ratio'),
    'model.capital_labor_ratio': ('goods/worker', 'ratio'), 'model.target_profit_rate': ('1', 'rate'),
    'model.capital_ratio': ('1', 'ratio'), 'model.liquidity_ratio': ('1', 'ratio'),
    'cg_firm.markup': ('1', 'ratio'), 'household.employed': ('workers', 'count')}
for _firm in ('cg_firm', 'kg_firm'):
    SOLVED.update({f'{_firm}.{n}': ('money', 'stock') for n in ('deposits', 'loans')})
    SOLVED.update({f'{_firm}.{n}': ('money', 'flow') for n in (
        'profit', 'taxes', 'dividends', 'new_loan', 'cash_flow')})
    SOLVED.update({f'{_firm}.{n}': ('goods', 'flow') for n in ('output', 'inventories')})
    SOLVED.update({f'{_firm}.{n}': ('money/good', 'price') for n in ('unit_cost', 'price')})
    SOLVED[f'{_firm}.risk_aversion'] = ('1', 'ratio')
SOLVED.update({'cg_firm.amortization': ('money', 'flow'), 'cg_firm.capital_value': ('money', 'stock'),
               'cg_firm.labor_cost': ('money/good', 'price')})
SOLVED.update({f'household.{n}': ('money', 'flow') for n in ('gross_income', 'net_income', 'taxes')})
SOLVED.update({f'bank.{n}': ('money', 'stock') for n in ('deposits', 'loans', 'bonds', 'reserves')})
SOLVED.update({f'bank.{n}': ('money', 'flow') for n in ('profit', 'taxes', 'dividends')})
SOLVED.update({'household.deposits': ('money', 'stock'), 'household.consumption': ('goods', 'flow'),
               'household.dividends': ('money', 'flow'), 'government.bonds': ('money', 'stock'),
               'central_bank.bonds': ('money', 'stock'), 'central_bank.profit': ('money', 'flow')})

# (variable on the left, formula). In a formula "last_x" is x of last period, "all_f__x" the sum
# over all agents f, "past20_x" the sum over the last 20 periods.
FIRM = [('deposits', 'liquidity * wage * workers'), ('inventories', 'inventory_ratio * output'),
        ('taxes', 'tax * profit'), ('dividends', 'payout * (1 - tax) * profit')]
EQUATIONS = [
    *((f'{f}.{n}', e) for f in ('cg_firm', 'kg_firm') for n, e in FIRM),
    # capital firms, A.1 to A.10
    ('kg_firm.output', 'all_cg_firm__capital / duration / kg_firms'),
    ('model.labor_productivity', 'all_kg_firm__output / all_kg_firm__workers'),
    ('kg_firm.unit_cost', 'wage / labor_productivity'), ('kg_firm.price', '(1 + kg_markup) * unit_cost'),
    ('kg_firm.profit', 'price * output + deposit_rate * last_deposits + inventories * (unit_cost - '
     'last_unit_cost) - wage * workers - loan_rate * last_loans'),
    ('kg_firm.loans', 'last_loans + inventories * (unit_cost - last_unit_cost) + deposits - last_deposits'
     ' - (profit - taxes - dividends)'),
    # consumption firms, A.11 to A.22
    ('cg_firm.output', 'capital * utilization * capital_productivity'),
    ('model.capital_labor_ratio', 'all_cg_firm__output / capital_productivity / all_cg_firm__workers'),
    ('cg_firm.labor_cost', 'wage * workers / output'),
    ('cg_firm.amortization', 'capital / duration * past20_kg_price / duration'),
    ('cg_firm.unit_cost', '(wage * workers + amortization) / output'),
    ('cg_firm.capital_value', 'last_capital_value + capital / duration * kg_price - amortization'),
    ('cg_firm.price', '(1 + markup) * labor_cost'), ('cg_firm.price', '(1 + total_markup) * unit_cost'),
    ('cg_firm.profit', 'price * output + deposit_rate * last_deposits + inventories * (unit_cost - '
     'last_unit_cost) - wage * workers - loan_rate * last_loans - amortization'),
    ('cg_firm.loans', 'last_loans + capital / duration * kg_price + inventories * (unit_cost - '
     'last_unit_cost) + deposits - last_deposits - (profit - taxes - dividends) - amortization'),
    # households, A.23 to A.30
    ('household.employed', '(all_cg_firm__workers + all_kg_firm__workers + all_government__workers)'
     ' / households'),
    ('household.dividends', '(all_cg_firm__dividends + all_kg_firm__dividends + all_bank__dividends)'
     ' / households'),
    ('household.gross_income', 'wage * employed + deposit_rate * last_deposits + last_dividends'),
    ('household.taxes', 'tax * gross_income'),
    ('household.net_income', 'gross_income - taxes + dole * wage * (1 - employed)'),
    ('household.consumption', 'all_cg_firm__output / households'),
    ('household.consumption', '(alpha_income * net_income + alpha_wealth * last_deposits) / cg_price'),
    ('household.deposits', 'last_deposits + net_income - consumption * cg_price - last_dividends'
     ' + dividends'),
    # banks and the public sector, A.31 to A.40
    ('bank.deposits', '(all_household__deposits + all_cg_firm__deposits + all_kg_firm__deposits) / banks'),
    ('bank.loans', '(all_cg_firm__loans + all_kg_firm__loans) / banks'),
    ('bank.profit', 'loan_rate * last_loans + bond_rate * last_bonds - deposit_rate * last_deposits'),
    ('bank.taxes', 'tax * profit'), ('bank.dividends', 'bank_payout * (1 - tax) * profit'),
    ('bank.deposits', '(1 - bank_capital) * (loans + bonds + reserves)'),
    ('bank.reserves', 'all_central_bank__bonds / banks'),
    ('central_bank.bonds', 'all_government__bonds - all_bank__bonds'),
    ('central_bank.profit', 'bond_rate * last_bonds'),
    ('government.bonds', 'last_bonds + wage * workers + dole * wage * (households - all_household__employed)'
     ' + bond_rate * last_bonds - all_household__taxes - all_cg_firm__taxes - all_kg_firm__taxes'
     ' - all_bank__taxes - all_central_bank__profit'),
    # parameters of behavior, A.42 and A.45 to A.50
    *((f'{f}.{n}', e) for f in ('cg_firm', 'kg_firm') for n, e in (
        ('loans', 'last_loans + new_loan - past20_new_loan / duration'),
        ('risk_aversion', 'cash_flow / (new_loan * (loan_rate + 1 / duration))'
         ' - log(1 / default_probability - 1)'))),
    ('cg_firm.cash_flow', '(1 - tax) * profit + amortization - inventories * (unit_cost - last_unit_cost)'
     ' - past20_new_loan / duration'),
    ('kg_firm.cash_flow', '(1 - tax) * profit - inventories * (unit_cost - last_unit_cost)'
     ' - past20_new_loan / duration'),
    ('model.target_profit_rate', 'all_cg_firm__cash_flow / all_cg_firm__capital_value'),
    ('model.capital_ratio', '(all_bank__deposits * bank_capital / (1 - bank_capital)) / all_bank__loans'),
    ('model.liquidity_ratio', 'all_bank__reserves / all_bank__deposits'),
]


def _input(owner, name, variables):
    entry, short = {'name': name}, name
    if short.startswith('all_'):
        agent, _, short = short.removeprefix('all_').partition('__')
        return {**entry, 'variable': f'{agent}.{short}', 'over': agent, 'aggregate': 'sum'}
    if short.startswith('past20_'):
        entry.update(lag=1, window=20, aggregate='sum')
        short = short.removeprefix('past20_')
    elif short.startswith('last_'):
        entry['lag'] = 1
        short = short.removeprefix('last_')
    if short in ('kg_price', 'cg_price'):
        return {**entry, 'variable': f'{short[:2]}_firm.price'}
    for place in (owner, 'model'):
        if f'{place}.{short}' in variables:
            return {**entry, 'variable': f'{place}.{short}'}
    raise KeyError(name)


def specification(extra=()):
    """The specification; ``extra`` adds equations."""
    from ecosim_studio import expressions
    sizes = {f'model.{a}s': (n, '1', 'count') for a, n in SIZES.items() if a in ('household', 'bank', 'kg_firm')}
    variables = {}
    for name, (value, unit, nature) in {**GIVEN, **sizes}.items():
        variables[name] = {'unit': unit, 'nature': nature, 'initial': {'type': 'constant', 'value': value}}
    for name, (unit, nature) in SOLVED.items():
        variables[name] = {'unit': unit, 'nature': nature, 'initial': {'type': 'calibrated'}}
    for name, v in variables.items():
        owner, code = name.split('.')
        v.update(id=name, owner=owner, code_name=code, symbol=code, description=name,
                 kind='parameter' if owner == 'model' else 'variable')
    equations = []
    for number, (left, formula) in enumerate([*EQUATIONS, *extra]):
        owner = left.split('.')[0]
        equations.append({
            'id': f'{owner}.steady_{number}', 'name': f'{left} ({number})', 'owner': owner,
            'kind': 'steady_state', 'output': {'variable': left}, 'cases': [{'expression': formula}],
            'inputs': [_input(owner, n, variables) for n in sorted(expressions.names(formula))]})
    return Spec({'agents': [{'id': a, 'population': {'value': n}} for a, n in SIZES.items()],
                 'variables': list(variables.values()), 'equations': equations, 'markets': [],
                 'instruments': [], 'transactions': [], 'phases': [], 'scenarios': []})


REQUEST = {'routine': 'steady_state', 'growth_rate': 0.0075, 'targets': {}}


def tables(value):
    """{entry of Tables 1 and 2: (calculated, printed)}; ``value`` gives one agent's value."""
    def total(name):
        return value[name] * SIZES[name.split('.')[0]]
    h = 1 - 1 / 1.0075      # part of a stock that is added in one period
    last = 1 / 1.0075
    c, k, b = 'cg_firm.', 'kg_firm.', 'bank.'
    price, wage = value['kg_firm.price'], value['model.wage']
    inventories = {f: total(f + 'inventories') * value[f + 'unit_cost'] for f in (c, k)}
    interest = value['model.deposit_rate'] * last
    bonds = value['model.bond_rate'] * last
    loans = value['model.loan_rate'] * last
    net = {f: (1 - value['model.tax']) * total(f + 'profit') for f in (c, k, b)}
    kept = {f: net[f] - total(f + 'dividends') for f in (c, k, b)}
    worth_c = total(c + 'deposits') - total(c + 'loans') + inventories[c] + total(c + 'capital_value')
    worth_k = total(k + 'deposits') - total(k + 'loans') + inventories[k]
    worth_b = total(b + 'loans') + total(b + 'bonds') + total(b + 'reserves') - total(b + 'deposits')
    public = total('government.bonds')
    return {
        'T1 deposits, households': (total('household.deposits'), 80704.1),
        'T1 deposits, cons. firms': (total(c + 'deposits'), 25000),
        'T1 deposits, cap. firms': (total(k + 'deposits'), 5000),
        'T1 deposits, banks': (total(b + 'deposits'), 110704),
        'T1 loans, cons. firms': (total(c + 'loans'), 52194.4), 'T1 loans, cap. firms': (total(k + 'loans'), 1298),
        'T1 loans, banks': (total(b + 'loans'), 53492.5), 'T1 cons. goods': (inventories[c], 2997.4),
        'T1 cap. goods, cons. firms': (total(c + 'capital_value'), 53863.6),
        'T1 cap. goods, cap. firms': (inventories[k], 500),
        'T1 cap. goods, total': (total(c + 'capital_value') + inventories[k], 54363.6),
        'T1 bonds, banks': (total(b + 'bonds'), 38273.5), 'T1 bonds, government': (public, 66838.1),
        'T1 bonds, central bank': (total('central_bank.bonds'), 28564.6),
        'T1 reserves': (total(b + 'reserves'), 28564.6),
        'T1 net worth, cons. firms': (worth_c, 29666.6), 'T1 net worth, cap. firms': (worth_k, 4202),
        'T1 net worth, banks': (worth_b, 9626.4),
        'T1 net worth, total': (total('household.deposits') + worth_c + worth_k + worth_b - public, 57361),
        'T2 consumption': (total('household.consumption') * value[c + 'price'], 32971.4),
        'T2 wages, households': (wage * total('household.employed'), 36800),
        'T2 wages, cons. firms': (wage * total(c + 'workers'), 25000),
        'T2 wages, cap. firms': (wage * total(k + 'workers'), 5000),
        'T2 wages, government': (wage * total('government.workers'), 6800),
        'T2 dole': (value['model.dole'] * wage * (8000 - total('household.employed')), 1280),
        'T2 inventories, cons. firms': (inventories[c] * h, 22.3),
        'T2 inventories, cap. firms': (inventories[k] * h, 3.7),
        'T2 investment': (total(k + 'output') * price, 5375),
        'T2 amortization': (total(c + 'amortization'), 4974),
        'T2 taxes, households': (total('household.taxes'), 7084.7), 'T2 taxes, cons. firms': (total(c + 'taxes'), 484.8),
        'T2 taxes, cap. firms': (total(k + 'taxes'), 68.7), 'T2 taxes, banks': (total(b + 'taxes'), 39.3),
        'T2 taxes, government': (sum(total(f + 'taxes') for f in ('household.', c, k, b)), 7677.4),
        'T2 deposit interest, households': (interest * total('household.deposits'), 200.3),
        'T2 deposit interest, cons. firms': (interest * total(c + 'deposits'), 62),
        'T2 deposit interest, cap. firms': (interest * total(k + 'deposits'), 12.4),
        'T2 deposit interest, banks': (interest * total(b + 'deposits'), 274.7),
        'T2 bond interest, banks': (bonds * total(b + 'bonds'), 95),
        'T2 bond interest, government': (bonds * public, 165.9),
        'T2 bond interest, central bank': (total('central_bank.profit'), 70.9),
        'T2 loan interest, cons. firms': (loans * total(c + 'loans'), 388.5),
        'T2 loan interest, cap. firms': (loans * total(k + 'loans'), 9.7),
        'T2 loan interest, banks': (loans * total(b + 'loans'), 398.2),
        'T2 profits, households': (total('household.dividends'), 2367.6),
        'T2 profits, cons. firms': (net[c], 2208.4), 'T2 profits, cap. firms': (net[k], 312.8),
        'T2 profits, banks': (net[b], 179.1), 'T2 profits kept, cons. firms': (kept[c], 220.8),
        'T2 profits kept, cap. firms': (kept[k], 31.3), 'T2 profits kept, banks': (kept[b], 71.7),
        'T2 change of deposits, households': (h * total('household.deposits'), 600.8),
        'T2 change of deposits, cons. firms': (h * total(c + 'deposits'), 186.1),
        'T2 change of deposits, cap. firms': (h * total(k + 'deposits'), 37.2),
        'T2 change of deposits, banks': (h * total(b + 'deposits'), 824.1),
        'T2 change of reserves': (h * total(b + 'reserves'), 212.6),
        'T2 change of bonds, banks': (h * total(b + 'bonds'), 284.9),
        'T2 change of bonds, government': (h * public, 497.6),
        'T2 change of loans, cons. firms': (h * total(c + 'loans'), 388.5),
        'T2 change of loans, cap. firms': (h * total(k + 'loans'), 9.7),
        'T2 change of loans, banks': (h * total(b + 'loans'), 398.2)}


TABLE_3 = {'model.alpha_income': 0.38581, 'model.labor_productivity': 2, 'model.capital_labor_ratio': 6.4,
           'model.target_profit_rate': 0.04345, 'model.capital_ratio': 0.17996,
           'model.liquidity_ratio': 0.258026342, 'cg_firm.markup': 0.318857,
           'cg_firm.risk_aversion': 3.92245, 'kg_firm.risk_aversion': 21.51335}
