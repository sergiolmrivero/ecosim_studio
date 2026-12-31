"""The benchmark model of Caiani et al. (2016) as a specification (test helper).

This file is the source: it gives the document (LaTeX), the specification with
the line of each equation, the calibration request and the functions of the
equations. Only the behavior of the agents is written by hand, in
benchmark_model/. ``build`` puts everything together to a project; ``example``
also takes it through the stages of the application:

    python tests/benchmark.py workspace/projects/BenchmarkModel

Where the paper is silent, contradicts its own numbers or cannot be carried
out as printed, see ISSUES.
"""
import ast
import re
import sys
from pathlib import Path

import paper
from ecosim_studio import calibration, claude_setup, documents, expressions, generate, guard, spec, validation, workflow
from ecosim_studio.project import INVENTORY, SPEC, blocking, digest, read_json, record_approval, write_json

CODE = Path(__file__).resolve().parent / 'benchmark_model'
TEX = 'docs/source/benchmark.tex'
PERSON = 'Example of EcoSimStudio'
WHEN = '2026-12-31T12:00:00+00:00'
FIRMS = ('cg_firm', 'kg_firm')
SIZES = {**paper.SIZES, 'dividend_fund': 1}

# ----------------------------------------------------------------------
# variables: id | symbol, index | description | unit | nature | start | determined by
# start: a number, "solved" (steady state) or "-" (the model calculates it in the first period)
# ----------------------------------------------------------------------
PARAMETERS = r'''
wage | W_0 | Wage at the start | money/worker | price | 5
duration | \eta | Duration of loans and of machines, in periods | 1 | count | 20
bond_duration | \eta^b | Duration of bonds and cash advances, in periods | 1 | count | 1
inventory_ratio | \nu | Inventories that firms want, share of expected sales | 1 | ratio | 0.1
utilization | \bar u | Normal rate of capacity utilization | 1 | ratio | 0.8
kg_markup | \mu_{k0} | Markup of capital firms at the start | 1 | ratio | 0.075
total_markup | \mu_{tot} | Markup of consumption firms over total unit costs at the start | 1 | ratio | 0.1
tax | \tau | Tax rate on profits and income | 1 | rate | 0.18
payout | \rho | Share of the profits of firms paid as dividends | 1 | ratio | 0.9
bank_payout | \rho_b | Share of the profits of banks paid as dividends | 1 | ratio | 0.6
liquidity | \sigma | Deposits that firms want to hold, share of the expected wage bill | 1 | ratio | 1
loan_rate | i^l_0 | Interest rate on loans at the start | 1 | rate | 0.0075
deposit_rate | i^d_0 | Interest rate on deposits at the start | 1 | rate | 0.0025
bond_rate | i^b | Interest rate on bonds | 1 | rate | 0.0025
advance_rate | i^a | Interest rate on cash advances | 1 | rate | 0.005
alpha_wealth | \alpha_2 | Propensity to consume out of wealth | 1 | ratio | 0.25
bank_capital | \beta | Net worth of banks at the start, share of their assets | 1 | ratio | 0.08
dole | \omega | Unemployment benefit, share of the average wage | 1 | ratio | 0.4
default_probability | pr_0 | Probability of default at the start | 1 | ratio | 0.02
capital_productivity | \mu_K | Output of one unit of capital | 1 | ratio | 1
households | \Phi_H | Number of households | 1 | count | 8000
labor_force | \Phi_N | Workers, one in each household | workers | count | 8000
kg_firms | \Phi_K | Number of capital firms | 1 | count | 20
banks | \Phi_B | Number of banks | 1 | count | 10
growth_rate | g_{ss} | Growth rate of prices before the start | 1 | rate | 0.0075
expectation_weight | \lambda | Weight of the last error in expectations | 1 | ratio | 0.25
turnover | \vartheta | Share of workers who leave their employer in each period | 1 | ratio | 0.05
fn_spread | \sigma_{FN} | Spread of the random revision of prices, wages and interest rates | 1 | ratio | 0.0094
unemployment_threshold | \upsilon | Highest unemployment rate at which workers ask for more | 1 | rate | 0.08
profit_weight | \gamma_1 | Weight of the profit rate in investment | 1 | ratio | 0.01
utilization_weight | \gamma_2 | Weight of capacity utilization in investment | 1 | ratio | 0.02
goods_partners | \chi_c | Sellers of goods that a buyer observes | 1 | count | 5
bank_partners | \chi_d | Banks that a customer observes | 1 | count | 3
job_partners | \chi_n | Applicants observed for each vacant job | 1 | count | 10
goods_choice | \epsilon_c | Intensity of choice in the markets for goods | 1 | ratio | 3.46574
bank_choice | \epsilon_d | Intensity of choice in the markets for credit and deposits | 1 | ratio | 4.62098
min_capital | CR^{min} | Lowest capital ratio allowed | 1 | ratio | 0.06
min_liquidity | LR^{min} | Lowest liquidity ratio allowed | 1 | ratio | 0.08
haircut | \iota | Share of the value of machines recovered in a forced sale | 1 | ratio | 0.5
public_servants | N_g | Public servants | workers | count | 1360
alpha_income | \alpha_1 | Propensity to consume out of income | 1 | ratio | solved
labor_productivity | \mu_N | Output of one worker in capital firms | goods/worker | ratio | solved
capital_labor_ratio | l_K | Capital that one worker operates | goods/worker | ratio | solved
target_profit_rate | \bar r | Normal profit rate | 1 | rate | solved
'''
FIRM_VARIABLES = r'''
expected_sales | s^e | Expected sales | goods | flow | solved
sales | s | Sales | goods | flow | solved | SALES
desired_output | y^D | Desired output | goods | flow | -
labor_demand | N^D | Workers wanted | workers | count | -
leavers | N^q | Workers who leave | workers | count | -
dismissed | N^f | Workers dismissed | workers | count | -
vacancies | N^v | Vacant jobs | workers | count | -
workers | N | Workers employed | workers | count | 50 | labor_market
average_wage | \bar w | Average wage paid | money/worker | price | 5 | labor_market
expected_wage | W^e | Expected average wage | money/worker | price | 5
wage_bill | WB | Wage bill | money | flow | -
price | p | Price | money/good | price | solved
unit_cost | uc | Unit cost of production, the value of one good in inventories | money/good | price | solved
output | y | Output | goods | flow | solved
inventories | inv | Inventories | goods | stock | solved
revenue | S | Revenue from sales | money | flow | - | SALES
interest_due | IL | Interest due on loans | money | flow | - | loan_interest
principal_due | AL | Repayment due on loans | money | flow | - | loan_repayment
deposit_interest | ID | Interest received on deposits | money | flow | -
profit | \pi | Profit before taxes | money | flow | solved
expected_profit | \pi^e | Expected profit | money | flow | solved
taxes | T | Taxes on profits | money | flow | solved
dividends | Div | Dividends | money | flow | solved
expected_dividends | Div^e | Expected dividends | money | flow | -
cash_flow | OCF | Operating cash flow | money | flow | solved
expected_cash_flow | OCF^e | Expected operating cash flow | money | flow | solved
credit_demand | L^D | Demand for credit | money | flow | -
new_loan | L | New loan | money | flow | solved | credit_market
deposits | D | Deposits of a firm | money | stock | solved
loans | \Lambda | Outstanding loans of a firm | money | stock | solved
risk_aversion | \varsigma | Risk aversion of banks towards these firms | 1 | ratio | solved | given
'''
VARIABLES = {
    'cg_firm': ('c', FIRM_VARIABLES.replace('SALES', 'goods_market') + r'''
markup | \mu | Markup | 1 | ratio | solved
capital | k | Real stock of capital | goods | stock | 400
desired_utilization | u^D | Capacity utilization needed for desired output | 1 | ratio | 0.8
desired_growth | g^D | Desired growth of capacity | 1 | rate | -
desired_investment | i^D | Real demand for capital goods | goods | flow | -
planned_investment_cost | I^D | Nominal desired investment, at the prices of the chosen suppliers | money | flow | - | capital_market
investment_budget | I^{max} | Limit for spending on machines | money | flow | -
investment | i | Machines bought | goods | flow | solved | capital_purchase
investment_cost | I | Spending on machines | money | flow | solved | capital_purchase
amortization | AK | Amortization of capital | money | flow | solved
capital_value | K | Value of the stock of capital | money | stock | solved
labor_cost | uvc | Unit labor cost at the start | money/good | price | solved | given
profit_rate | r | Profit rate | 1 | rate | solved
recovery_share | \delta | Share of its debt that lenders expect to recover if the firm fails | 1 | ratio | -
'''),
    'kg_firm': ('k', FIRM_VARIABLES.replace('SALES', 'capital_purchase') + r'''
markup | \mu | Markup | 1 | ratio | 0.075
'''),
    'household': ('h', r'''
reservation_wage | w^D | Wage that a worker asks for | money/worker | price | 5
unemployed | u | 1 if unemployed, 0 if employed | workers | state | - | labor_market
employment_share | e | Share of employed workers at the start | workers | ratio | solved | given
expected_price | p^e | Expected price of consumption goods | money/good | price | solved
price_paid | p | Average price paid | money/good | price | solved | goods_market
deposit_interest | ID | Interest received on deposits | money | flow | -
wage_income | w | Wage agreed for this period, 0 if unemployed | money | flow | - | labor_market
wage_received | w^r | Wage received | money | flow | - | wage_payment
benefit | d | Unemployment benefit | money | flow | -
gross_income | y | Expected gross income | money | flow | solved
net_income | NI | Expected disposable income | money | flow | solved
consumption_demand | c^D | Real demand for consumption goods | goods | flow | -
consumption | c | Real consumption | goods | flow | solved | goods_market
taxes | T | Income tax | money | flow | solved
dividends | Div | Dividends received | money | flow | solved | dividend_share
deposits | D | Deposits of a household | money | stock | solved
'''),
    'bank': ('b', r'''
net_worth | NW | Net worth of a bank, at the start of the period | money | state | -
capital_ratio | CR | Capital ratio | 1 | ratio | solved
capital_target | CR^T | Target of the capital ratio | 1 | ratio | -
liquidity_ratio | LR | Liquidity ratio | 1 | ratio | solved
liquidity_target | LR^T | Target of the liquidity ratio | 1 | ratio | -
loan_rate | i^l | Interest rate on loans | 1 | rate | 0.0075
deposit_rate | i^d | Interest rate on deposits | 1 | rate | 0.0025
lending_limit | L^{max} | New loans that the capital of a bank allows | money | flow | -
cg_loan | L^c | Loan offered to the last consumption firm that applied | money | flow | -
kg_loan | L^k | Loan offered to the last capital firm that applied | money | flow | -
loan_income | IL | Interest received on loans | money | flow | - | loan_interest
bond_income | IB | Interest received on bonds | money | flow | -
deposit_cost | ID | Interest paid on deposits | money | flow | -
advance_cost | IA | Interest paid on cash advances | money | flow | -
profit | \pi | Profit of a bank | money | flow | solved
taxes | T | Taxes of a bank | money | flow | solved
dividends | Div | Dividends of a bank | money | flow | solved
bond_demand | B^D | Demand for bonds | money | flow | -
advance_demand | A^D | Cash advances needed | money | flow | -
deposits | D | Deposits at a bank | money | stock | solved
loans | \Lambda | Loans of a bank | money | stock | solved
bonds | B | Bonds of a bank | money | stock | solved
reserves | R | Reserves of a bank | money | stock | solved
advances | A | Cash advances of a bank | money | stock | 0
'''),
    'government': ('g', r'''
workers | N | Public servants employed | workers | count | 1360 | labor_market
leavers | N^q | Public servants who leave | workers | count | -
vacancies | N^v | Vacant public jobs | workers | count | -
wage_bill | WB | Public wages | money | flow | - | public_wages
dole_paid | U | Unemployment benefits paid | money | flow | - | dole_payment
bond_interest | IB | Interest on public debt | money | flow | -
tax_revenue | T | Tax revenue | money | flow | - | income_tax
bond_issue | B^{new} | New bonds | money | flow | -
placed_share | \phi | Share of the banks' demand for bonds that is satisfied | 1 | ratio | -
bonds | B | Public debt | money | stock | solved
reserves | R | Account of the government at the central bank | money | stock | 0
'''),
    'central_bank': ('CB', r'''
profit | \pi | Profit of the central bank | money | flow | solved
bonds | B | Bonds of the central bank | money | stock | solved
reserves | R | Reserves issued | money | stock | solved
advances | A | Cash advances granted | money | stock | 0
'''),
    'dividend_fund': ('F', r'''
deposits | D | Dividends on their way to the households | money | stock | 0
'''),
    'goods_market': ('', r'''
change_probability | Pr_c | Average probability of changing the seller | 1 | ratio | -
average_price | P | Average price of consumption goods | money/good | price | solved | goods_market
'''),
    'capital_market': ('', r'''
change_probability | Pr_k | Average probability of changing the supplier | 1 | ratio | -
'''),
    'credit_market': ('', r'''
change_probability | Pr_l | Average probability of changing the lending bank | 1 | ratio | -
'''),
    'deposit_market': ('', r'''
change_probability | Pr_d | Average probability of changing the deposit bank | 1 | ratio | -
'''),
    'labor_market': ('', r'''
unemployment_rate | u | Unemployment rate | 1 | rate | 0.08 | labor_market
average_wage | \bar w | Average wage in the economy | money/worker | price | 5 | labor_market
''')}
ACCOUNTS = {  # variable: (instrument, side, value of one unit)
    'cg_firm.inventories': ('consumption_goods', 'asset', 'cg_firm.unit_cost'),
    'kg_firm.inventories': ('capital_goods', 'asset', 'kg_firm.unit_cost'),
    'cg_firm.capital_value': ('capital_goods', 'asset', None),
    'cg_firm.loans': ('loans', 'liability', None), 'kg_firm.loans': ('loans', 'liability', None),
    'bank.deposits': ('deposits', 'liability', None), 'bank.advances': ('advances', 'liability', None),
    'government.bonds': ('bonds', 'liability', None), 'central_bank.reserves': ('reserves', 'liability', None)}
