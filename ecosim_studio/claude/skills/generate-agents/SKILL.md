---
name: generate-agents
description: Writes the behavior of economic agents - what each does in the phases of a period, which equations it calls, what it offers, demands and pays. Use at the generate-code stage after the equations pass their tests, or when phases, variables or inputs of an equation change.
---

# Write the economic agents

## Inputs

- `docs/model_spec.json`, approved: `agents`, `variables`, `phases`, `markets`, `transactions`
- Tested equations in `agents/equations/`
- `agents/<type>.py`: the program has written each class with one method per phase. The docstring lists the actions of the phase in their order.

## Procedure

For each method of the job:

1. Read the phase in the specification and the inputs of its equations. The time index of an input decides where it comes from: the current value or a past one.
2. Do the actions in the order of the docstring: read the inputs, call the equation, store the result in the agent's own variable, then pay.
3. In a **market phase** the method has the name of the phase on both sides of the market. It only places one demand or offer. The market then matches and settles.
4. In `traded` note the result of each trade: quantity bought or sold, money spent, partner.
5. If the class needs working values that are not variables of the specification, for example the list of employees, set them empty in the phase that uses them first, or in `start_run`.
6. Call `validate_code` after each class.

If the method exists already, the job names the items that have changed. Compare the call with the present names, order and lags of the inputs, and adapt only that. Leave everything else, and comments, as they are.

## What a class can use

| Need | Write |
|---|---|
| Own variable | `self.price` |
| Own value of an earlier period | `self.past('price')`, `self.past('price', 2)`, `self.past_values('sales', 4)` |
| Value of the economy (owner `model`) | `self.economy.wage` |
| An equation | `equations.price(...)`, with the arguments in the order of the function |
| Demand or offer | `self.market('goods_market').place_demand(self, quantity)`; `.place_offer(self, quantity, price)` |
| A payment | `paid = self.ledger.settle('wage_payment', payer, receiver, amount)`; `paid.amount` is what was really paid, `paid.status` is `paid`, `partly_paid` or `unpaid` |
| Money available for a payment | `self.ledger.funds(self, 'purchase')` |
| All agents of a type, or their sum | `self.members('household')`, `self.total('firm', 'dividends', lag=1)` |
| A random number | `self.simulation.random` for choices, `numpy.random` for values |

Example:

```python
def labor_market_opens(self):
    """..."""
    self.workers = 0
    self._employees = []
    self.market('labor_market').place_demand(
        self, min(self.workers_wanted, self.affordable_workers))
```

If a class defines `start_run`, it calls `super().start_run()` first.

## Rules

- **An agent decides when; an equation decides how much.** No formula of the model stands in an agent class. Sums and counts of the agent's own items are allowed.
- An agent changes only its own variables. It never writes to another agent.
- It never changes money, deposits, loans or bonds. It calls the ledger and uses the answer: the amount paid can be smaller than the amount asked.
- Trades of a market are paid by the market if the specification settles them there. Pay in a phase only what the docstring names.
- An agent uses only information that exists at that phase. If a value is determined later, the specification must give a lag.
- Set quantities that add up over trades to zero in the market phase, before the trades. Otherwise the last period's trades are counted again.
- `step()` stays empty, and is not written.

## Outputs

`agents/<type>.py`. Not the fixed parts.

## Checks

ST-05 to ST-10 have no finding, `run_tests` passes. The program then runs the model for some periods in the verify step.

## Stop and ask the user when

- a phase needs a value that no earlier phase determines;
- the specification does not say what happens when a payment is only partly made.
