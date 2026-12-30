---
name: verify-model
description: Verifies a generated model against its specification with static, unit, accounting, reproducibility and economic checks, and reports failures in economic terms. Use at the verify stage, after generation or repair of code, after calibration, and after manual edits.
---

# Verify a model

You report. You do not change model code, equations, thresholds or calibrated values.

## Inputs

- `docs/model_spec.json`, code, configuration
- `results/verification/latest.json`: report of the automatic checks, which the program has already done

## Procedure

1. Read the report. The program has checked files and code, equations against their examples, payments, five short runs, the accounts in every period, and that the same seed gives the same result. Do not repeat this.
2. Read the function of each equation next to its LaTeX once. A test can miss an error that reading finds.
3. Read each phase of the agents next to the specification: right equation, right arguments in the right order, right lag, right payer and receiver.
4. Look at the tests: does each equation have an example for each case and boundary? Add missing tests in a new file in `tests/`, with values **calculated from the LaTeX of the specification**, not from the code. The first line of the docstring of each test names what it describes: `Equation: firm.price` or `Phase: firm_closing`; the program uses it to find the tests of a changed equation. Then `run_tests`.
5. Look at the warnings of the report. Say for each what it means in this model, with numbers from `query_results`.
6. For each failure search the first cause: go back from the wrong value, period by period and phase by phase, to the first value that differs from the expected one. State it with numbers.
7. Write the findings into the handover. A blocking finding goes to the code generator, and the program then checks everything again.

## Tests of changed equations

If the job lists tests, their equation or phase has changed since they were written, and the program has set them aside. For each: calculate the expected values again from the present LaTeX, by hand, and correct the inputs and the values. Leave a test as it is if it is still right. Remove it only if its equation no longer exists. Never copy a value from the code.

## Writing a finding

One sentence says what is wrong in the economy, with period and numbers. Then the equation or payment. Then who should act: code generator, calibrator or user. File and line belong in `technical`.

> Period 7: firms paid wages of 36,800.00, households received 36,795.00. One payment of 5.00 has no receiver. Payment: Private wages.

## Outputs

Findings in the handover, with `next.to`; additional tests; if useful, an explanation in `results/verification/`. The report itself is written by the program.

## Checks

- Every finding names an item of the specification.
- "Passed" is only written for checks that ran.

## Stop and ask the user when

- a check fails although code and specification agree: then the specification may be wrong;
- the same finding has failed three times;
- a threshold seems unsuitable for the model. Only the user changes thresholds.