# lower limits that are part of the meaning, for the random tests of the equations
POSITIVE = {'price', 'unit_cost', 'average_wage', 'expected_wage', 'reservation_wage', 'expected_price',
            'price_paid', 'average_price', 'loan_rate', 'deposit_rate', 'wage', 'duration',
            'labor_productivity', 'capital_labor_ratio', 'capital_productivity', 'inventory_ratio',
            'target_profit_rate', 'utilization', 'risk_aversion', 'min_capital'}

# ----------------------------------------------------------------------
# equations: name, output, cases [(condition, formula)], examples [({inputs}, result)]
#
# In a formula "last_x" is x of last period, "mean_last_x" its average over all members of the
# type, "sum20_x" the sum of the last 20 periods and "past20_x" the value 20 periods ago.
# "draw" is a number from the folded normal distribution. Examples are calculated by hand.
# ----------------------------------------------------------------------
ADAPTIVE = 'last_{0} + expectation_weight * ({1} - last_{0})'


def adaptive(code, name, source=None):
    source = f'last_{source or code.removeprefix("expected_")}'
    return (name, code, [(None, ADAPTIVE.format(code, source))],
            [({f'last_{code}': 100, source: 120, 'expectation_weight': 0.25}, 105)])


SWITCH = {'lower': '1 - exp(choice * min(0, new_price - old_price) / new_price)',
          'higher': '1 - exp(choice * min(0, old_price - new_price) / new_price)'}
FIRM_EQUATIONS = [
    adaptive('expected_sales', 'Expected sales'),
    ('Desired output', 'desired_output', [
        (None, 'max(0, expected_sales * (1 + inventory_ratio) - last_inventories)')],
     [({'expected_sales': 100, 'inventory_ratio': 0.1, 'last_inventories': 10}, 100),
      ({'expected_sales': 10, 'inventory_ratio': 0.1, 'last_inventories': 30}, 0)]),
    ('Workers who leave', 'leavers', [(None, 'floor(turnover * last_workers + 0.5)')],
     [({'turnover': 0.05, 'last_workers': 40}, 2)]),
    ('Workers dismissed', 'dismissed', [(None, 'max(0, last_workers - leavers - labor_demand)')],
     [({'last_workers': 50, 'leavers': 3, 'labor_demand': 40}, 7),
      ({'last_workers': 50, 'leavers': 3, 'labor_demand': 49}, 0)]),
    ('Vacant jobs', 'vacancies', [(None, 'max(0, labor_demand - (last_workers - leavers))')],
     [({'labor_demand': 50, 'last_workers': 50, 'leavers': 3}, 3),
      ({'labor_demand': 40, 'last_workers': 50, 'leavers': 3}, 0)]),
    adaptive('expected_wage', 'Expected wage', 'average_wage'),
    ('Markup', 'markup', [
        ('last_inventories <= inventory_ratio * last_sales', 'last_markup * (1 + draw)'),
        (None, 'last_markup * (1 - draw)')],
     [({'last_inventories': 10, 'inventory_ratio': 0.1, 'last_sales': 100, 'last_markup': 0.3,
        'draw': 0.01}, 0.303),
      ({'last_inventories': 11, 'inventory_ratio': 0.1, 'last_sales': 100, 'last_markup': 0.3,
        'draw': 0.01}, 0.297)]),
    adaptive('expected_profit', 'Expected profit'),
    ('Expected dividends', 'expected_dividends', [(None, 'max(0, payout * (1 - tax) * expected_profit)')],
     [({'payout': 0.9, 'tax': 0.18, 'expected_profit': 100}, 73.8),
      ({'payout': 0.9, 'tax': 0.18, 'expected_profit': -5}, 0)]),
    adaptive('expected_cash_flow', 'Expected operating cash flow'),
    ('Wage bill', 'wage_bill', [(None, 'average_wage * workers')], [({'average_wage': 5, 'workers': 50}, 250)]),
    ('Interest on deposits', 'deposit_interest', [(None, 'last_deposit_rate * last_deposits')],
     [({'last_deposit_rate': 0.0025, 'last_deposits': 200}, 0.5)]),
    ('Inventories', 'inventories', [(None, 'max(0, last_inventories + output - sales)')],
     [({'last_inventories': 32, 'output': 320, 'sales': 300}, 52)]),
    ('Taxes on profits', 'taxes', [(None, 'max(0, tax * profit)')],
     [({'tax': 0.18, 'profit': 50}, 9), ({'tax': 0.18, 'profit': -50}, 0)]),
    ('Dividends', 'dividends', [(None, 'max(0, payout * (1 - tax) * profit)')],
     [({'payout': 0.9, 'tax': 0.18, 'profit': 50}, 36.9), ({'payout': 0.9, 'tax': 0.18, 'profit': -50}, 0)])]
