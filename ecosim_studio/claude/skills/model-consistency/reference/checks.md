# Consistency checks

*Automatic* checks are done by `validate_spec`; look at their findings and add evidence. The program does nothing for a check, or a part of it, that is marked *reading*. *Reading* checks need your judgment.

| Code | Check | Kind | Method and example |
|---|---|---|---|
| CS-01 | Symbol used but not defined | Automatic | A demand equation uses desired investment, which no equation determines. Also check limits of sums |
| CS-02 | Defined but never used | Automatic for parameters; reading for variables | A market average rate is defined, but the rate rule uses the bank's own last rate: probably one of them is wrong |
| CS-03 | Defined by itself | Automatic | `P = P(x)` in the same period: a function is announced but not given |
| CS-04 | One symbol for several quantities, or several for one | Reading | `k` as firm, capital stock and last index of a sum. Compare meaning and unit at each use. Store harmless variants as `aliases` |
| CS-05 | Conditions of cases overlap, can never hold, or leave a gap | Automatic | Two cases both require `u > 2`; or a combination of values has no case |
| CS-06 | Direction of effect | Reading | Change one input upwards. Does the output move as the text or economic sense says? Labor demand should rise with planned output |
| CS-07 | Units | Automatic | `1 - age` subtracts periods from a pure number; an amount of bonds without price is not money |
| CS-08 | One concept, two equations | Automatic if two equations determine one variable; otherwise reading | The pricing rule uses `1 + markup`, the steady state `1 - markup`. Compare each steady-state equation with its dynamic form |
| CS-09 | Time index | Reading | Stocks at the start or end of the period; expected values; interest on last period's deposits with last period's rate |
| CS-10 | Length of a period | Reading | List all durations, rates and histories. Do they fit one unit? Loans of 20 periods and weekly steps do not |
| CS-11 | Contradictory order of events | Reading | Compare every list, table, figure and paragraph that gives an order |
| CS-12 | Used before it is determined | Automatic | A price needed in phase 3 is set in phase 5, without a lag |
| CS-13 | Payment incomplete, or budget differs from payments | Automatic for each payment; reading for the budget | Add all payments of a sector and compare with its budget equation. Public wages must be an expense |
| CS-14 | Stock does not follow from flows | Reading | New stock = old stock + inflow − outflow + revaluation. Repayment is not the outstanding balance |
| CS-15 | Endogenous variable without rule | Automatic | Also: number of equations and unknowns differ |
| CS-16 | Parameter without value, distribution without parameters | Automatic | "Normal" without mean and standard deviation |
| CS-17 | Tables contradict each other | Automatic | One variable listed as exogenous and endogenous, or twice, or for the wrong agent |
| CS-18 | Differs from a named reference | Reading | Compare each equation with the cited one, term by term. Only for references that the user supplied |
| CS-19 | Fails with numbers | Automatic if values exist | Insert the steady-state values of document or reference. Both sides must agree |
| — | Payment named by a market **and** by a later event | None | No error: the program lets only the later event pay. Do not ask about it |
| CS-20 | Topic missing, or a question without a decision | Reading; open questions automatic | Use the list below |
| CS-21 | Supplied, but not said | Automatic | An item with status `inferred` that no question names |

## Topics that a complete model must settle

- What happens when an agent cannot pay, or has negative net worth
- Who buys what is offered but not sold, and what happens to unmet demand
- Who receives profits; how ownership is distributed
- How the government closes its budget; who buys its bonds, at which price and for how long
- What banks do below required reserves or capital
- Entry and exit of agents; how the number of agents stays constant
- When machines are scrapped, and what their value is then
- How the first period starts: partners, ages of loans and machines, past values for expectations

## Accounting convention

Signs in a budget equation depend on its left side. If the left side is new debt, expenses are positive on the right. If it is a surplus, income is positive. State the convention in the question, because papers mix them.
