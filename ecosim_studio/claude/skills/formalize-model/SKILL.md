---
name: formalize-model
description: Turns the document inventory of any format into the structured model specification docs/model_spec.json with agents, variables, equations, markets, transactions, event order and scenarios. Use at the formalize stage, after intake, or when the user adds a part to a specification.
---

# Formalize a model

## Inputs

- `docs/extraction/inventory.json`, with the user's corrections if there are any
- The format of the specification; the job names the file. Its descriptions explain each field
- An existing draft `docs/model_spec.json`, if the job is resumed

## Procedure

Work in this order. Save and call `validate_spec` after each step.

1. **Metadata:** name, references, period, documents with the hashes given in the job, explicit assumptions.
2. **Economic agents:** one entry per type. Types with common equations get a `base`.
3. **Symbols:** a stock that belongs to the balance sheet names its place in `balance_sheet`. List all symbols of the inventory. For each, find its definition. Create variables and parameters with owner, unit, stock or flow, timing. Write the author's symbol in `symbol`, other spellings in `aliases`.
4. **Equations:** for each, write `latex` as printed, inputs with time index, output, cases and `expression`. Add at least one example with simple numbers, **calculated by hand from the LaTeX**, and one for each case.
5. **Markets:** sides, matching rule, partners observed, price rule, rationing, settlement. If trades are paid in a later event, name the payment in the market and in that event; only the event pays it. For `partner_switching`, the switching equation belongs to the market, and its inputs `new_price` and `old_price` are the offers of the two sellers; divide by the price that the document says, usually the old one. If a firm looks at a number of workers for each vacant job, use `best_price` with `observed_per: unit`.
6. **Instruments and transactions:** for each payment write all effects on all balance sheets, including banks and reserves. Use the patterns of the `sfc-accounting` skill if it is available.
7. **Order of events:** one phase per event, with actors and actions. A phase must not have the name of a variable or an equation: `hiring_plans`, not `labor_demand`. Every variable is calculated before it is used, or used with a lag.
8. **Initial values and scenarios:** constants and distributions from the document; `calibrated` where a value must come from calibration; `computed` for variables that the model calculates. Write the steady-state equations of the document with the kind `steady_state`, for one economic agent and with lags instead of growth factors; they need no example and no place in the order of events. For a type whose net worth can turn negative, write the document's rule in `if_net_worth_negative`, or ask. If firms or banks are rescued and their creditors, owners or depositors bear the loss, describe the rule in `bankruptcy`, with a transaction of the kind `write_off` and an event of the kind `accounting`; the program then carries it out.
   Loans: give the instrument a `contract` with its duration, and the new loan and its repayment the kind `credit`. In a credit market the amount of the new loan is `quantity`.
   If the model is to be compared with business-cycle facts, name its output, consumption, investment and so on in `indicators`.
9. **Differences between LaTeX and PDF:** write what the LaTeX file says. For each entry of `differences` in the inventory create exactly one issue of the category `source_difference`, blocking, with both versions as options, and write its name into `issue` of that entry (IN-05). Say in the question what changes in the economy.
10. Fill `used_in` in the inventory. An item without use needs a reason in the handover.

## Read or inferred

| Situation | `status` |
|---|---|
| Stated in the document | `read`, with location |
| Stated, but a symbol or index needed interpretation | `read`, confidence `medium`, with a note |
| Not stated, but needed to run the model | `inferred`, with a note that explains why, **and** an issue |
| Known from the literature, but not in the document | `inferred`; never write it as read |

**Do not correct errors of the document.** Write what is printed. If you notice an error, create an issue; the model reviewer examines it. If a printed equation cannot be written as an `expression`, for example because a symbol is defined by itself, propose a form, mark it `inferred`, and create a blocking issue.

## Outputs

`docs/model_spec.json` with approval state `draft`.

## Checks

- `validate_spec` reports no schema or reference error.
- Every equation of the inventory is used or explained.
- Every endogenous variable is the output of exactly one equation, market or ledger operation, or has an issue.
- Every example was calculated from the equation, not from the expression, with at least six significant digits.
- Every item with the status `inferred` is named in an issue (CS-21).
- Every location names a document of this project and a page or line that exists (IN-07).

## Stop and ask the user when

- the document describes more than one version of the model;
- it is not clear which agents belong to the model;
- more than about a third of the equations would have to be inferred: the document may be incomplete.