INVENTORY_CHANGE = 'inventories * unit_cost - last_inventories * last_unit_cost'
STOCKS = {'inventories': 10, 'unit_cost': 3, 'last_inventories': 5, 'last_unit_cost': 2}  # change: 20
EQUATIONS = {
    'cg_firm': [
        *FIRM_EQUATIONS,
        ('Capacity utilization needed', 'desired_utilization', [
            ('last_capital > 0', 'min(1, desired_output / (last_capital * capital_productivity))'), (None, '1')],
         [({'desired_output': 320, 'last_capital': 400, 'capital_productivity': 1}, 0.8),
          ({'desired_output': 500, 'last_capital': 400, 'capital_productivity': 1}, 1),
          ({'desired_output': 500, 'last_capital': 0, 'capital_productivity': 1}, 1)]),
        ('Workers wanted', 'labor_demand', [
            (None, 'floor(desired_utilization * last_capital / capital_labor_ratio + 0.5)')],
         [({'desired_utilization': 0.8, 'last_capital': 400, 'capital_labor_ratio': 6.4}, 50),
          ({'desired_utilization': 0.5, 'last_capital': 100, 'capital_labor_ratio': 8}, 6)]),
        ('Price', 'price', [(None, '(1 + markup) * expected_wage / (capital_productivity * capital_labor_ratio)')],
         [({'markup': 0.28, 'expected_wage': 5, 'capital_productivity': 1, 'capital_labor_ratio': 6.4}, 1)]),
        ('Desired growth of capacity', 'desired_growth', [
            (None, 'profit_weight * (last_profit_rate - target_profit_rate) / target_profit_rate'
                   ' + utilization_weight * (desired_utilization - utilization) / utilization')],
         [({'profit_weight': 0.01, 'last_profit_rate': 0.05, 'target_profit_rate': 0.04,
            'utilization_weight': 0.02, 'desired_utilization': 1, 'utilization': 0.8}, 0.0075)]),
        ('Real demand for capital goods', 'desired_investment', [
            (None, 'max(0, past20_investment + desired_growth * last_capital)')],
         [({'past20_investment': 20, 'desired_growth': 0.01, 'last_capital': 400}, 24),
          ({'past20_investment': 2, 'desired_growth': -0.01, 'last_capital': 400}, 0)]),
        ('Demand for credit', 'credit_demand', [
            (None, 'max(0, planned_investment_cost + expected_dividends + liquidity * expected_wage'
                   ' * labor_demand - expected_cash_flow - last_deposits)')],
         [({'planned_investment_cost': 50, 'expected_dividends': 20, 'liquidity': 1, 'expected_wage': 5,
            'labor_demand': 50, 'expected_cash_flow': 25, 'last_deposits': 245}, 50),
           ({'planned_investment_cost': 0, 'expected_dividends': 0, 'liquidity': 1, 'expected_wage': 5,
             'labor_demand': 50, 'expected_cash_flow': 25, 'last_deposits': 245}, 0)]),
        ('Share of the debt that lenders recover', 'recovery_share', [
            ('loans > haircut * last_capital_value', 'haircut * last_capital_value / loans'), (None, '1')],
         [({'haircut': 0.5, 'last_capital_value': 400, 'loans': 500}, 0.4),
          ({'haircut': 0.5, 'last_capital_value': 400, 'loans': 100}, 1)]),
        ('Output', 'output', [
            (None, 'min(desired_output, workers * capital_labor_ratio * capital_productivity,'
                   ' last_capital * capital_productivity)')],
         [({'desired_output': 330, 'workers': 50, 'capital_labor_ratio': 6.4, 'capital_productivity': 1,
            'last_capital': 400}, 320)]),
        ('Amortization of capital', 'amortization', [(None, 'sum20_investment_cost / duration')],
         [({'sum20_investment_cost': 1000, 'duration': 20}, 50)]),
        ('Unit cost', 'unit_cost', [
            ('output > 0', '(wage_bill + amortization) / output'), (None, 'last_unit_cost')],
         [({'output': 320, 'wage_bill': 250, 'amortization': 70, 'last_unit_cost': 2}, 1),
          ({'output': 0, 'wage_bill': 250, 'amortization': 70, 'last_unit_cost': 2}, 2)]),
        ('Limit for spending on machines', 'investment_budget', [
            (None, 'max(0, planned_investment_cost - (credit_demand - new_loan))')],
         [({'planned_investment_cost': 50, 'credit_demand': 40, 'new_loan': 30}, 40),
          ({'planned_investment_cost': 50, 'credit_demand': 90, 'new_loan': 0}, 0)]),
        ('Real stock of capital', 'capital', [(None, 'last_capital + investment - past20_investment')],
         [({'last_capital': 400, 'investment': 25, 'past20_investment': 20}, 405)]),
        ('Value of the stock of capital', 'capital_value', [
            (None, 'max(0, last_capital_value + investment_cost - amortization)')],
         [({'last_capital_value': 500, 'investment_cost': 60, 'amortization': 50}, 510)]),
        ('Profit', 'profit', [
            (None, f'revenue + deposit_interest + ({INVENTORY_CHANGE}) - wage_bill - interest_due - amortization')],
         [({'revenue': 330, 'deposit_interest': 1, **STOCKS, 'wage_bill': 250, 'interest_due': 4,
            'amortization': 50}, 47)]),
        ('Operating cash flow', 'cash_flow', [
            (None, f'profit - taxes + amortization - ({INVENTORY_CHANGE}) - principal_due')],
         [({'profit': 50, 'taxes': 9, 'amortization': 50, **STOCKS, 'principal_due': 48}, 23)]),
        ('Profit rate', 'profit_rate', [
            ('last_capital_value > 0', 'cash_flow / last_capital_value'), (None, '0')],
         [({'cash_flow': 20, 'last_capital_value': 500}, 0.04), ({'cash_flow': 20, 'last_capital_value': 0}, 0)])],
    'kg_firm': [
        *FIRM_EQUATIONS,
        ('Workers wanted', 'labor_demand', [(None, 'floor(desired_output / labor_productivity + 0.5)')],
         [({'desired_output': 101, 'labor_productivity': 2}, 51)]),
        ('Price', 'price', [(None, '(1 + markup) * expected_wage / labor_productivity')],
         [({'markup': 0.2, 'expected_wage': 5, 'labor_productivity': 2}, 3)]),
        ('Demand for credit', 'credit_demand', [
            (None, 'max(0, expected_dividends + liquidity * expected_wage * labor_demand'
                   ' - expected_cash_flow - last_deposits)')],
         [({'expected_dividends': 20, 'liquidity': 1, 'expected_wage': 5, 'labor_demand': 50,
            'expected_cash_flow': 25, 'last_deposits': 235}, 10)]),
        ('Output', 'output', [(None, 'min(desired_output, workers * labor_productivity)')],
         [({'desired_output': 120, 'workers': 50, 'labor_productivity': 2}, 100)]),
        ('Unit cost', 'unit_cost', [('output > 0', 'wage_bill / output'), (None, 'last_unit_cost')],
         [({'output': 100, 'wage_bill': 250, 'last_unit_cost': 2}, 2.5),
          ({'output': 0, 'wage_bill': 250, 'last_unit_cost': 2}, 2)]),
        ('Profit', 'profit', [
            (None, f'revenue + deposit_interest + ({INVENTORY_CHANGE}) - wage_bill - interest_due')],
         [({'revenue': 270, 'deposit_interest': 1, **STOCKS, 'wage_bill': 250, 'interest_due': 1}, 40)]),
        ('Operating cash flow', 'cash_flow', [
            (None, f'profit - taxes - ({INVENTORY_CHANGE}) - principal_due')],
         [({'profit': 50, 'taxes': 9, **STOCKS, 'principal_due': 6}, 15)])],
    'household': [
        ('Reservation wage', 'reservation_wage', [
            ('unemployed_periods > 2', 'last_reservation_wage * (1 - draw)'),
            ('last_unemployment_rate <= unemployment_threshold', 'last_reservation_wage * (1 + draw)'),
            (None, 'last_reservation_wage')],
         [({'unemployed_periods': 3, 'last_reservation_wage': 5, 'draw': 0.01, 'last_unemployment_rate': 0.05,
            'unemployment_threshold': 0.08}, 4.95),
          ({'unemployed_periods': 2, 'last_reservation_wage': 5, 'draw': 0.01, 'last_unemployment_rate': 0.05,
            'unemployment_threshold': 0.08}, 5.05),
          ({'unemployed_periods': 2, 'last_reservation_wage': 5, 'draw': 0.01, 'last_unemployment_rate': 0.09,
            'unemployment_threshold': 0.08}, 5)]),
        adaptive('expected_price', 'Expected price', 'price_paid'),
        ('Interest on deposits', 'deposit_interest', [(None, 'last_deposit_rate * last_deposits')],
         [({'last_deposit_rate': 0.0025, 'last_deposits': 8}, 0.02)]),
        ('Unemployment benefit', 'benefit', [(None, 'dole * labor_market_wage * unemployed')],
         [({'dole': 0.4, 'labor_market_wage': 5, 'unemployed': 1}, 2)]),
        ('Expected gross income', 'gross_income', [(None, 'wage_income + deposit_interest + last_dividends')],
         [({'wage_income': 5, 'deposit_interest': 0.02, 'last_dividends': 0.3}, 5.32)]),
        ('Expected disposable income', 'net_income', [(None, '(1 - tax) * gross_income + benefit')],
         [({'tax': 0.18, 'gross_income': 1, 'benefit': 2}, 2.82)]),
        ('Demand for consumption goods', 'consumption_demand', [
            (None, '(alpha_income * net_income + alpha_wealth * last_deposits) / expected_price')],
         [({'alpha_income': 0.4, 'net_income': 5, 'alpha_wealth': 0.25, 'last_deposits': 10,
            'expected_price': 1.5}, 3)]),
        ('Income tax', 'taxes', [(None, 'tax * (wage_received + deposit_interest + last_dividends)')],
         [({'tax': 0.18, 'wage_received': 5, 'deposit_interest': 0.2, 'last_dividends': 0.3}, 0.99)])],
    'bank': [
        ('Net worth', 'net_worth', [
            (None, 'last_loans + last_bonds + last_reserves - last_deposits - last_advances')],
         [({'last_loans': 50, 'last_bonds': 40, 'last_reserves': 30, 'last_deposits': 100, 'last_advances': 5}, 15)]),
        ('Capital ratio', 'capital_ratio', [('last_loans > 0', 'net_worth / last_loans'), (None, '1')],
         [({'last_loans': 50, 'net_worth': 10}, 0.2), ({'last_loans': 0, 'net_worth': 10}, 1)]),
        ('Target of the capital ratio', 'capital_target', [(None, 'max(min_capital, mean_last_capital_ratio)')],
         [({'min_capital': 0.06, 'mean_last_capital_ratio': 0.18}, 0.18),
          ({'min_capital': 0.06, 'mean_last_capital_ratio': 0.05}, 0.06)]),
        ('Liquidity ratio', 'liquidity_ratio', [('last_deposits > 0', 'last_reserves / last_deposits'), (None, '1')],
         [({'last_deposits': 100, 'last_reserves': 25}, 0.25), ({'last_deposits': 0, 'last_reserves': 25}, 1)]),
        ('Target of the liquidity ratio', 'liquidity_target', [
            (None, 'max(min_liquidity, mean_last_liquidity_ratio)')],
         [({'min_liquidity': 0.08, 'mean_last_liquidity_ratio': 0.25}, 0.25)]),
        ('Interest rate on loans', 'loan_rate', [
            ('capital_ratio < capital_target', 'mean_last_loan_rate * (1 + draw)'),
            (None, 'mean_last_loan_rate * (1 - draw)')],
         [({'capital_ratio': 0.1, 'capital_target': 0.18, 'mean_last_loan_rate': 0.01, 'draw': 0.01}, 0.0101),
          ({'capital_ratio': 0.18, 'capital_target': 0.18, 'mean_last_loan_rate': 0.01, 'draw': 0.01}, 0.0099)]),
        ('Interest rate on deposits', 'deposit_rate', [
            ('liquidity_ratio >= liquidity_target', 'mean_last_deposit_rate * (1 - draw)'),
            (None, 'min(advance_rate, mean_last_deposit_rate * (1 + draw))')],
         [({'liquidity_ratio': 0.25, 'liquidity_target': 0.25, 'mean_last_deposit_rate': 0.0025, 'draw': 0.02,
            'advance_rate': 0.005}, 0.00245),
          ({'liquidity_ratio': 0.2, 'liquidity_target': 0.25, 'mean_last_deposit_rate': 0.0025, 'draw': 0.02,
            'advance_rate': 0.005}, 0.00255)]),
        ('New loans that the capital of a bank allows', 'lending_limit', [
            (None, 'max(0, net_worth / min_capital - last_loans)')],
         [({'net_worth': 60, 'min_capital': 0.06, 'last_loans': 400}, 600)]),
        ('Loan to a consumption firm', 'cg_loan', [
            ('1 - recovery <= rate * exp(-risk)', 'amount'),
            (None, 'min(amount, max(0, cash_flow) / ((rate + 1 / duration) * (risk + log((1 - recovery) / rate))))')],
         [({'recovery': 1, 'rate': 0.01, 'risk': 4, 'amount': 50, 'cash_flow': 20, 'duration': 20}, 50),
          # (1 - 0.5) / 0.01 = 50, log 50 = 3.912023; 20 / (0.06 * 7.912023) = 42.130
          ({'recovery': 0.5, 'rate': 0.01, 'risk': 4, 'amount': 50, 'cash_flow': 20, 'duration': 20}, 42.130)]),
        ('Loan to a capital firm', 'kg_loan', [
            (None, 'min(amount, max(0, cash_flow) / ((rate + 1 / duration) * (risk + log(1 / rate))))')],
         # log 100 = 4.605170; 9 / (0.06 * 24.605170) = 6.09628
         [({'rate': 0.01, 'risk': 20, 'amount': 10, 'cash_flow': 9, 'duration': 20}, 6.09628),
          ({'rate': 0.01, 'risk': 20, 'amount': 5, 'cash_flow': 9, 'duration': 20}, 5)]),
        ('Interest received on bonds', 'bond_income', [(None, 'bond_rate * last_bonds')],
         [({'bond_rate': 0.0025, 'last_bonds': 4000}, 10)]),
        ('Interest paid on deposits', 'deposit_cost', [(None, 'last_deposit_rate * last_deposits')],
         [({'last_deposit_rate': 0.0025, 'last_deposits': 10000}, 25)]),
        ('Interest paid on cash advances', 'advance_cost', [(None, 'advance_rate * last_advances')],
         [({'advance_rate': 0.005, 'last_advances': 200}, 1)]),
        ('Profit of a bank', 'profit', [(None, 'loan_income + bond_income - deposit_cost - advance_cost')],
         [({'loan_income': 40, 'bond_income': 10, 'deposit_cost': 25, 'advance_cost': 1}, 24)]),
        ('Taxes of a bank', 'taxes', [(None, 'max(0, tax * profit)')],
         [({'tax': 0.18, 'profit': 20}, 3.6), ({'tax': 0.18, 'profit': -20}, 0)]),
        ('Dividends of a bank', 'dividends', [(None, 'max(0, bank_payout * (1 - tax) * profit)')],
         [({'bank_payout': 0.6, 'tax': 0.18, 'profit': 50}, 24.6)]),
        ('Demand for bonds', 'bond_demand', [(None, 'max(0, reserves - liquidity_target * deposits)')],
         [({'reserves': 60, 'liquidity_target': 0.25, 'deposits': 100}, 35),
          ({'reserves': 20, 'liquidity_target': 0.25, 'deposits': 100}, 0)]),
        ('Cash advances needed', 'advance_demand', [(None, 'max(0, min_liquidity * deposits - reserves)')],
         [({'min_liquidity': 0.08, 'deposits': 1000, 'reserves': 50}, 30),
          ({'min_liquidity': 0.08, 'deposits': 1000, 'reserves': 90}, 0)])],
    'government': [
        ('Public servants who leave', 'leavers', [(None, 'floor(turnover * last_workers + 0.5)')],
         [({'turnover': 0.05, 'last_workers': 1360}, 68)]),
        ('Vacant public jobs', 'vacancies', [(None, 'max(0, public_servants - (last_workers - leavers))')],
         [({'public_servants': 1360, 'last_workers': 1350, 'leavers': 68}, 78)]),
        ('Interest on public debt', 'bond_interest', [(None, 'bond_rate * last_bonds')],
         [({'bond_rate': 0.0025, 'last_bonds': 60000}, 150)]),
        ('New bonds', 'bond_issue', [
            (None, 'max(0, last_bonds + bond_interest + wage_bill + dole_paid - tax_revenue - central_bank_profit)')],
         [({'last_bonds': 60000, 'bond_interest': 150, 'wage_bill': 6800, 'dole_paid': 1280, 'tax_revenue': 7700,
            'central_bank_profit': 70}, 60460)]),
        ('Share of the demand for bonds that is satisfied', 'placed_share', [
            ('bank_demand > bond_issue', 'bond_issue / bank_demand'), (None, '1')],
         [({'bank_demand': 200, 'bond_issue': 100}, 0.5), ({'bank_demand': 50, 'bond_issue': 100}, 1)])],
    'central_bank': [
        ('Profit of the central bank', 'profit', [(None, 'bond_rate * last_bonds + advance_rate * last_advances')],
         [({'bond_rate': 0.0025, 'last_bonds': 28000, 'advance_rate': 0.005, 'last_advances': 200}, 71)])]}
