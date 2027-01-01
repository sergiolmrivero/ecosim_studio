"""Bank: Takes deposits, grants loans and buys bonds"""
from agents.equations.bank import BankEquations as equations
from agents.model_agent import ModelAgent


class Bank(ModelAgent):
    """Takes deposits, grants loans and buys bonds"""

    def start_run(self):
        """A bank is its own bank; the bonds that it holds are due in the first period."""
        super().start_run()
        self.bank = self
        self.ledger.open_loans('bonds', self, self.members('government')[0], self.bonds, self.economy.bond_rate)

    def prices_and_rates(self):
        """Event 4."""
        economy, banks = self.economy, self.members('bank')
        self.loan_income = 0.0

        def average(name):
            return sum(b.past(name) for b in banks) / len(banks)
        self.net_worth = equations.net_worth(
            self.past('loans'), self.past('bonds'), self.past('reserves'), self.past('deposits'),
            self.past('advances'))
        self.capital_ratio = equations.capital_ratio(self.past('loans'), self.net_worth)
        self.capital_target = equations.capital_target(economy.min_capital, average('capital_ratio'))
        self.liquidity_ratio = equations.liquidity_ratio(self.past('deposits'), self.past('reserves'))
        self.liquidity_target = equations.liquidity_target(economy.min_liquidity, average('liquidity_ratio'))
        random = self.simulation.random
        self.loan_rate = equations.loan_rate(
            self.capital_ratio, self.capital_target, average('loan_rate'), min(abs(random.gauss(0, economy.fn_spread)), 0.9))
        self.deposit_rate = equations.deposit_rate(
            self.liquidity_ratio, self.liquidity_target, average('deposit_rate'),
            min(abs(random.gauss(0, economy.fn_spread)), 0.9), economy.advance_rate)
        self.lending_limit = equations.lending_limit(self.net_worth, economy.min_capital, self.past('loans'))

    def credit_market_opens(self):
        """Event 7."""
        self.market('credit_market').place_offer(self, self.lending_limit, self.loan_rate)

    def grants(self, market, borrower, amount, rate):
        """The amount lent to a borrower who asks for ``amount``; 0 refuses."""
        duration, cash_flow = self.economy.duration, borrower.past('cash_flow')
        if borrower.type == 'ConsumptionFirm':
            self.cg_loan = equations.cg_loan(
                borrower.recovery_share, rate, borrower.risk_aversion, amount, cash_flow, duration)
            return self.cg_loan
        self.kg_loan = equations.kg_loan(amount, cash_flow, rate, duration, borrower.risk_aversion)
        return self.kg_loan

    def receive_interest(self, amount):
        """A borrower has paid interest."""
        self.loan_income += amount

    def advances_repaid(self):
        """Event 15."""
        central_bank = self.members('central_bank')[0]
        self.advance_cost = equations.advance_cost(self.economy.advance_rate, self.past('advances'))
        self.ledger.settle('advance_interest', self, central_bank, self.advance_cost)
        for advance in self.ledger.contracts('advances', borrower=self):
            self.ledger.repay('advance_repayment', advance)

    def accounts_closed(self):
        """Event 20."""
        economy = self.economy
        self.bond_income = equations.bond_income(economy.bond_rate, self.past('bonds'))
        self.deposit_cost = equations.deposit_cost(self.past('deposit_rate'), self.past('deposits'))
        self.profit = equations.profit(
            self.loan_income, self.bond_income, self.deposit_cost, self.advance_cost)
        self.taxes = equations.taxes(economy.tax, self.profit)
        self.dividends = equations.dividends(economy.bank_payout, economy.tax, self.profit)

    def tax_day(self):
        """Event 21."""
        government = self.members('government')[0]
        government.collect(self.ledger.settle('bank_tax', self, government, self.taxes).amount)

    def dividends_declared(self):
        """Event 24."""
        self.ledger.settle('bank_dividend_payment', self, self.members('dividend_fund')[0], self.dividends)

    def deposit_market_opens(self):
        """Event 26. Every bank accepts all deposits."""
        self.market('deposit_market').place_offer(
            self, sum(b.deposits for b in self.members('bank')), self.deposit_rate)

    def bond_plans(self):
        """Event 27."""
        self.bond_demand = equations.bond_demand(self.reserves, self.liquidity_target, self.deposits)

    def cash_advance_day(self):
        """Event 29."""
        self.advance_demand = equations.advance_demand(
            self.economy.min_liquidity, self.deposits, self.reserves)
        self.ledger.lend('new_advance', self.members('central_bank')[0], self, self.advance_demand,
                         self.economy.advance_rate)

    def traded(self, market, quantity, price, partner, bought):
        """The ledger has noted the loans, and the customers move their deposits."""
