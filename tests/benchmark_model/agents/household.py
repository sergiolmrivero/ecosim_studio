"""Household: Works, consumes, holds deposits and owns firms and banks"""
from agents.equations.household import HouseholdEquations as equations
from agents.model_agent import ModelAgent


class Household(ModelAgent):
    """Works, consumes, holds deposits and owns firms and banks"""

    def start_run(self):
        """The deposit bank and the employer at the start; who has no job lost it one period ago."""
        super().start_run()
        self.bank = self.market('deposit_market').first_bank(self)
        self._employer = self.market('labor_market').first_employer(self)
        self.unemployed = 1 if self._employer is None else 0
        self.remember('unemployed', [self.unemployed, 0, 0, 0])

    def leave_job(self):
        """The employer tells the worker that the job has ended."""
        self._employer = None

    def wage_claims(self):
        """Event 3."""
        economy, labor = self.economy, self.market('labor_market')
        self.reservation_wage = equations.reservation_wage(
            sum(self.past_values('unemployed', 4)), self.past('reservation_wage'),
            min(abs(self.simulation.random.gauss(0, economy.fn_spread)), 0.9), labor.past('unemployment_rate'),
            economy.unemployment_threshold)
        self.expected_price = equations.expected_price(
            self.past('expected_price'), economy.expectation_weight, self.past('price_paid'))

    def labor_market_opens(self):
        """Event 8. Unemployed workers offer their work."""
        self.unemployed = 0
        if self._employer is None:
            self.unemployed = 1
            self.market('labor_market').place_offer(self, 1, self.reservation_wage)

    def consumption_plans(self):
        """Event 11."""
        economy = self.economy
        self.wage_income = 0.0 if self.unemployed else self.reservation_wage
        self.wage_received = 0.0
        self.deposit_interest = equations.deposit_interest(
            self.bank.past('deposit_rate'), self.past('deposits'))
        self.benefit = equations.benefit(
            economy.dole, self.market('labor_market').average_wage, self.unemployed)
        self.gross_income = equations.gross_income(
            self.wage_income, self.deposit_interest, self.past('dividends'))
        self.net_income = equations.net_income(economy.tax, self.gross_income, self.benefit)
        self.consumption_demand = equations.consumption_demand(
            economy.alpha_income, self.net_income, economy.alpha_wealth, self.past('deposits'),
            self.expected_price)

    def goods_market_opens(self):
        """Event 12."""
        self.consumption = self._spent = 0.0
        self.market('goods_market').place_demand(self, self.consumption_demand)

    def deposit_interest_day(self):
        """Event 17. The bank pays interest on the deposits of last period."""
        self.ledger.settle('deposit_interest', self.bank, self, self.deposit_interest)

    def receive_wage(self, amount):
        """The employer tells the worker how much was paid."""
        self.wage_received += amount

    def tax_day(self):
        """Event 21. The benefit is not taxed."""
        self.taxes = equations.taxes(
            self.economy.tax, self.wage_received, self.deposit_interest, self.past('dividends'))
        government = self.members('government')[0]
        government.collect(self.ledger.settle('income_tax', self, government, self.taxes).amount)

    def receive_dividends(self, amount):
        self.dividends = amount

    def deposit_market_opens(self):
        """Event 26."""
        self.market('deposit_market').place_demand(self, self.deposits)

    def traded(self, market, quantity, price, partner, bought):
        """Note the result of one trade."""
        if market == 'labor_market':
            self.unemployed, self._employer = 0, partner
        elif market == 'goods_market':
            self.consumption += quantity
            self._spent += price * quantity
            self.price_paid = self._spent / self.consumption
        elif partner is not self.bank:
            self.ledger.settle('deposit_transfer', self.bank, partner, self.deposits)
            self.bank = partner
