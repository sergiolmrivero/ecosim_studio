"""Equations: firm."""
import math  # noqa: F401

from agents.equations.base import Equations
from utils.rounding import ceil, floor  # noqa: F401


class FirmEquations(Equations):
    """Equations of the specification, one function each."""

    @staticmethod
    def expected_sales(last_expected, last_sales, weight):
        r"""Expected sales.

            s^e_{ft}=s^e_{ft-1}+\lambda\,(s_{ft-1}-s^e_{ft-1})

        last_expected: Expected sales, last period [goods]
        last_sales: Sales, last period [goods]
        weight: Weight of last error [1]

        Equation: firm.expected_sales
        """
        return last_expected + weight * (last_sales - last_expected)

    @staticmethod
    def planned_output(expected_sales, inventory_ratio, last_inventories):
        r"""Planned output.

            y^D_{ft}=\max\bigl(0,\;s^e_{ft}(1+\nu)-inv_{ft-1}\bigr)

        expected_sales: Expected sales [goods]
        inventory_ratio: Inventories to expected sales [1]
        last_inventories: Inventories, last period [goods]

        Equation: firm.planned_output
        """
        return max(0, expected_sales * (1 + inventory_ratio) - last_inventories)

    @staticmethod
    def workers_wanted(planned_output, productivity):
        r"""Workers wanted.

            N^D_{ft}=\bigl\lceil y^D_{ft}/\mu\bigr\rceil

        planned_output: Planned output [goods]
        productivity: Output per worker [goods/worker]

        Equation: firm.workers_wanted
        """
        return ceil(planned_output / productivity)

    @staticmethod
    def price(markup, wage, productivity):
        r"""Price.

            p_{ft}=(1+\theta)\,\frac{w}{\mu}

        markup: Markup [1]
        wage: Wage [money/worker]
        productivity: Output per worker [goods/worker]

        Equation: firm.price
        """
        return (1 + markup) * wage / productivity

    @staticmethod
    def output(productivity, workers):
        r"""Output.

            q_{ft}=\mu N_{ft}

        productivity: Output per worker [goods/worker]
        workers: Workers employed [workers]

        Equation: firm.output
        """
        return productivity * workers

    @staticmethod
    def inventories(last_inventories, output, sales):
        r"""Inventories.

            inv_{ft}=inv_{ft-1}+q_{ft}-s_{ft}

        last_inventories: Inventories, last period [goods]
        output: Output [goods]
        sales: Sales [goods]

        Equation: firm.inventories
        """
        return last_inventories + output - sales

    @staticmethod
    def dividends(price, sales, wage, workers):
        r"""Dividends.

            Div_{ft}=\max\bigl(0,\;p_{ft}s_{ft}-wN_{ft}\bigr)

        price: Price [money/good]
        sales: Sales [goods]
        wage: Wage [money/worker]
        workers: Workers employed [workers]

        Equation: firm.dividends
        """
        return max(0, price * sales - wage * workers)

    @staticmethod
    def affordable_workers(last_money, wage):
        r"""Hiring limit.

            N^{max}_{ft}=\lfloor M_{ft-1}/w\rfloor

        last_money: Money held by a firm, last period [money]
        wage: Wage [money/worker]

        Equation: firm.affordable_workers
        """
        return floor(last_money / wage)

    @staticmethod
    def unit_cost(wage, productivity):
        r"""Unit labor cost.

            w/\mu

        wage: Wage [money/worker]
        productivity: Output per worker [goods/worker]

        Equation: firm.unit_cost
        """
        return wage / productivity

    @staticmethod
    def dividend_share(dividends, households):
        r"""Dividend of each household.

            Div_{ft}/H

        dividends: Dividends [money]
        households: Households [1]

        Equation: firm.dividend_share
        """
        return dividends / households