for _market, _choice, _better in (('goods_market', 'goods_choice', 'lower'), ('capital_market', 'goods_choice', 'lower'),
                                  ('credit_market', 'bank_choice', 'lower'), ('deposit_market', 'bank_choice', 'higher')):
    _new, _old = (0.8, 1) if _better == 'lower' else (1, 0.8)
    EQUATIONS[_market] = [('Probability of changing the partner', 'change_probability', [
        (None, SWITCH[_better].replace('choice', _choice))],
        # 1 - exp(-3.46574 * 0.25) = 0.579552; 1 - exp(-4.62098 * 0.25) = 0.685020; with 0.2: 0.603150
        [({_choice: 3.46574 if _choice == 'goods_choice' else 4.62098, 'new_price': _new, 'old_price': _old},
          0.579552 if _choice == 'goods_choice' else 0.685020 if _better == 'lower' else 0.603150)])]

# inputs whose variable does not follow from their name
INPUTS = {
    'last_deposit_rate': {'variable': 'bank.deposit_rate', 'lag': 1, 'over': 'the bank of the customer'},
    'last_unemployment_rate': {'variable': 'labor_market.unemployment_rate', 'lag': 1},
    'labor_market_wage': {'variable': 'labor_market.average_wage'},
    'unemployed_periods': {'variable': 'household.unemployed', 'lag': 1, 'window': 4, 'aggregate': 'sum'},
    'central_bank_profit': {'variable': 'central_bank.profit'},
    'bank_demand': {'variable': 'bank.bond_demand', 'over': 'bank', 'aggregate': 'sum'},
    'draw': {'random_draw': {'family': 'folded_normal', 'parameters': {'loc': 0, 'scale': 'model.fn_spread'}}}}
LOAN_INPUTS = {'rate': {'variable': 'bank.loan_rate'},
               **{n: lambda f, v=v, lag=lag: {'variable': f'{f}.{v}', 'over': 'the applicant', **lag}
                  for n, v, lag in (('amount', 'credit_demand', {}), ('risk', 'risk_aversion', {}),
                                    ('recovery', 'recovery_share', {}), ('cash_flow', 'cash_flow', {'lag': 1}))}}

# the steady state: the equations of tests/paper.py with the names of this model, and the first
# values of what is remembered from one period to the next
RENAMED = {'household.employed': 'household.employment_share', 'model.capital_ratio': 'bank.capital_ratio',
           'model.liquidity_ratio': 'bank.liquidity_ratio'}
STEADY = [(RENAMED.get(left, left), re.sub(r'\bemployed\b', 'employment_share', formula)
           .replace('households - all_household__employed', 'labor_force - all_household__employment_share')) for left, formula in paper.EQUATIONS if formula != '(1 + markup) * labor_cost'] + [
    ('cg_firm.markup', 'price / labor_cost - 1'),  # the markup also has an equation of its own
    *((f'{f}.{a}', b) for f in FIRMS for a, b in (
        ('sales', 'output'), ('expected_sales', 'output'), ('expected_profit', 'profit'),
        ('expected_cash_flow', 'cash_flow'))),
    ('cg_firm.investment', 'capital / duration'), ('cg_firm.investment_cost', 'investment * kg_price'),
    ('cg_firm.profit_rate', 'target_profit_rate'), ('household.expected_price', 'cg_price'),
    ('household.price_paid', 'cg_price'), ('goods_market.average_price', 'cg_price'),
    ('central_bank.reserves', 'bonds')]

# ----------------------------------------------------------------------
# order of events: id, kind, actors, what happens, equations and payments
# ----------------------------------------------------------------------
PHASES = [
    ('production_plans', 'agents', FIRMS, 'Firms decide how much to produce and how many workers they need',
     'expected_sales desired_output desired_utilization labor_demand'),
    ('staff_changes', 'agents', (*FIRMS, 'government'), 'Some workers leave; firms dismiss workers in excess',
     'leavers dismissed vacancies'),
    ('wage_claims', 'agents', ('household',), 'Workers revise the wage they ask for', 'reservation_wage expected_price'),
    ('prices_and_rates', 'agents', (*FIRMS, 'bank'), 'Firms set prices, banks set interest rates',
     'expected_wage markup price net_worth capital_ratio capital_target liquidity_ratio liquidity_target loan_rate '
     'deposit_rate lending_limit'),
    ('investment_plans', 'agents', ('cg_firm',), 'Consumption firms decide on investment',
     'desired_growth desired_investment'),
    ('capital_market_opens', 'market', ('capital_market',), 'Consumption firms choose a supplier and order machines',
     '@change_probability'),
    ('credit_market_opens', 'market', ('credit_market',), 'Firms ask one bank for credit; the bank decides',
     'expected_profit expected_dividends expected_cash_flow credit_demand recovery_share cg_loan kg_loan '
     '@change_probability'),
    ('labor_market_opens', 'market', ('labor_market',), 'Employers hire unemployed workers', ''),
    ('production_day', 'agents', FIRMS, 'Firms produce', 'wage_bill output amortization unit_cost'),
    ('capital_delivery', 'agents', ('cg_firm',), 'Machines are delivered and paid; they are used from the next period',
     'investment_budget !capital_purchase capital capital_value'),
    ('consumption_plans', 'agents', ('household',), 'Households plan their consumption',
     '~deposit_interest benefit gross_income net_income consumption_demand'),
    ('goods_market_opens', 'market', ('goods_market',), 'Households buy consumption goods', '@change_probability'),
    ('debt_service', 'agents', FIRMS, 'Firms pay interest and repay a part of each loan',
     '!loan_interest !loan_repayment'),
    ('public_debt_service', 'agents', ('government',), 'The government repays its bonds with interest',
     'bond_interest !bank_bond_interest !bank_bond_repayment !central_bank_bond_interest !central_bank_bond_repayment'),
    ('advances_repaid', 'agents', ('bank',), 'Banks repay cash advances with interest',
     'advance_cost !advance_interest !advance_repayment'),
    ('central_bank_pays', 'agents', ('central_bank',), 'The central bank gives its profit to the government',
     'profit !central_bank_transfer'),
    ('deposit_interest_day', 'agents', ('household', *FIRMS), 'Banks pay interest on deposits',
     '=deposit_interest !deposit_interest'),
    ('wage_day', 'agents', (*FIRMS, 'government'), 'Wages are paid', '!wage_payment !public_wages'),
    ('dole_day', 'agents', ('government',), 'Unemployed workers receive a benefit', '!dole_payment'),
    ('accounts_closed', 'agents', (*FIRMS, 'bank'), 'Firms and banks calculate profits, taxes and dividends',
     'inventories bond_income deposit_cost profit taxes dividends cash_flow profit_rate'),
    ('tax_day', 'agents', ('household', *FIRMS, 'bank'), 'Taxes are paid',
     '~taxes !income_tax !profit_tax !bank_tax'),
    ('firms_fail', 'accounting', FIRMS, 'Bankruptcies of firms', ''),
    ('banks_fail', 'accounting', ('bank',), 'Bankruptcies of banks', ''),
    ('dividends_declared', 'agents', (*FIRMS, 'bank'), 'Firms and banks pay dividends',
     '!dividend_payment !bank_dividend_payment'),
    ('dividends_received', 'agents', ('dividend_fund',), 'Households receive the dividends', '!dividend_share'),
    ('deposit_market_opens', 'market', ('deposit_market',), 'Households and firms choose their deposit bank',
     '@change_probability !deposit_transfer'),
    ('bond_plans', 'agents', ('bank', 'government'), 'The government calculates the new bonds, banks their demand',
     'bond_demand bond_issue'),
    ('bonds_sold', 'agents', ('government',), 'Banks buy new bonds, the central bank buys the rest',
     'placed_share !bank_bond_purchase !central_bank_bond_purchase'),
    ('cash_advance_day', 'agents', ('bank',), 'The central bank lends reserves to banks that lack them',
     'advance_demand !new_advance')]


