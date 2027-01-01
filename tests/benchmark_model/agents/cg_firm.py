"""ConsumptionFirm: Produces consumption goods with labor and capital"""
from agents.equations.cg_firm import CgFirmEquations as equations
from agents.model_agent import ModelAgent
from utils.vintages import vintages


class ConsumptionFirm(ModelAgent):
    """Produces consumption goods with labor and capital"""

    def start_run(self):
        """Workers, deposit bank, and the loans of the last periods."""
        super().start_run()
        self.bank = self.market('deposit_market').first_bank(self)
        self._staff = self.market('labor_market').first_staff(self)
        self.ledger.open_loans('loans', self.market('credit_market').first_bank(self), self, self.loans,
                               self.economy.loan_rate, self.economy.growth_rate)
        batches = vintages(self.capital_value, int(self.economy.duration), self.economy.growth_rate)
        self.remember('investment_cost', [cost for _, cost, _ in batches])

    def production_plans(self):
        """Event 1."""
        economy = self.economy
        self.expected_sales = equations.expected_sales(
            self.past('expected_sales'), economy.expectation_weight, self.past('sales'))
        self.desired_output = equations.desired_output(
            self.expected_sales, economy.inventory_ratio, self.past('inventories'))
        self.desired_utilization = equations.desired_utilization(
            self.past('capital'), self.desired_output, economy.capital_productivity)
        self.labor_demand = equations.labor_demand(
            self.desired_utilization, self.past('capital'), economy.capital_labor_ratio)

    def staff_changes(self):
        """Event 2. Who leaves is chosen at random."""
        self.leavers = equations.leavers(self.economy.turnover, self.past('workers'))
        self.dismissed = equations.dismissed(self.past('workers'), self.leavers, self.labor_demand)
        self.vacancies = equations.vacancies(self.labor_demand, self.past('workers'), self.leavers)
        self.simulation.random.shuffle(self._staff)
        for _ in range(self.leavers + self.dismissed):
            self._staff.pop().leave_job()
        self.workers = len(self._staff)

    def prices_and_rates(self):
        """Event 4."""
        economy = self.economy
        self.expected_wage = equations.expected_wage(
            self.past('expected_wage'), economy.expectation_weight, self.past('average_wage'))
        self.markup = equations.markup(
            self.past('inventories'), economy.inventory_ratio, self.past('sales'), self.past('markup'),
            min(abs(self.simulation.random.gauss(0, economy.fn_spread)), 0.9))
        self.price = equations.price(
            self.markup, self.expected_wage, economy.capital_productivity, economy.capital_labor_ratio)

    def investment_plans(self):
        """Event 5."""
        economy = self.economy
        self.desired_growth = equations.desired_growth(
            economy.profit_weight, self.past('profit_rate'), economy.target_profit_rate,
            economy.utilization_weight, self.desired_utilization, economy.utilization)
        self.desired_investment = equations.desired_investment(
            self.past('investment', 20), self.desired_growth, self.past('capital'))

    def capital_market_opens(self):
        """Event 6. Machines are only ordered here; they are paid when they are delivered."""
        self._orders, self.planned_investment_cost = [], 0.0
        self.market('capital_market').place_demand(self, self.desired_investment)

    def credit_market_opens(self):
        """Event 7."""
        economy = self.economy
        self.new_loan = 0.0
        self.expected_profit = equations.expected_profit(
            self.past('expected_profit'), economy.expectation_weight, self.past('profit'))
        self.expected_dividends = equations.expected_dividends(
            economy.payout, economy.tax, self.expected_profit)
        self.expected_cash_flow = equations.expected_cash_flow(
            self.past('expected_cash_flow'), economy.expectation_weight, self.past('cash_flow'))
        self.credit_demand = equations.credit_demand(
            self.planned_investment_cost, self.expected_dividends, economy.liquidity, self.expected_wage,
            self.labor_demand, self.expected_cash_flow, self.past('deposits'))
        self.recovery_share = equations.recovery_share(
            self.loans, economy.haircut, self.past('capital_value'))
        self.market('credit_market').place_demand(self, self.credit_demand)

    def labor_market_opens(self):
        """Event 8."""
        self.market('labor_market').place_demand(self, self.vacancies)

    def production_day(self):
        """Event 9."""
        economy = self.economy
        if self._staff:
            self.average_wage = sum(w.reservation_wage for w in self._staff) / self.workers
        self.wage_bill = equations.wage_bill(self.average_wage, self.workers)
        self.output = equations.output(
            self.desired_output, self.workers, economy.capital_labor_ratio, economy.capital_productivity,
            self.past('capital'))
        self.amortization = equations.amortization(
            sum(self.past_values('investment_cost', 20)), economy.duration)
        self.unit_cost = equations.unit_cost(
            self.output, self.wage_bill, self.amortization, self.past('unit_cost'))

    def capital_delivery(self):
        """Event 10. The supplier may have produced less than was ordered."""
        self.investment_budget = equations.investment_budget(
            self.planned_investment_cost, self.credit_demand, self.new_loan)
        self.investment = self.investment_cost = 0.0
        for supplier, quantity, price in self._orders:
            left = max(self.investment_budget - self.investment_cost, 0)
            amount = min(quantity * price, left, supplier.available() * price)
            paid = self.ledger.settle('capital_purchase', self, supplier, amount).amount
            supplier.deliver(paid / price, paid)
            self.investment += paid / price
            self.investment_cost += paid
        self.capital = equations.capital(
            self.past('capital'), self.investment, self.past('investment', 20))
        self.capital_value = equations.capital_value(
            self.past('capital_value'), self.investment_cost, self.amortization)

    def goods_market_opens(self):
        """Event 12."""
        self.sales = self.revenue = 0.0
        self.market('goods_market').place_offer(self, self.past('inventories') + self.output, self.price)

    def debt_service(self):
        """Event 13. The first payment for a new loan is due in the next period."""
        self.interest_due = self.principal_due = 0.0
        for loan in self.ledger.contracts('loans', borrower=self):
            if loan.age:
                interest, principal = loan.rate * loan.outstanding, loan.instalment
                self.interest_due += interest
                self.principal_due += principal
                loan.lender.receive_interest(
                    self.ledger.settle('loan_interest', self, loan.lender, interest).amount)
                self.ledger.repay('loan_repayment', loan)

    def deposit_interest_day(self):
        """Event 17."""
        self.deposit_interest = equations.deposit_interest(
            self.bank.past('deposit_rate'), self.past('deposits'))
        self.ledger.settle('deposit_interest', self.bank, self, self.deposit_interest)

    def wage_day(self):
        """Event 18."""
        for worker in self._staff:
            worker.receive_wage(self.ledger.settle('wage_payment', self, worker, worker.wage_income).amount)

    def accounts_closed(self):
        """Event 20."""
        economy = self.economy
        self.inventories = equations.inventories(self.past('inventories'), self.output, self.sales)
        self.profit = equations.profit(
            self.revenue, self.deposit_interest, self.inventories, self.unit_cost, self.past('inventories'),
            self.past('unit_cost'), self.wage_bill, self.interest_due, self.amortization)
        self.taxes = equations.taxes(economy.tax, self.profit)
        self.dividends = equations.dividends(economy.payout, economy.tax, self.profit)
        self.cash_flow = equations.cash_flow(
            self.profit, self.taxes, self.amortization, self.inventories, self.unit_cost, self.past('inventories'),
            self.past('unit_cost'), self.principal_due)
        self.profit_rate = equations.profit_rate(self.past('capital_value'), self.cash_flow)

    def tax_day(self):
        """Event 21."""
        government = self.members('government')[0]
        government.collect(self.ledger.settle('profit_tax', self, government, self.taxes).amount)

    def dividends_declared(self):
        """Event 24."""
        self.ledger.settle('dividend_payment', self, self.members('dividend_fund')[0], self.dividends)

    def deposit_market_opens(self):
        """Event 26."""
        self.market('deposit_market').place_demand(self, self.deposits)

    def traded(self, market, quantity, price, partner, bought):
        """Note the result of one trade."""
        if market == 'labor_market':
            self._staff.append(partner)
            self.workers = len(self._staff)
        elif market == 'credit_market':
            self.new_loan += quantity
        elif market == 'capital_market':
            self._orders.append((partner, quantity, price))
            self.planned_investment_cost += price * quantity
        elif market == 'goods_market':
            self.sales += quantity
            self.revenue += price * quantity
        elif partner is not self.bank:
            self.ledger.settle('deposit_transfer', self.bank, partner, self.deposits)
            self.bank = partner
