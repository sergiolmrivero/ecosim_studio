"""The 26 defects of the example document (SKL-02), planted one at a time in the correct benchmark model.

The numbers are those of the source review, section 5. ``plant`` edits the specification as a reader
of the document would write it down. The examples of a changed equation are removed: they were
calculated from the correct equation, and would give the defect away.

``codes`` are the checks of the program that report the defect: ``spec.check`` for the text of the model,
the calibration for its steady state (CA). ``READING`` marks what no program finds; there the test
only states that, and a Claude agent of the check stage must find it. Of 9, 23, 24 and 26 the program
finds the part that is planted here; the document has other gaps under the same number.
"""
import copy


def equation(data, name):
    return next(e for e in data['equations'] if e['id'] == name)


def variable(data, name):
    return next(v for v in data['variables'] if v['id'] == name)


def steady(data, output, number=0):
    """The steady-state equation of a variable."""
    return [e for e in data['equations'] if e['kind'] == 'steady_state' and e['output']['variable'] == output][number]


def replace(entry, old, new):
    """One change of a formula, wherever it stands in the equation."""
    found = 0
    for case in entry['cases']:
        for key in ('when', 'expression'):
            if old in case.get(key, ''):
                case[key] = case[key].replace(old, new)
                found += 1
    assert found, (entry['id'], old)
    entry['examples'] = []


def edit(name, old, new):
    return lambda data: replace(equation(data, name), old, new)


def edit_steady(output, old, new, number=0):
    return lambda data: replace(steady(data, output, number), old, new)


def remove(kind, name):
    def change(data):
        data[kind] = [x for x in data[kind] if x['id'] != name]
    return change


def without_rule(name):
    """The equation is missing, and so is its place in the order of events."""
    def change(data):
        remove('equations', name)(data)
        for phase in data['phases']:
            phase['actions'] = [a for a in phase['actions'] if a.get('ref') != name]
    return change


def undefined(name, old, new):
    """An input that refers to a variable that is not in the document."""
    def change(data):
        next(i for i in equation(data, name)['inputs'] if i.get('variable') == old)['variable'] = new
    return change


def reservation_wage(data):
    e = equation(data, 'household.reservation_wage')
    e['cases'][1]['when'] = f"{e['cases'][0]['when']} and {e['cases'][1]['when']}"
    e['examples'] = []


def itself(data):
    e = equation(data, 'goods_market.change_probability')
    e['inputs'].append({'name': 'probability', 'variable': e['output']['variable']})
    e['cases'], e['examples'] = [{'expression': 'probability'}], []


def own_rate(data):
    """The rate starts from the bank's own last rate; the average of the market is not used."""
    for e in (equation(data, 'bank.loan_rate'), equation(data, 'bank.deposit_rate')):
        for i in e['inputs']:
            if i.get('aggregate') == 'mean':
                i.pop('aggregate')
        e['examples'] = []


def exogenous(data):
    variable(data, 'household.deposit_interest')['determination'] = 'exogenous'


def no_value(data):
    variable(data, 'model.turnover')['initial'] = {'type': 'computed'}


def wages_received(data):
    """The government would get the wages that it pays."""
    payment = next(t for t in data['transactions'] if t['id'] == 'public_wages')
    for effect in payment['effects']:
        if effect['party'] == 'payer':
            effect['sign'] = -effect['sign']


def weekly(data):
    data['metadata']['period']['unit'] = 'week'


def swap(first, second):
    def change(data):
        phases = {p['id']: p for p in data['phases']}
        a, b = phases[first], phases[second]
        a['order'], b['order'] = b['order'], a['order']
        data['phases'].sort(key=lambda p: p['order'])
    return change


def both(*changes):
    def change(data):
        for c in changes:
            c(data)
    return change


def add_input(entry, name, variable_id, **more):
    entry['inputs'].append({'name': name, 'variable': variable_id, **more})


def age_of_capital(data):
    """1 minus an age in periods, instead of an age divided by the duration."""
    data['variables'].append({**copy.deepcopy(variable(data, 'cg_firm.capital')), 'id': 'cg_firm.capital_age',
                              'code_name': 'capital_age', 'symbol': 'age', 'unit': 'periods', 'nature': 'state',
                              'description': 'Average age of the machines', 'determination': 'exogenous'})
    e = equation(data, 'cg_firm.profit_rate')
    add_input(e, 'age', 'cg_firm.capital_age')
    replace(e, 'cash_flow / last_capital_value', 'cash_flow / (last_capital_value * (1 - age))')


def amortization(data):
    e = equation(data, 'cg_firm.amortization')
    add_input(e, 'capital', 'cg_firm.capital', lag=1)
    replace(e, '/ duration', '/ capital')


def balance_repaid(data):
    """The whole loan is subtracted, not the part that is repaid."""
    for firm in ('cg_firm', 'kg_firm'):
        e = equation(data, f'{firm}.cash_flow')
        add_input(e, 'last_loans', f'{firm}.loans', lag=1)
        replace(e, 'principal_due', 'last_loans')
        e = steady(data, f'{firm}.cash_flow')
        add_input(e, 'last_loans', f'{firm}.loans', lag=1)
        replace(e, 'past20_new_loan / duration', 'last_loans')