def e(party, instrument, side, sign, only_if=None):
    return {'party': party, 'instrument': instrument, 'side': side, 'sign': sign,
            **({'only_if': only_if} if only_if else {})}


def loses(party):  # a depositor: the reserves of its bank fall with its deposits
    return [e(party, 'deposits', 'asset', -1), e(f'{party}_bank', 'deposits', 'liability', -1)]


def gains(party):
    return [e(party, 'deposits', 'asset', 1), e(f'{party}_bank', 'deposits', 'liability', 1)]


OTHER = 'different_banks'
OUT, IN = e('payer_bank', 'reserves', 'asset', -1, OTHER), e('receiver_bank', 'reserves', 'asset', 1, OTHER)
MOVE = [*loses('payer'), *gains('receiver'), OUT, IN]
TO_BANK = [*loses('payer'), OUT, IN]                       # the receiver is a bank
FROM_BANK = [*gains('receiver'), OUT, IN]                  # the payer is a bank
TO_STATE = [*loses('payer'), e('payer_bank', 'reserves', 'asset', -1), e('receiver', 'reserves', 'asset', 1)]
FROM_STATE = [e('payer', 'reserves', 'asset', -1), *gains('receiver'), e('receiver_bank', 'reserves', 'asset', 1)]
RESERVES = [e('payer', 'reserves', 'asset', -1), e('receiver', 'reserves', 'asset', 1)]
TO_CB = [e('payer', 'reserves', 'asset', -1), e('receiver', 'reserves', 'liability', -1)]
FROM_CB = [e('payer', 'reserves', 'liability', 1), e('receiver', 'reserves', 'asset', 1)]


def owed(instrument, sign):
    """The payer lends (1), or repays to the receiver (-1)."""
    debtor, lender = ('receiver', 'payer') if sign > 0 else ('payer', 'receiver')
    return [e(lender, instrument, 'asset', sign), e(debtor, instrument, 'liability', sign)]


# id, label, payers, receivers, amount, row of the flow matrix, effects, if money is missing, more
TRANSACTIONS = [
    ('new_loan', 'New loans', ['bank'], FIRMS, 'quantity', 'loans', [*owed('loans', 1), *FROM_BANK], 'overdraft', 'credit'),
    ('capital_purchase', 'Investment', ['cg_firm'], ['kg_firm'], 'cg_firm.investment_cost', 'investment', MOVE,
     'pay_available', 'capital'),
    ('consumption_payment', 'Consumption', ['household'], ['cg_firm'], 'price * quantity', 'consumption', MOVE,
     'pay_available', ''),
    ('loan_interest', 'Interest on loans', FIRMS, ['bank'], 'cg_firm.interest_due', 'loan_interest', TO_BANK, 'default', ''),
    ('loan_repayment', 'Repayment of loans', FIRMS, ['bank'], 'cg_firm.principal_due', 'loans',
     [*owed('loans', -1), *TO_BANK], 'default', 'credit'),
    ('bank_bond_interest', 'Interest on bonds', ['government'], ['bank'], 'bank.bond_income', 'bond_interest', RESERVES,
     'overdraft', ''),
    ('central_bank_bond_interest', 'Interest on bonds', ['government'], ['central_bank'], 'government.bond_interest',
     'bond_interest', TO_CB, 'overdraft', ''),
    ('bank_bond_repayment', 'Repayment of bonds', ['government'], ['bank'], 'bank.bonds', 'bonds',
     [*owed('bonds', -1), *RESERVES], 'overdraft', 'credit'),
    ('central_bank_bond_repayment', 'Repayment of bonds', ['government'], ['central_bank'], 'central_bank.bonds', 'bonds',
     [*owed('bonds', -1), *TO_CB], 'overdraft', 'credit'),
    ('advance_interest', 'Interest on cash advances', ['bank'], ['central_bank'], 'bank.advance_cost', 'advance_interest',
     TO_CB, 'overdraft', ''),
    ('advance_repayment', 'Repayment of cash advances', ['bank'], ['central_bank'], 'bank.advances', 'advances',
     [*owed('advances', -1), *TO_CB], 'overdraft', 'credit'),
    ('central_bank_transfer', 'Profit of the central bank', ['central_bank'], ['government'], 'central_bank.profit',
     'central_bank_profit', FROM_CB, 'overdraft', ''),
    ('deposit_interest', 'Interest on deposits', ['bank'], ['household', *FIRMS], 'household.deposit_interest',
     'deposit_interest', [e('payer', 'deposits', 'liability', 1), e('receiver', 'deposits', 'asset', 1)], 'overdraft', ''),
    ('wage_payment', 'Wages', FIRMS, ['household'], 'household.wage_income', 'wages', MOVE, 'default', ''),
    ('public_wages', 'Wages', ['government'], ['household'], 'household.wage_income', 'wages', FROM_STATE, 'overdraft', ''),
    ('dole_payment', 'Unemployment benefits', ['government'], ['household'], 'household.benefit', 'dole', FROM_STATE,
     'overdraft', ''),
    ('income_tax', 'Taxes', ['household'], ['government'], 'household.taxes', 'taxes', TO_STATE, 'pay_available', ''),
    ('profit_tax', 'Taxes', FIRMS, ['government'], 'cg_firm.taxes', 'taxes', TO_STATE, 'pay_available', ''),
    ('bank_tax', 'Taxes', ['bank'], ['government'], 'bank.taxes', 'taxes', RESERVES, 'overdraft', ''),
    ('dividend_payment', 'Dividends', FIRMS, ['dividend_fund'], 'cg_firm.dividends', 'dividends', MOVE, 'pay_available', ''),
    ('bank_dividend_payment', 'Dividends', ['bank'], ['dividend_fund'], 'bank.dividends', 'dividends', FROM_BANK,
     'overdraft', ''),
    ('dividend_share', 'Dividends', ['dividend_fund'], ['household'], 'household.dividends', 'dividends', MOVE,
     'pay_available', ''),
    ('deposit_transfer', 'Deposits moved to another bank', ['bank'], ['bank'], 'household.deposits', 'deposit_transfer',
     [e('payer', 'deposits', 'liability', -1), e('receiver', 'deposits', 'liability', 1), *RESERVES], 'overdraft', ''),
    ('bank_bond_purchase', 'New bonds', ['bank'], ['government'], 'bank.bond_demand', 'bonds',
     [*owed('bonds', 1), *RESERVES], 'overdraft', 'credit'),
    ('central_bank_bond_purchase', 'New bonds', ['central_bank'], ['government'], 'government.bond_issue', 'bonds',
     [*owed('bonds', 1), *FROM_CB], 'overdraft', 'credit'),
    ('new_advance', 'New cash advances', ['central_bank'], ['bank'], 'bank.advance_demand', 'advances',
     [*owed('advances', 1), *FROM_CB], 'overdraft', 'credit'),
    ('machine_sale', 'Forced sale of machines', ['household'], ['cg_firm'], 'bankruptcy', 'machine_sale', MOVE,
     'pay_available', 'capital'),
    ('bad_debt', 'Loans lost', ['bank'], FIRMS, 'bankruptcy', 'bad_debt',
     [e('payer', 'loans', 'asset', -1), e('receiver', 'loans', 'liability', -1)], None, 'write_off'),
    ('deposit_cut', 'Deposits lost', ['household', *FIRMS, 'dividend_fund'], ['bank'], 'bankruptcy', 'deposit_cut',
     [e('payer', 'deposits', 'asset', -1), e('receiver', 'deposits', 'liability', -1)], None, 'write_off')]
INSTRUMENTS = [
    ('deposits', 'Deposits', ['household', *FIRMS, 'dividend_fund'], ['bank'], None),
    ('loans', 'Loans', ['bank'], FIRMS, 'model.duration'),
    ('bonds', 'Bonds', ['bank', 'central_bank'], ['government'], 'model.bond_duration'),
    ('reserves', 'Reserves', ['bank', 'government'], ['central_bank'], None),
    ('advances', 'Cash advances', ['central_bank'], ['bank'], 'model.bond_duration'),
    ('consumption_goods', 'Consumption goods', ['cg_firm'], None, 'unit cost of production'),
    ('capital_goods', 'Capital goods', ['cg_firm', 'kg_firm'], None,
     'machines in use at their price less amortization, inventories at unit cost')]
AGENTS = [  # id, class, prefix, sector, symbol of the number, role, rule
    ('household', 'Household', 'HH', 'households', r'\Phi_H', 'Works, consumes, holds deposits and owns firms and banks', None),
    ('cg_firm', 'ConsumptionFirm', 'CF', 'consumption_firms', r'\Phi_C', 'Produces consumption goods with labor and capital', {
        'when': ['payment_missed', 'negative_net_worth'], 'claims': 'loans', 'write_off': 'bad_debt',
        'owners': ['household'], 'rescue': 'machine_sale', 'repayment': 'loan_repayment',
        'collateral': {'instrument': 'capital_goods', 'recovery': 'model.haircut'}}),
    ('kg_firm', 'CapitalFirm', 'KF', 'capital_firms', r'\Phi_K', 'Produces machines with labor', {
        'when': ['payment_missed', 'negative_net_worth'], 'claims': 'loans', 'write_off': 'bad_debt'}),
    ('bank', 'Bank', 'BK', 'banks', r'\Phi_B', 'Takes deposits, grants loans and buys bonds', {
        'when': ['negative_net_worth'], 'claims': 'deposits', 'write_off': 'deposit_cut',
        'capital_ratio': {'ratio': 'model.min_capital', 'assets': 'loans'}}),
    ('government', 'Government', 'GV', 'government', '1', 'Employs workers, taxes, pays benefits and issues bonds', None),
    ('central_bank', 'CentralBank', 'CB', 'central_bank', '1', 'Issues reserves, buys bonds, lends to banks', None),
    ('dividend_fund', 'DividendFund', 'DF', 'households', '1',
     'Collects all dividends and divides them among the households in proportion to their wealth', None)]
