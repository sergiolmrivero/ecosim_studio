---
name: run-and-analyse
description: Runs scenarios of a verified ABMEcoSim model, compares them, computes stylized facts and stock-flow tables, and interprets the results for an economist. Use when the user asks for a simulation, a policy experiment, a sensitivity result, a plot or a comparison with data.
---

# Run and analyse scenarios

## Inputs

- Verified model; scenarios of the specification
- In the step "Run and analyse": an execution that the program has finished and whose accounts it has checked. The job names it
- The user's question
- Data for comparison, if supplied

## Procedure

If the job names an execution, begin with step 6 and use only this execution.

1. Check that the last verification is up to date. If not, say so before showing results.
2. Turn the question into scenarios: which parameter changes, from when, against which baseline. A new scenario belongs in the specification; propose it to the user.
3. Choose runs and periods. Random models need several runs: use the same seeds in all scenarios, and at least 20 runs for a statement about differences.
4. `start_run`, then `get_run_status`. Tell the user the expected time first.
5. `check_accounting`. Do not interpret results with an accounting gap.
6. Remove the first periods if the model moves away from its initial values. State how many.
7. `query_results`: mean over runs, with the range from the 10th to the 90th percentile. Compare scenarios run by run: runs with the same number use the same random numbers. The user sees the same comparison on the Dashboard under "Compare all scenarios".
8. For stylized facts call `stylized_facts`. It needs at least 100 periods after the burn-in, and `indicators` in the specification that say which variables are output, consumption, investment and so on. If they are missing, propose them to the user.
9. Write the report.

## Interpreting

- Follow the mechanism through the model: which agent reacts first, through which equation, and which payment carries the effect to others. Check each step in the results.
- Separate three statements: what the simulation shows, why the model produces it, what it could mean for an economy.
- A difference smaller than the range between runs is "no clear difference".
- Name the parameters on which the result may depend, and suggest a sweep. The user can start one on the tab Execution. If the job names a finished sweep, `sweep_results` gives its table.
- Do not claim that agreement with stylized facts proves the model right.

## Outputs

`results/reports/<name>.md` with tables, and plots made with the model's functions in `analisys/`. Each figure states scenario, runs, periods and seeds.

## Checks

- Every number in the text comes from a query in this job.
- Balance sheet and flow matrix exist for the initial and final situation of each scenario.

## Stop and ask the user when

- the runs need more than 10 minutes or more than 100 runs;
- the question needs a mechanism that the model does not contain;
- a run ends with an insolvent agent and no rule for it.