def deposit_interest(data):
    for firm in ('cg_firm', 'kg_firm'):
        e = steady(data, f'{firm}.profit')
        add_input(e, 'deposits', f'{firm}.deposits')
        add_input(e, 'growth', 'model.growth_rate')
        replace(e, 'deposit_rate * last_deposits', 'deposit_rate * deposits * (1 - growth)')


def average_unused(data):
    """The average rate of the market is defined, but each bank starts from its own rate."""
    own_rate(data)
    data['variables'].append({**copy.deepcopy(variable(data, 'bank.loan_rate')), 'id': 'bank.average_loan_rate',
                              'code_name': 'average_loan_rate', 'symbol': 'ibar',
                              'description': 'Average rate on loans'})
    data['equations'].append({
        **copy.deepcopy(equation(data, 'bank.loan_rate')), 'id': 'bank.average_loan_rate',
        'name': 'Average rate on loans', 'kind': 'definition', 'output': {'variable': 'bank.average_loan_rate'},
        'inputs': [{'name': 'mean_last_loan_rate', 'lag': 1, 'over': 'bank', 'aggregate': 'mean',
                    'variable': 'bank.loan_rate'}],
        'cases': [{'expression': 'mean_last_loan_rate'}], 'examples': []})
    phase = next(p for p in data['phases'] if any(a.get('ref') == 'bank.loan_rate' for a in p['actions']))
    phase['actions'].append({'uses': 'equation', 'ref': 'bank.average_loan_rate', 'actor': 'bank'})


def bonds_without_price(data):
    """Bonds are counted, but their interest is an amount of money."""
    variable(data, 'bank.bonds')['unit'] = 'bonds'


LOANS = ('cg_firm.loans', 'kg_firm.loans')
READING = ()
DEFECTS = [  # number, what, plant, item that the finding names, codes of the program
    (1, 'Labor demand divides by utilization',
     edit('cg_firm.labor_demand', 'desired_utilization * last_capital / capital_labor_ratio',
          'last_capital / (desired_utilization * capital_labor_ratio)'), 'cg_firm.labor_demand', READING),
    (2, 'Both cases of the reservation wage need more than two periods', reservation_wage,
     'household.reservation_wage', ('CS-05',)),
    (3, 'Public wages with the wrong sign, no profit of the central bank',
     both(edit('government.bond_issue', '+ wage_bill', '- wage_bill'),
          edit('government.bond_issue', ' - central_bank_profit', '')), 'government.bond_issue', READING),
    (4, 'Age of capital not divided by its duration', age_of_capital, 'cg_firm.profit_rate', ('CS-07',)),
    (5, 'Amortization divided by the batch', amortization, 'cg_firm.amortization', ('CS-07',)),
    (6, 'Price of capital with 1 - markup', edit_steady('kg_firm.price', '1 + kg_markup', '1 - kg_markup'),
     'kg_firm.risk_aversion', ('CA-03',)),
    (7, 'Switching probability defined by itself', itself, 'goods_market.change_probability', ('CS-03',)),
    (8, 'A period is called a week', weekly, 'period', READING),
    (9, 'A parameter without a value', no_value, 'model.turnover', ('ST-01', 'CS-16')),
    (10, 'Capital goods bought after consumption goods', swap('capital_market_opens', 'goods_market_opens'),
     'capital_market_opens', READING),
    (11, 'Two names for one parameter', None, None, READING),
    (12, 'Cash flow subtracts the outstanding loan', balance_repaid, 'cg_firm.risk_aversion', ('CA-03',)),
    (13, 'Average rate defined but unused', average_unused, 'bank.average_loan_rate', READING),
    (14, 'Interest on deposits discounted by 1 - g', deposit_interest, 'cg_firm.profit', READING),
    (15, 'Loans without growth factor', both(*(edit_steady(f, ' - last_deposits', '') for f in LOANS)),
     'cg_firm.risk_aversion', ('CA-03',)),
    (16, 'Wealth of households with the wrong sign of dividends',
     edit_steady('household.deposits', '- last_dividends + dividends', '+ last_dividends - dividends'),
     'bank.bonds', ('CA-03',)),
    (17, 'Income minus the unemployment benefit', edit_steady('household.net_income', '+ dole', '- dole'),
     'household.deposits', ('CA-03',)),
    (18, 'Bonds minus the unemployment benefit', edit_steady('government.bonds', '+ dole', '- dole'),
     'bank.reserves', ('CA-03',)),
    (19, 'Sum up to a symbol without meaning', undefined('cg_firm.amortization', 'model.duration', 'model.k'),
     'cg_firm.amortization', ('ST-01',)),
    (20, 'Spending for investment not defined',
     undefined('cg_firm.credit_demand', 'cg_firm.planned_investment_cost', 'cg_firm.spending_for_investment'),
     'cg_firm.credit_demand', ('ST-01',)),
    (21, 'One symbol with several meanings', None, None, READING),
    (22, 'Given from outside and determined inside', exogenous, 'household.deposit_interest', ('CS-17',)),
    (23, 'No rule for the bonds that banks want', without_rule('bank.bond_demand'), 'bank.bond_demand', ('CS-15',)),
    (24, 'Interest on bonds without their price', bonds_without_price, 'bank.bond_income', ('CS-07',)),
    (25, 'Bibliography on the computer of the author', None, None, ('IN-03',)),
    (26, 'A random variable without parameters',
     lambda data: variable(data, 'model.fn_spread').update(initial={'type': 'computed'}), 'model.fn_spread',
     ('ST-01', 'CS-16'))]