MARKETS = [  # id, class, good, demand, supply, partners, choice, better offer, budget limited, settlement
    ('capital_market', 'CapitalMarket', 'capital goods', ['cg_firm'], ['kg_firm'], 'goods_partners', 'goods_choice',
     'lower', False, 'capital_purchase'),
    ('credit_market', 'CreditMarket', 'credit', FIRMS, ['bank'], 'bank_partners', 'bank_choice', 'lower', False, 'new_loan'),
    ('labor_market', 'LaborMarket', 'labor', [*FIRMS, 'government'], ['household'], 'job_partners', None, 'lower', False,
     'wage_payment'),
    ('goods_market', 'GoodsMarket', 'consumption goods', ['household'], ['cg_firm'], 'goods_partners', 'goods_choice',
     'lower', True, 'consumption_payment'),
    ('deposit_market', 'DepositMarket', 'deposits', ['household', *FIRMS], ['bank'], 'bank_partners', 'bank_choice',
     'higher', False, 'deposit_interest')]
INDICATORS = [
    {'id': 'output', 'variables': ['cg_firm.output', 'kg_firm.output']},
    {'id': 'consumption', 'variables': ['cg_firm.sales']},
    {'id': 'investment', 'variables': ['cg_firm.investment']},
    {'id': 'unemployment', 'variables': ['labor_market.unemployment_rate']},
    {'id': 'inflation', 'variables': ['goods_market.average_price'], 'growth': True},
    {'id': 'markup', 'variables': ['cg_firm.markup'], 'statistic': 'mean'},
    {'id': 'inventories', 'variables': ['cg_firm.inventories']},
    {'id': 'inventories_to_sales', 'variables': ['cg_firm.inventories'], 'divided_by': ['cg_firm.sales']},
    {'id': 'bank_leverage', 'variables': ['bank.loans'], 'divided_by': ['bank.net_worth']},
    {'id': 'firm_size', 'variables': ['cg_firm.output']},
    {'id': 'firm_investment', 'variables': ['cg_firm.investment']}]

# id, category, question, what speaks for the choice, items, chosen option, other option
ISSUES = [
    ('deposits_in_credit_demand', 'contradiction',
     'Do firms subtract the deposits they already hold when they ask for credit?',
     'As printed (equation 3.11), a consumption firm would ask for 300 in the steady state, but its new loan is 52 '
     '(Appendix A). Minus its deposits of 250 it asks for 50.',
     ['cg_firm.credit_demand', 'kg_firm.credit_demand'], 'Yes, they only borrow what is missing',
     'No, as printed in equation 3.11'),
    ('wages_of_employed', 'missing', 'What wage do workers get who keep their job?',
     'The paper only says that workers ask for a wage when they are hired. Public and private wages must follow prices.',
     ['household.wage_income', 'wage_payment', 'public_wages'], 'The wage that they ask for in each period',
     'The wage of the day on which they were hired'),
    ('labor_cost_in_prices', 'deviation', 'Which labor cost per unit do consumption firms use to set their price?',
     'Workers per unit of desired output, as printed in equation 3.6, has no value if a firm wants to produce nothing, '
     'and is too low above full capacity. In all other cases it equals the inverse of the productivity of a worker.',
     ['cg_firm.price', 'kg_firm.price'], 'The wage divided by the productivity of a worker', 'As printed'),
    ('whole_workers', 'missing', 'How is the demand for labor rounded to whole workers?', 'The paper does not say.',
     ['cg_firm.labor_demand', 'kg_firm.labor_demand', 'cg_firm.leavers', 'kg_firm.leavers', 'government.leavers'],
     'To the nearest number', 'Always up'),
    ('rationed_investment', 'missing', 'What does a firm do if its bank grants less than it asked for?',
     'The paper does not say. Without a rule it would buy the machines and then be unable to pay its wages.',
     ['cg_firm.investment_budget'], 'It buys fewer machines', 'It keeps its plan'),
    ('lending_limit', 'missing', 'Is there a limit to the sum of the new loans of a bank?',
     'The paper names a lowest capital ratio of 6%, but no rule that follows from it.',
     ['bank.lending_limit'], 'Loans must not exceed net worth divided by 6%', 'No limit'),
    ('loan_offer', 'missing', 'How large is the loan that a bank offers if the full amount does not pay?',
     'The paper describes the tree of payments, not the solution. The expected return is zero exactly for the amount '
     'given here, which was tested against the tree.',
     ['bank.cg_loan', 'bank.kg_loan'], 'The largest loan with an expected return of zero', 'None'),
    ('risk_aversion_value', 'contradiction', 'Which probability of default gives the risk aversion of banks?',
     'Appendix A says 1%. The values of Table 3, 3.92245 and 21.51335, follow from 2%.',
     ['model.default_probability', 'cg_firm.risk_aversion', 'kg_firm.risk_aversion'], '2%, as in Table 3', '1%, as in the text'),
    ('dividend_way', 'deviation', 'How do dividends reach the households?',
     'Each firm and bank would pay 8000 households in each period, a million payments. Through one fund, which keeps '
     'nothing, every household gets the same amount.',
     ['dividend_payment', 'bank_dividend_payment', 'dividend_share'], 'Through a fund that divides all of them',
     'Each firm pays each household'),
    ('bond_shares', 'missing', 'Who gets the bonds if banks want more than the government issues?',
     'The paper only says that the central bank buys the rest.', ['government.placed_share'],
     'All banks get the same share of their demand', 'The first banks get all')]


# ----------------------------------------------------------------------
# from the tables above to the specification
# ----------------------------------------------------------------------

def variables():
    """{id: variable}, without provenance."""
    found = {}
    tables = {'model': ('', PARAMETERS), **VARIABLES}
    for owner, (index, text) in tables.items():
        for line in filter(str.strip, text.split('\n')):
            code, symbol, description, unit, nature, start, *by = [p.strip() for p in line.split(' | ')]
            name, model = f'{owner}.{code}', owner == 'model'
            v = found[name] = {
                'id': name, 'kind': 'parameter' if model else 'variable', 'owner': owner, 'code_name': code,
                'symbol': symbol if model else with_index(symbol, index, 't'),
                'description': description if owner not in FIRMS else
                f'{description} ({"consumption" if owner == "cg_firm" else "capital"} firms)',
                'unit': unit, 'nature': nature, 'determination': 'exogenous' if model or by == ['given'] else 'endogenous',
                'timing': 'constant' if model or by == ['given'] else 'end_of_period' if nature == 'stock' else 'during_period',
                'observed': not model and owner not in ('household', 'dividend_fund') and by != ['given'],
                'initial': {'type': 'calibrated'} if start == 'solved' else {'type': 'computed', 'placeholder': 0}
                if start == '-' else {'type': 'constant', 'value': float(start) if '.' in start else int(start)}}
            v['description'] = v['description'].replace(' of a firm (', ' (')
            if by and by != ['given']:
                v['determined_by'] = by[0]
            if model:
                v['calibration_class'] = 'derived' if start == 'solved' else \
                    'pre_steady_state' if code in _steady_names() else 'free'
                v['value_reference'] = 'Appendix A' if start == 'solved' else 'Table 3'
            if code in POSITIVE:
                v['bounds'] = {'exclusive_min': 0}
            if name in ACCOUNTS:
                instrument, side, unit_value = ACCOUNTS[name]
                v['balance_sheet'] = {'instrument': instrument, 'side': side,
                                      **({'unit_value': unit_value} if unit_value else {})}
    found['household.unemployed']['bounds'] = {'min': 0, 'max': 1}
    found['cg_firm.recovery_share']['bounds'] = {'min': 0, 'max': 1}
    return found


def _steady_names():
    return {n for _, formula in STEADY for n in expressions.names(formula)}


def with_index(symbol, index, time):
    main, _, own = symbol.partition('_')
    index = ','.join(p for p in (own.strip('{}'), index, time) if p)
    return f'{main}_{{{index}}}' if index else main


def _input(owner, name, known, equation=None):
    """The entry of an input from its name."""
    if equation in ('cg_loan', 'kg_loan') and name in LOAN_INPUTS:
        found = LOAN_INPUTS[name]
        return {'name': name, **(found if isinstance(found, dict) else found(equation.replace('_loan', '_firm')))}
    if name in INPUTS:
        entry = {'name': name, **INPUTS[name]}
        if name == 'last_deposit_rate' and owner == 'bank':
            entry.pop('over')
        return entry
    entry, short = {'name': name}, name
    if name in spec.SWITCHING_PRICES:
        price = {'goods_market': 'cg_firm.price', 'capital_market': 'kg_firm.price',
                 'credit_market': 'bank.loan_rate', 'deposit_market': 'bank.deposit_rate'}[owner]
        return {**entry, 'variable': price}
    for pattern, more in ((r'mean_last_(.*)', {'lag': 1, 'over': owner, 'aggregate': 'mean'}),
                          (r'sum20_(.*)', {'lag': 1, 'window': 20, 'aggregate': 'sum'}),
                          (r'past20_(.*)', {'lag': 20}), (r'last_(.*)', {'lag': 1})):
        match = re.fullmatch(pattern, name)
        if match:
            short = match.group(1)
            entry.update(more)
            break
    for place in (owner, 'model'):
        if f'{place}.{short}' in known:
            return {**entry, 'variable': f'{place}.{short}'}
    raise KeyError(f'{owner}: {name}')


def _steady_input(owner, name, known):
    order = {k: v for k, v in known.items()}
    short = re.sub(r'^(last_|past20_)', '', name)
    if not name.startswith('all_') and f'model.{short}' in order and short not in ('kg_price', 'cg_price'):
        entry = {'name': name, 'variable': f'model.{short}'}
        return entry
    return paper._input(owner, name, order)


def equations(known):
    """All equations, without place in the document."""
    found = []
    for owner, entries in EQUATIONS.items():
        for name, output, cases, examples in entries:
            texts = [t for case in cases for t in case if t]
            names = sorted({n for t in texts for n in expressions.names(t)},
                           key=lambda n: min(re.search(rf'\b{n}\b', t).start() + 1000 * i for i, t in enumerate(texts)
                                             if re.search(rf'\b{n}\b', t)))
            kind = 'expectation' if name.startswith('Expected') and len(cases) == 1 and 'expectation_weight' in names \
                else 'accounting_identity' if output in ('profit', 'cash_flow', 'capital_value', 'inventories', 'net_worth',
                                                         'bond_issue', 'capital') else \
                'definition' if output in ('capital_ratio', 'liquidity_ratio', 'wage_bill', 'unit_cost', 'amortization',
                                           'profit_rate') else 'behavioral'
            found.append({
                'id': f'{owner}.{output}', 'name': name, 'kind': kind, 'owner': owner,
                'inputs': [_input(owner, n, known, output) for n in names], 'output': {'variable': f'{owner}.{output}'},
                'cases': [{**({'when': w} if w else {}), 'expression': x} for w, x in cases],
                'examples': [{'inputs': dict(i), 'expected': r, 'note': 'Calculated by hand'} for i, r in examples]})
    for number, (left, formula) in enumerate(STEADY, 1):
        owner = left.split('.')[0]
        found.append({
            'id': f'{owner}.steady_{number}', 'name': f'Steady state {number}: {known[left]["description"]}',
            'kind': 'steady_state', 'owner': owner,
            'inputs': [{**_steady_input(owner, n, known), 'name': n.replace('__', '_')}
                       for n in sorted(expressions.names(formula))],
            'output': {'variable': left}, 'cases': [{'expression': formula.replace('__', '_')}], 'examples': []})
    for equation in found:
        equation['latex'] = latex(equation, known)
    return found


