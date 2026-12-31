"""A small economy with banks, loans and bankruptcies (test helper).

Not a serious model: firms pay wages, households spend a part of their deposits
at random firms, and firms borrow. It is unstable on purpose, so that firms and
banks go bankrupt often.
"""
from ecosim_studio import generate, spec, validation
from ecosim_studio.project import SPEC, digest, record_approval, write_json

SURE = {'status': 'confirmed', 'confidence': 'high'}
SIZES = {'household': 20, 'cg_firm': 6, 'kg_firm': 2, 'bank': 2, 'central_bank': 1}
FIRMS = ('cg_firm', 'kg_firm')
VALUES = {'model.wages': 12.0, 'model.wage_spread': 6.0, 'model.spending': 0.4,
          'model.cushion': 15.0, 'model.loan_duration': 5, 'model.recovery': 0.5,
          'model.bank_capital': 0.06, 'model.service': 1,
          'household.deposits': 10.0, 'cg_firm.deposits': 8.0, 'cg_firm.loans': 10.0,
          'cg_firm.machines': 12.0, 'kg_firm.deposits': 8.0, 'kg_firm.loans': 10.0,
          'bank.loans': 40.0, 'bank.deposits_liability': 132.0, 'bank.reserves': 95.0,
          'bank.rate': 0.02, 'central_bank.reserves_liability': 190.0}


def effect(party, instrument, side, sign, **more):
    return {'party': party, 'instrument': instrument, 'side': side, 'sign': sign, **more}


MOVE = [effect('payer', 'deposits', 'asset', -1), effect('payer_bank', 'deposits', 'liability', -1),
        effect('receiver', 'deposits', 'asset', 1), effect('receiver_bank', 'deposits', 'liability', 1),
        effect('payer_bank', 'reserves', 'asset', -1, only_if='different_banks'),
        effect('receiver_bank', 'reserves', 'asset', 1, only_if='different_banks')]


def transaction(name, payer, receiver, kind='payment', effects=None, shortage='pay_available',
                amount='model.wages', **more):
    return {'id': name, 'label': name.replace('_', ' ').capitalize(), 'kind': kind,
            'payer': list(payer), 'receiver': list(receiver), 'amount': amount,
            'instrument': 'deposits', 'flow_row': name, 'effects': effects or MOVE,
            'if_insufficient_funds': shortage, 'provenance': SURE, **more}


def description(values=None, sizes=None, periods=400, rules=True):
    """The specification. ``values`` and ``sizes`` replace those above."""
    values, sizes = {**VALUES, **(values or {})}, {**SIZES, **(sizes or {})}

    def agent(name, prefix, **more):
        return {'id': name, 'class_name': ''.join(w.title() for w in name.split('_')), 'prefix': prefix,
                'sector': name, 'population': {'value': sizes[name]}, 'provenance': SURE, **more}

    def variable(name, value):
        owner, code = name.split('.')
        account = {'loans': ('loans', 'asset' if owner == 'bank' else 'liability'),
                   'machines': ('machines', 'asset')}.get(code)
        stock = owner != 'model' and code != 'rate'
        return {'id': name, 'kind': 'parameter' if owner == 'model' else 'variable', 'owner': owner,
                'code_name': code, 'symbol': 'x', 'description': name, 'unit': 'money' if stock else '1',
                'nature': 'stock' if stock else 'rate', 'timing': 'end_of_period' if stock else 'constant',
                'determination': 'endogenous' if stock and code != 'machines' else 'exogenous', 'observed': stock,
                'initial': {'type': 'constant', 'value': value}, 'provenance': SURE,
                **({'calibration_class': 'free'} if owner == 'model' else {}),
                **({'balance_sheet': {'instrument': account[0], 'side': account[1]}} if account else {})}
    loan = {'claims': 'loans', 'write_off': 'bad_debt', 'when': ['payment_missed', 'negative_net_worth']}
    sale = {'owners': ['household'], 'rescue': 'machine_sale', 'repayment': 'loan_repayment',
            'collateral': {'instrument': 'machines', 'recovery': 'model.recovery'}}
    bail_in = {'when': ['negative_net_worth'], 'claims': 'deposits', 'write_off': 'deposit_cut',
               'capital_ratio': {'ratio': 'model.bank_capital', 'assets': 'loans'}}
    rule = (lambda r: {'bankruptcy': r}) if rules else (lambda r: {})

    def phase(name, kind, actors, *payments):
        return {'id': name, 'kind': kind, 'actors': actors, 'provenance': SURE,
                'actions': [{'uses': 'transaction', 'ref': p} for p in payments]}
    phases = [phase('loans_granted', 'market', ['credit_market']),
              phase('wage_day', 'agents', list(FIRMS), 'wage_payment'),
              phase('shopping', 'agents', ['household'], 'purchase'),
              phase('debt_service', 'agents', list(FIRMS), 'loan_interest', 'loan_repayment')]
    if rules:
        phases += [phase('firms_fail', 'accounting', list(FIRMS)),
                   phase('banks_fail', 'accounting', ['bank'])]
    grant = [effect('payer', 'loans', 'asset', 1), effect('receiver', 'loans', 'liability', 1), *MOVE[2:]]
    # the bank of the lender is the lender itself
    interest = [effect('payer', 'deposits', 'asset', -1), effect('payer_bank', 'deposits', 'liability', -1),
                *MOVE[4:]]
    return {
        'schema_version': '1.0', 'metadata': {
            'model_id': 'credit_economy', 'name': 'Credit economy', 'language': 'en', 'documents': [],
            'period': {'unit': 'quarter', 'provenance': SURE}},
        'agents': [agent('household', 'HH'), agent('cg_firm', 'CF', base='firm', **rule({**loan, **sale})),
                   agent('kg_firm', 'KF', base='firm', **rule(loan)), agent('bank', 'BK', **rule(bail_in)),
                   agent('central_bank', 'CB')],
        'variables': [variable(n, v) for n, v in values.items()], 'equations': [],
        'instruments': [
            {'id': 'deposits', 'label': 'Deposits', 'kind': 'financial',
             'holders': ['household', *FIRMS], 'issuers': ['bank']},
            {'id': 'loans', 'label': 'Loans', 'kind': 'financial', 'holders': ['bank'],
             'issuers': list(FIRMS), 'contract': {'duration': 'model.loan_duration'}},
            {'id': 'reserves', 'label': 'Reserves', 'kind': 'financial', 'holders': ['bank'],
             'issuers': ['central_bank']},
            {'id': 'machines', 'label': 'Machines', 'kind': 'real', 'holders': ['cg_firm'],
             'valuation': 'purchase price'}],
        'transactions': [
            transaction('new_loan', ['bank'], FIRMS, 'credit', grant, 'overdraft', 'quantity'),
            transaction('wage_payment', FIRMS, ['household'], shortage='default'),
            transaction('purchase', ['household'], FIRMS),
            transaction('loan_interest', FIRMS, ['bank'], effects=interest, shortage='default'),
            transaction('loan_repayment', FIRMS, ['bank'], 'credit', [
                effect('payer', 'loans', 'liability', -1), effect('receiver', 'loans', 'asset', -1),
                *interest], 'default')] + ([
            transaction('machine_sale', ['household'], ['cg_firm'], amount='bankruptcy',
                        payer_account='capital', receiver_account='capital'),
            transaction('bad_debt', ['bank'], FIRMS, 'write_off', [
                effect('payer', 'loans', 'asset', -1), effect('receiver', 'loans', 'liability', -1)],
                amount='bankruptcy'),
            transaction('deposit_cut', ['household', *FIRMS], ['bank'], 'write_off', [
                effect('payer', 'deposits', 'asset', -1), effect('receiver', 'deposits', 'liability', -1)],
                amount='bankruptcy')] if rules else []),
        'markets': [{'id': 'credit_market', 'class_name': 'CreditMarket', 'space_name': 'Credit_Market',
                     'good': 'credit', 'demand_side': list(FIRMS), 'supply_side': ['bank'],
                     'matching': {'rule': 'best_price', 'partners_observed': 2},
                     'price_rule': 'posted_by_supplier', 'settlement': ['new_loan'], 'provenance': SURE}],
        'phases': [{'order': n, **p} for n, p in enumerate(phases, 1)],
        'scenarios': [{'id': 'baseline', 'name': 'Baseline', 'baseline': True, 'runs': 2,
                       'periods': periods, 'seed': 5}],
        'issues': [], 'approval': {'state': 'draft'}}


