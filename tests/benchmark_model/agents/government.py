"""Government: Employs workers, taxes, pays benefits and issues bonds"""
from agents.equations.government import GovernmentEquations as equations
from agents.model_agent import ModelAgent


class Government(ModelAgent):
    """Employs workers, taxes, pays benefits and issues bonds"""

    def start_run(self):
        super().start_run()
        self._staff = self.market('labor_market').first_staff(self)

    def staff_changes(self):
        """Event 2."""
        self.tax_revenue = 0.0
        self.leavers = equations.leavers(self.economy.turnover, self.past('workers'))
        self.vacancies = equations.vacancies(self.economy.public_servants, self.past('workers'), self.leavers)
        self.simulation.random.shuffle(self._staff)
        for _ in range(self.leavers):
            self._staff.pop().leave_job()
        self.workers = len(self._staff)

    def labor_market_opens(self):
        """Event 8."""
        self.market('labor_market').place_demand(self, self.vacancies)

    def public_debt_service(self):
        """Event 14. The account is overdrawn until the new bonds are sold."""
        self.bond_interest = equations.bond_interest(self.economy.bond_rate, self.past('bonds'))
        for bond in self.ledger.contracts('bonds', borrower=self):
            private = bond.lender.type == 'Bank'
            self.ledger.settle('bank_bond_interest' if private else 'central_bank_bond_interest',
                               self, bond.lender, bond.rate * bond.outstanding)
            self.ledger.repay('bank_bond_repayment' if private else 'central_bank_bond_repayment', bond)

    def wage_day(self):
        """Event 18."""
        self.wage_bill = 0.0
        for worker in self._staff:
            paid = self.ledger.settle('public_wages', self, worker, worker.wage_income).amount
            worker.receive_wage(paid)
            self.wage_bill += paid

    def dole_day(self):
        """Event 19."""
        self.dole_paid = 0.0
        for worker in self.members('household'):
            if worker.unemployed:
                self.dole_paid += self.ledger.settle('dole_payment', self, worker, worker.benefit).amount

    def collect(self, amount):
        """A tax has been paid."""
        self.tax_revenue += amount

    def bond_plans(self):
        """Event 27."""
        self.bond_issue = equations.bond_issue(
            self.past('bonds'), self.bond_interest, self.wage_bill, self.dole_paid, self.tax_revenue,
            self.members('central_bank')[0].profit)

    def bonds_sold(self):
        """Event 28."""
        self.placed_share = equations.placed_share(self.total('bank', 'bond_demand'), self.bond_issue)
        rate, left = self.economy.bond_rate, self.bond_issue
        for bank in self.members('bank'):
            amount = min(self.placed_share * bank.bond_demand, left)
            self.ledger.lend('bank_bond_purchase', bank, self, amount, rate)
            left -= amount
        self.ledger.lend('central_bank_bond_purchase', self.members('central_bank')[0], self, max(left, 0), rate)

    def traded(self, market, quantity, price, partner, bought):
        """A worker has been hired."""
        self._staff.append(partner)
        self.workers = len(self._staff)