# ----------------------------------------------------------------------
# LaTeX
# ----------------------------------------------------------------------

def _symbol(entry, known, steady):
    if 'random_draw' in entry:
        return 'FN'
    if entry['name'] in spec.SWITCHING_PRICES:
        return {'new_price': 'p^{new}', 'old_price': 'p^{old}'}[entry['name']]
    v = known[entry['variable']]
    symbol, lag = v['symbol'], entry.get('lag', 0)
    if v['kind'] == 'parameter':
        return symbol
    if entry.get('window'):
        many = entry['window']
        text = f'\\sum_{{j=1}}^{{{many}}} ' + symbol.replace('t}', 't-j}')
    else:
        text = symbol.replace('t}', f't-{lag}}}') if lag else symbol
    if entry.get('aggregate') == 'mean':
        text = f'\\overline{{{text}}}'
    elif entry.get('aggregate') == 'sum' and not entry.get('window'):
        text = f'\\sum {text}'
    return text


def _tex(node, symbols, level=0):
    """LaTeX of a formula; ``level`` says when parentheses are needed."""
    if isinstance(node, ast.Constant):
        return f'{node.value}'
    if isinstance(node, ast.Name):
        text = symbols[node.id]
        return f'\\left({text}\\right)' if text.startswith('\\sum') and level else text
    if isinstance(node, ast.UnaryOp):
        return f'-{_tex(node.operand, symbols, 2)}'
    if isinstance(node, ast.Call):
        inside = [_tex(a, symbols) for a in node.args]
        if node.func.id == 'floor':
            return f'\\left\\lfloor {inside[0]}\\right\\rfloor'
        return f'\\{ {"log": "ln"}.get(node.func.id, node.func.id)}\\left({", ".join(inside)}\\right)'.replace('\\ ', '\\')
    if isinstance(node, ast.Compare):
        sign = {ast.Lt: '<', ast.LtE: r'\leq', ast.Gt: '>', ast.GtE: r'\geq'}[type(node.ops[0])]
        return f'{_tex(node.left, symbols)} {sign} {_tex(node.comparators[0], symbols)}'
    if isinstance(node.op, ast.Div):
        return f'\\frac{{{_tex(node.left, symbols)}}}{{{_tex(node.right, symbols)}}}'
    if isinstance(node.op, ast.Mult):
        return f'{_tex(node.left, symbols, 1)}\\,{_tex(node.right, symbols, 1)}'
    minus = isinstance(node.op, ast.Sub)
    text = f'{_tex(node.left, symbols)} {"-" if minus else "+"} {_tex(node.right, symbols, 1 if minus else 0)}'
    return f'\\left({text}\\right)' if level else text


def latex(equation, known):
    steady = equation['kind'] == 'steady_state'
    symbols = {i['name']: _symbol(i, known, steady) for i in equation['inputs']}
    left = known[equation['output']['variable']]['symbol']

    def tex(text):
        return _tex(expressions.parse(text), symbols)
    cases = equation['cases']
    if len(cases) == 1:
        return f'{left} = {tex(cases[0]["expression"])}'
    rows = [f'{tex(c["expression"])} & ' + (f'\\text{{if }} {tex(c["when"])}' if 'when' in c else r'\text{otherwise}')
            for c in cases]
    return f'{left} = \\begin{{cases}} ' + r' \\ '.join(rows) + r' \end{cases}'


TITLES = {'cg_firm': 'Consumption firms', 'kg_firm': 'Capital firms', 'household': 'Households', 'bank': 'Banks',
          'government': 'The government', 'central_bank': 'The central bank', 'goods_market': 'Market for consumption goods',
          'capital_market': 'Market for capital goods', 'credit_market': 'Credit market', 'deposit_market': 'Deposit market'}


def document(known, all_equations):
    """(LaTeX text, {id of an item: (first line, last line)})."""
    lines, places = [], {}

    def put(text, item=None):
        start = len(lines) + 1
        lines.extend(text.split('\n'))
        if item:
            places[item] = (start, len(lines))

    def clean(text):
        return text.replace('%', r'\%').replace('_', r'\_').replace('&', r'\&')
    put(r'''\documentclass[11pt]{article}
\usepackage[margin=2.2cm]{geometry}
\usepackage{amsmath,longtable,booktabs}
\allowdisplaybreaks
\title{A benchmark model with economic agents and consistent accounts}
\author{Example of EcoSimStudio, after Caiani et al.\ (2016)}
\date{}
\begin{document}
\maketitle

This is the benchmark model of A.\ Caiani, A.\ Godin, E.\ Caverzasi, M.\ Gallegati, S.\ Kinsella and
J.\ E.\ Stiglitz, ``Agent based-stock flow consistent macroeconomics: Towards a benchmark model'',
\emph{Journal of Economic Dynamics and Control} 69 (2016), 375--408. The equations are written as they are
used in the program. Section~\ref{sec:choices} lists where they differ from the article, and why. One period is
a quarter.

\section{Economic agents}
\begin{itemize}''')
    for name, *_, role, _ in AGENTS:
        put(f'\\item {TITLES.get(name, "Dividend fund")}: {SIZES[name]}. {role}.', name)
    put(r'''\end{itemize}

\section{Order of events}
\begin{enumerate}''')
    for name, _, _, text, _ in PHASES:
        put(f'\\item {clean(text)}.', name)
    put(r'''\end{enumerate}

\section{Markets}
\begin{itemize}''')
    for name, _, good, demand, supply, partners, choice, *_ in MARKETS:
        text = ('Employers fill each vacant job with the cheapest of $\\chi_n$ applicants' if not choice else
                f'Each buyer observes ${known["model." + partners]["symbol"]}$ sellers and leaves the last partner for a '
                f'better one with a probability that depends on ${known["model." + choice]["symbol"]}$')
        put(f'\\item {good[0].upper()}{good[1:]}. {text}.', name)
    put(r'''\end{itemize}

\section{Payments}
Each payment changes the balance sheets of both sides and of their banks.
\begin{itemize}''')
    for name, label, payer, receiver, *_ in TRANSACTIONS:
        put(f'\\item {label}: from {clean(", ".join(payer))} to {clean(", ".join(receiver))}.', name)
    put(r'''\end{itemize}

\section{Behavior}''')
    own = [q for q in all_equations if q['kind'] != 'steady_state']
    for owner in EQUATIONS:
        put(f'\n\\subsection{{{TITLES[owner]}}}')
        if owner == 'household':
            put('$FN$ is a random number from a folded normal distribution with the spread $\\sigma_{FN}$.')
        for q in own:
            if q['owner'] == owner:
                put(f'{q["name"]}:')
                put(f'\\begin{{equation}}\n{q["latex"]}\n\\end{{equation}}', q['id'])
    put(r'''
\subsection{Bankruptcies}
A firm is bankrupt if it cannot pay its wages or serve its debt, or if its net worth is negative. The households
buy the machines of a bankrupt consumption firm for the share $\iota$ of their value, in proportion to their wealth,
and the lenders divide the revenue. The rest of the debt is lost. The machines stay in the firm, which goes on.
A bank is bankrupt if its net worth is negative. Its deposits are cut in proportion until its net worth is the share
$CR^{min}$ of its loans.

\section{Steady state}
All real quantities are constant and prices grow at the rate $g_{ss}$ before the start. The equations describe
one economic agent of each type.''')
    for q in all_equations:
        if q['kind'] == 'steady_state':
            put(f'\\begin{{equation}}\n{q["latex"]}\n\\end{{equation}}', q['id'])
    put(r'''
\section{Choices}\label{sec:choices}
\begin{itemize}''')
    for name, _, question, evidence, _, chosen, _ in ISSUES:
        put(f'\\item {clean(question)} {clean(chosen)}. {clean(evidence)}', name)
    put(r'''\end{itemize}

\section{Variables and parameters}
\begin{longtable}{llp{8.6cm}ll}
\toprule Owner & Symbol & Meaning & Unit & Start \\ \midrule \endhead''')
    for v in known.values():
        start = {'calibrated': 'steady state', 'computed': '--'}.get(v['initial']['type'], v['initial'].get('value'))
        put(f'{clean(v["owner"])} & ${v["symbol"]}$ & {clean(v["description"])} & {clean(v["unit"])} & {start} \\\\', v['id'])
    put(r'''\bottomrule
\end{longtable}
\end{document}''')
    return '\n'.join(lines) + '\n', places


# ----------------------------------------------------------------------
# the specification
# ----------------------------------------------------------------------

