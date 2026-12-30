---
name: generate-markets
description: Explains the general market of a model - matching, prices, rationing, settlement - and adds what one market does differently. Use at the generate-code stage after the agents, or when a finding concerns a market, its matching rule or its rationing.
---

# Markets

## Inputs

- `docs/model_spec.json`, approved: `markets`, `transactions`
- `spaces/market.py` and `spaces/matching.py`, fixed parts written by the program

## What is already there

The program writes one small class for each market. Its rules stand in `utils/model_data.py`, taken from the specification. In a market phase the general market:

1. asks the agents of both sides for their demand or offer (their method with the name of the phase);
2. lets the matching rule propose pairs. 
   - `random`: buyers in random order meet sellers in random order until they have enough or have seen the number of partners given in the specification;
   - `best_price`: each buyer looks at this number of random sellers and takes the best offers first. With `observed_per: unit` the buyer looks at new sellers for each unit, for example for each vacant job;
   - `partner_switching`: each buyer stays with the last seller, or changes to the best of the observed ones with the probability of the switching equation. The market keeps the last sellers, and gives each buyer a random one when a run starts;

3. sets the price by the price rule;
4. trades the smaller of demand and offer, limited by the money of the buyer if `budget_limited`, and settles it through the ledger. Only what was **paid** reduces demand and offer;
   A payment that a later event of the agents names, such as wages after production, is **not** made by the market. The explanation of the class says which payments are made where;
5. tells both agents about the trade (`traded`), and records traded quantity, unmet demand and unsold supply.

So most markets need no code. Do not repeat any of this in a market class.

## Procedure

1. Compare the market in the specification with the list above. Is there anything that the general market does not do, for example a condition for a contract?
2. If so, override the smallest method in `spaces/<market>.py`, usually `price` or `trade`, and call the general one where possible.
3. Write a test with a few invented buyers and sellers in `tests/test_<market>.py`.
4. Call `validate_code` and `run_tests`.

For `partner_switching` the switching equation belongs to the market and is written with the other equations, in `agents/equations/<market>.py`. The market calls it; no agent does. If the specification needs another rule, report a finding that names the market and the rule. Do not imitate it in an agent.

## Rules

- Order of buyers and equal offers: decided by `simulation.random`.
- Quantity sold ≤ supply; bought ≤ demand; payment ≤ funds if `budget_limited`.
- Whole units (workers, machines) are not divided, if the unit of the variable is a count.

## Outputs

`spaces/<market>.py` and a test, only if the market differs.

## Checks

UN-05 passes; ST-04 and ST-09 have no finding.

## Stop and ask the user when

- the rule in the specification is named but not defined, for example "hop";
- rationing is not specified and supply can be smaller than demand.