FIRM = '''
    def start_run(self):
        super().start_run()
        banks = self.members('bank')
        self.bank = banks[self.members(OWN).index(self) % len(banks)]
        self.ledger.open_loans('loans', self.bank, self, self.loans, self.bank.rate)

    def loans_granted(self):
        self.market('credit_market').place_demand(self, max(self.economy.cushion - self.deposits, 0))

    def wage_day(self):
        spread = self.economy.wage_spread
        amount = max(self.economy.wages + self.simulation.random.uniform(-spread, spread), 0)
        self.ledger.settle('wage_payment', self, self.simulation.random.choice(self.members('household')), amount)

    def debt_service(self):
        if self.economy.service:
            for loan in self.ledger.contracts('loans', borrower=self):
                self.ledger.settle('loan_interest', self, loan.lender, loan.rate * loan.outstanding)
                self.ledger.repay('loan_repayment', loan)
'''
BODIES = {
    'household': '''
    def start_run(self):
        super().start_run()
        banks = self.members('bank')
        self.bank = banks[self.members('household').index(self) % len(banks)]

    def shopping(self):
        seller = self.simulation.random.choice(self.members('cg_firm') + self.members('kg_firm'))
        self.ledger.settle('purchase', self, seller, max(self.economy.spending * self.deposits, 0))
''',
    'cg_firm': FIRM.replace('OWN', "'cg_firm'"), 'kg_firm': FIRM.replace('OWN', "'kg_firm'"),
    'bank': '''
    def start_run(self):
        super().start_run()
        self.bank = self

    def loans_granted(self):
        self.market('credit_market').place_offer(self, 1000.0, self.rate)

    def grants(self, market, borrower, amount, rate):
        return amount if borrower.loans < 60 else 0
''',
    'central_bank': '\n    pass\n'}


def project(target, **choices):
    """A complete project that can be run."""
    target.mkdir(parents=True)
    data = description(**choices)
    write_json(target / SPEC, data)
    spec.approve(target, 'Test', spec.content_hash(data))
    generate.write_configuration(target)
    generate.write_skeleton(target)
    for agent in data['agents']:
        path = target / f'agents/{agent["id"]}.py'
        text = path.read_text(encoding='utf-8')
        head = text[:text.index(f'class {agent["class_name"]}')]
        path.write_text(f'{head}class {agent["class_name"]}(ModelAgent):\n{BODIES[agent["id"]]}',
                        encoding='utf-8')
    record_approval(target, 'first_run', validation.imported_modules(target, None), 'Test')
    return target
