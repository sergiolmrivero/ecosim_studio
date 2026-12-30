"""Firm: Hires workers, produces and sells the consumption good"""
from agents.equations.firm import FirmEquations as equations
from agents.model_agent import ModelAgent


class Firm(ModelAgent):
    """Hires workers, produces and sells the consumption good

    Variables:
        expected_sales: Expected sales [goods]
        planned_output: Planned output [goods]
        workers_wanted: Workers wanted [workers]
        affordable_workers: Workers a firm can pay with the money it holds [workers]
        workers: Workers employed [workers]
        output: Output [goods]
        price: Price [money/good]
        sales: Sales [goods]
        inventories: Inventories [goods]
        unit_cost: Unit labor cost, the value of one good in inventories [money/good]
        dividends: Dividends [money]
        dividend_share: Dividend paid to each household [money]
        money: Money held by a firm [money]
    """

    def firm_plans(self):
        """Event 1.
        Expected sales: firm.expected_sales
        Planned output: firm.planned_output
        Workers wanted: firm.workers_wanted
        Price: firm.price
        Unit labor cost: firm.unit_cost
        Hiring limit: firm.affordable_workers
        """
        economy = self.economy
        self.expected_sales = equations.expected_sales(
            self.past('expected_sales'), self.past('sales'), economy.expectation_weight)
        self.planned_output = equations.planned_output(
            self.expected_sales, economy.inventory_ratio, self.past('inventories'))
        self.workers_wanted = equations.workers_wanted(self.planned_output, economy.productivity)
        self.price = equations.price(economy.markup, economy.wage, economy.productivity)
        self.unit_cost = equations.unit_cost(economy.wage, economy.productivity)
        self.affordable_workers = equations.affordable_workers(
            self.past('money'), economy.wage)

    def labor_market_opens(self):
        """Event 2.
        Place the demand in the market labor_market.
        """
        self.workers = 0
        self._employees = []
        self.market('labor_market').place_demand(
            self, min(self.workers_wanted, self.affordable_workers))

    def production(self):
        """Event 3.
        Output: firm.output
        """
        self.output = equations.output(self.economy.productivity, self.workers)

    def wage_day(self):
        """Event 4.
        Payment "Wages": wage_payment
        """
        for employee in self._employees:
            self.ledger.settle('wage_payment', self, employee, self.economy.wage)

    def goods_market_opens(self):
        """Event 6.
        Place the offer in the market goods_market.
        """
        self.sales = 0.0
        self.market('goods_market').place_offer(
            self, self.past('inventories') + self.output, self.price)

    def firm_closing(self):
        """Event 7.
        Inventories: firm.inventories
        Dividends: firm.dividends
        Dividend of each household: firm.dividend_share
        Payment "Dividends": dividend_payment
        """
        self.inventories = equations.inventories(
            self.past('inventories'), self.output, self.sales)
        self.dividends = equations.dividends(
            self.price, self.sales, self.economy.wage, self.workers)
        self.dividend_share = equations.dividend_share(self.dividends, self.economy.households)
        for owner in self.members('household'):
            self.ledger.settle('dividend_payment', self, owner, self.dividend_share)

    def traded(self, market, quantity, price, partner, bought):
        """Note the result of one trade."""
        if market == 'labor_market':
            self.workers += quantity
            self._employees.append(partner)
        else:
            self.sales += quantity