def parts(periods=250, runs=2, burn_in=100):
    """(specification, LaTeX document)."""
    known = variables()
    all_equations = equations(known)
    text, places = document(known, all_equations)
    decided = {item: issue[0] for issue in ISSUES for item in issue[4]}

    def sure(item):
        first, last = places[item]
        place = {'document': TEX, 'format': 'latex', 'file': TEX, 'line_start': first, 'line_end': last}
        return {'status': 'decided' if item in decided else 'confirmed', 'confidence': 'high', 'locations': [place],
                **({'issue': decided[item]} if item in decided else {})}
    phases = []
    for number, (name, kind, actors, _, actions) in enumerate(PHASES, 1):
        members = actors
        if kind == 'market':
            market = next(m for m in MARKETS if m[0] == actors[0])
            members = [*market[3], *market[4]]
        found = []
        for word in actions.split():
            if word[0] == '!':
                found.append({'uses': 'transaction', 'ref': word[1:]})
            elif word[0] == '@':
                found.append({'uses': 'equation', 'ref': f'{actors[0]}.{word[1:]}'})
            else:
                owners = {'~': ['household'], '=': FIRMS}.get(word[0], members)
                if word == '~taxes':
                    owners = ['household']
                found += [{'uses': 'equation', 'ref': f'{a}.{word.strip("~=")}', 'actor': a} for a in owners
                          if any(q['id'] == f'{a}.{word.strip("~=")}' for q in all_equations)
                          and not (word == 'taxes' and a == 'household')]
        phases.append({'order': number, 'id': name, 'kind': kind, 'actors': list(actors), 'actions': found,
                       'document_event': str(number), 'provenance': sure(name)})
    transactions = []
    for name, label, payer, receiver, amount, row, effects, shortage, more in TRANSACTIONS:
        transactions.append({
            'id': name, 'label': label, 'payer': list(payer), 'receiver': list(receiver), 'amount': amount,
            'instrument': 'reserves' if effects[0]['party'] == 'payer' and any(
                x['party'] == 'payer' and x['instrument'] == 'reserves' for x in effects) else 'deposits',
            'flow_row': row, 'effects': effects, 'provenance': sure(name),
            **({'kind': more} if more in ('credit', 'write_off') else {}),
            **({'payer_account': 'capital'} if more == 'capital' else {}),
            **({'receiver_account': 'capital'} if name == 'machine_sale' else {}),
            **({'if_insufficient_funds': shortage} if shortage else {})})
    markets = []
    for name, class_name, good, demand, supply, partners, choice, better, limited, settled in MARKETS:
        switching = {'rule': 'partner_switching', 'partners_observed': f'model.{partners}', 'better_offer': better,
                     'intensity_of_choice': f'model.{choice}', 'switching_equation': f'{name}.change_probability',
                     'keeps_partner': True}
        one = name in ('credit_market', 'deposit_market')
        markets.append({
            'id': name, 'class_name': class_name, 'space_name': '_'.join(w.capitalize() for w in name.split('_')),
            'good': good, 'demand_side': list(demand), 'supply_side': list(supply),
            'matching': switching if choice else {'rule': 'best_price', 'partners_observed': f'model.{partners}',
                                                  'observed_per': 'unit', 'better_offer': better},
            'rationing': {'demand_order': 'random', 'budget_limited': limited,
                          'residual_demand': 'unsatisfied' if one else 'try_observed_partners'},
            'price_rule': 'posted_by_supplier',
            'settlement': [settled, 'public_wages'] if name == 'labor_market' else [settled], 'provenance': sure(name)})
    instruments = [{'id': n, 'label': label, 'kind': 'financial' if issuers else 'real', 'holders': list(holders),
                    **({'issuers': list(issuers)} if issuers else {'valuation': last}),
                    **({'contract': {'duration': last}} if issuers and last else {})}
                   for n, label, holders, issuers, last in INSTRUMENTS]

    def scenario(name, title, **more):
        return {'id': name, 'name': title, 'runs': runs, 'periods': periods, 'burn_in': min(burn_in, periods // 2), 'seed': 2016, **more}
    data = {
        'schema_version': '1.0',
        'metadata': {
            'model_id': 'benchmark_model', 'name': 'Benchmark model', 'language': 'en',
            'description': 'The benchmark model of Caiani et al. (2016): households, consumption and capital firms, banks, '
                           'a government and a central bank, with consistent accounts, credit and bankruptcies',
            'references': ['Caiani, A., Godin, A., Caverzasi, E., Gallegati, M., Kinsella, S., Stiglitz, J. E. (2016). Agent '
                           'based-stock flow consistent macroeconomics: Towards a benchmark model. Journal of Economic '
                           'Dynamics and Control 69, 375-408'],
            'period': {'unit': 'quarter', 'provenance': {'status': 'confirmed', 'confidence': 'high'}},
            'documents': [{'path': TEX, 'format': 'latex', 'sha256': digest(text.encode('utf-8')), 'main': True}]},
        'agents': [{'id': n, 'class_name': c, 'prefix': p, 'sector': s, 'role': role,
                    'population': {'value': SIZES[n], 'symbol': symbol},
                    **({'bankruptcy': rule} if rule else {}), 'provenance': sure(n)}
                   for n, c, p, s, symbol, role, rule in AGENTS],
        'variables': [{**v, 'provenance': sure(v['id'])} for v in known.values()],
        'equations': [{**q, 'provenance': sure(q['id'])} for q in all_equations],
        'markets': markets, 'instruments': instruments, 'transactions': transactions, 'phases': phases,
        'indicators': INDICATORS,
        'scenarios': [scenario('baseline', 'Baseline', baseline=True),
                      scenario('stronger_accelerator', 'Investment reacts twice as much to capacity utilization', changes=[
                          {'variable': 'model.utilization_weight', 'value': {'type': 'constant', 'value': 0.04}}])],
        'issues': [{'id': n, 'category': category, 'blocking': True, 'status': 'decided', 'question': question,
                    'evidence': evidence, 'items': items,
                    'options': [{'id': 'chosen', 'label': chosen, 'recommended': True}, {'id': 'other_way', 'label': other}],
                    'decision': {'option': 'chosen', 'decided_by': PERSON, 'decided_at': WHEN}}
                   for n, category, question, evidence, items, chosen, other in ISSUES],
        'approval': {'state': 'draft'}}
    return data, text


def request(data):
    """The calibration request of the steady state."""
    return {'schema_version': '1.0', 'document': 'request', 'spec_hash': spec.content_hash(data), 'scenario': 'baseline',
            'routines': [dict(paper.REQUEST)], 'output': generate.CONFIG_FILES[1]}


# ----------------------------------------------------------------------
# code
# ----------------------------------------------------------------------

def body(equation):
    """The body of the function of an equation, from its cases."""
    def python(text):
        return re.sub(r'\b(log|exp|sqrt)\(', r'math.\1(', text)
    lines = []
    for case in equation['cases']:
        if 'when' in case:
            lines += [f'if {python(case["when"])}:', f'    return {python(case["expression"])}']
        else:
            lines.append(f'return {python(case["expression"])}')
    return lines


def equation_files(data):
    """{path: source} of all equations."""
    files = {}
    for path, source in generate.skeletons(spec.Spec(data)).items():
        if path.startswith('agents/equations/') and not path.endswith('__init__.py'):
            for q in data['equations']:
                stub = f'        raise NotImplementedError({q["id"]!r})'
                if q['kind'] != 'steady_state' and stub in source:
                    source = source.replace(stub, '\n'.join(f'        {line}' for line in body(q)))
            files[path] = source
    return files


def code_files(data):
    """{path: source} of everything that is not a fixed part."""
    return {**equation_files(data), **{p.relative_to(CODE).as_posix(): p.read_text(encoding='utf-8')
                                       for p in sorted(CODE.rglob('*.py'))}}


def build(target, change=None, person=PERSON, allow=True, **choices):
    """The complete project, calibrated. ``change`` edits the specification first."""
    root = Path(target)
    data, text = parts(**choices)
    if change:
        change(data)
    (root / TEX).parent.mkdir(parents=True, exist_ok=True)
    (root / TEX).write_text(text, encoding='utf-8')
    write_json(root / SPEC, data)
    spec.approve(root, person, spec.content_hash(data))
    generate.write_configuration(root)
    generate.write_skeleton(root)
    for path, source in code_files(data).items():
        (root / path).write_text(source, encoding='utf-8')
        guard.after_write(root, 'code-generator', 'Write', {'file_path': str(root / path)})
    name = f'{calibration.REQUESTS}/steady_state.json'
    write_json(root / name, request(spec.load(root)))
    calibration.approve(root, name, person)
    calibration.run(root, name)
    for result in calibration.results_to_accept(root):
        record_approval(root, 'calibration_result', result['content'], person)
    if allow:
        record_approval(root, 'first_run', validation.imported_modules(root, None), person)
    return root


# ----------------------------------------------------------------------
# the example project BenchmarkModel
# ----------------------------------------------------------------------

BY_HAND = ('Done without a Claude agent: document, inventory and specification of this example were written '
           'together. The automatic checks of this stage passed')


def inventory(root, data):
    """Every displayed equation of the document, with the items of the specification at its place."""
    found, places = documents.write_scan(root), {}
    for part in ('equations', 'transactions', 'variables'):
        for item in data[part]:
            for place in item['provenance']['locations']:
                places.setdefault(place['line_start'], []).append(item['id'])
    items = []
    for number, e in enumerate(found['equations'], 1):
        inside = [name for line in range(e['line_start'], e['line_end'] + 1) for name in places.get(line, [])]
        items.append({'id': inside[0].replace('.', '_') if inside else f'equation_{number}', 'type': 'equation',
                      'content': e['content'], 'confidence': 'high', **({'used_in': inside} if inside else {}),
                      'locations': [{'document': TEX, 'format': 'latex', 'file': e['file'],
                                     'line_start': e['line_start'], 'line_end': e['line_end']}]})
    return {'schema_version': '1.0', 'items': items, 'differences': [], 'documents': [{
        'path': TEX, 'format': 'latex', 'main': True, 'status': 'complete', 'sha256': digest((root / TEX).read_bytes()),
        'included_files': found['included_files'], 'macros': found['macros']}]}


def example(target, echo=print, **choices):
    """A project for the application. The program itself does all stages from the approval on."""
    root = Path(target)
    if root.exists():
        raise SystemExit(f'{root} exists already; choose another folder or remove it first')
    data, text = parts(**choices)
    (root / TEX).parent.mkdir(parents=True)
    (root / TEX).write_text(text, encoding='utf-8')
    claude_setup.setup(root, write=True)
    write_json(root / SPEC, data)
    write_json(root / INVENTORY, inventory(root, data))
    problems = blocking(documents.check_inventory(root) + documents.check_places(root, data) + spec.check(data))
    if problems:
        raise SystemExit('\n'.join(f['message'] for f in problems))
    state, progress = workflow.load(root), workflow._progress(root)
    progress['applied'] = [i['id'] for i in data['issues']]
    write_json(root / workflow.CHECKED, data)
    write_json(root / workflow.PROGRESS, progress)
    for entry in state['stages'][:3]:
        entry.update(state='done', inputs_hash=workflow.inputs(root, entry['stage']), finished_at=workflow.now())
        progress['stages'][entry['stage']] = {'message': BY_HAND, 'findings': []}
    write_json(root / workflow.WORKFLOW, state)
    write_json(root / workflow.PROGRESS, progress)

    def stage(name):
        result = workflow.run_stage(root, name, echo=lambda event: echo(event.get('text', '')))
        if result != 'done':
            raise SystemExit(f'{name}: {result}: {workflow.status(root)["details"][name]}')
    if workflow.approve(root, PERSON, spec.content_hash(data)) != 'done':
        raise SystemExit('The approval did not succeed')
    stage('generate_config')
    generate.write_skeleton(root)
    for path, source in code_files(data).items():
        (root / path).write_text(source, encoding='utf-8')
        guard.after_write(root, 'code-generator', 'Write', {'file_path': str(root / path)})
    record_approval(root, 'first_run', validation.imported_modules(root, None), PERSON)
    stage('generate_code')
    name = f'{calibration.REQUESTS}/steady_state.json'
    write_json(root / name, request(spec.load(root)))
    calibration.approve(root, name, PERSON)
    calibration.run(root, name)
    for result in calibration.results_to_accept(root):
        record_approval(root, 'calibration_result', result['content'], PERSON)
    stage('calibrate')
    stage('verify')
    stage('run_analyse')
    return root


if __name__ == '__main__':
    example(sys.argv[1], echo=lambda text: print(text, flush=True))
