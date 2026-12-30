"""Household: Offers one unit of labor, consumes, owns the firms in equal shares"""
from agents.equations.household import HouseholdEquations as equations
from agents.model_agent import ModelAgent


class Household(ModelAgent):
    """Offers one unit of labor, consumes, owns the firms in equal shares

    Variables:
        employed: 1 if employed, 0 if not [workers]
        income: Income [money]
        expected_price: Expected price [money/good]
        price_paid: Average price paid [money/good]
        planned_consumption: Planned consumption [goods]
        money: Money held by a household [money]
    """

    def labor_market_opens(self):
        """Event 2.
        Place the offer in the market labor_market.
        """
        self.employed = 0
        self.market('labor_market').place_offer(self, 1, self.economy.wage)

    def household_plans(self):
        """Event 5.
        Income: household.income
        Expected price: household.expected_price
        Planned consumption: household.planned_consumption
        """
        economy = self.economy
        self.income = equations.income(
            economy.wage, self.employed, self.total('firm', 'dividends', 1), economy.households)
        self.expected_price = equations.expected_price(
            self.past('expected_price'), self.past('price_paid'), economy.expectation_weight)
        self.planned_consumption = equations.planned_consumption(
            economy.propensity_income, self.income, economy.propensity_money,
            self.past('money'), self.expected_price)

    def goods_market_opens(self):
        """Event 6.
        Place the demand in the market goods_market.
        """
        self._bought = self._spent = 0.0
        self.market('goods_market').place_demand(self, self.planned_consumption)

    def traded(self, market, quantity, price, partner, bought):
        """Note the result of one trade."""
        if market == 'labor_market':
            self.employed = 1
        else:
            self._bought += quantity
            self._spent += price * quantity
            self.price_paid = self._spent / self._bought
