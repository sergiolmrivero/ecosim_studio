"""Equations: household."""
import math  # noqa: F401

from agents.equations.base import Equations
from utils.rounding import ceil, floor  # noqa: F401


class HouseholdEquations(Equations):
    """Equations of the specification, one function each."""

    @staticmethod
    def income(wage, employed, last_dividends, households):
        r"""Income.

            y_{ht}=w\,e_{ht}+\frac{1}{H}\sum_{f}Div_{ft-1}

        wage: Wage [money/worker]
        employed: 1 if employed, 0 if not [workers]
        last_dividends: Dividends, last period, sum over all firms [money]
        households: Households [1]

        Equation: household.income
        """
        return wage * employed + last_dividends / households

    @staticmethod
    def expected_price(last_expected, last_price, weight):
        r"""Expected price.

            p^e_{ht}=p^e_{ht-1}+\lambda\,(p_{ht-1}-p^e_{ht-1})

        last_expected: Expected price, last period [money/good]
        last_price: Average price paid, last period [money/good]
        weight: Weight of last error [1]

        Equation: household.expected_price
        """
        return last_expected + weight * (last_price - last_expected)

    @staticmethod
    def planned_consumption(propensity_income, income, propensity_money, last_money, expected_price):
        r"""Planned consumption.

            c^D_{ht}=\frac{\alpha_1y_{ht}+\alpha_2M_{ht-1}}{p^e_{ht}}

        propensity_income: Consumption out of income [1]
        income: Income [money]
        propensity_money: Consumption out of money [1]
        last_money: Money held by a household, last period [money]
        expected_price: Expected price [money/good]

        Equation: household.planned_consumption
        """
        planned_spending = propensity_income * income + propensity_money * last_money
        return planned_spending / expected_price
