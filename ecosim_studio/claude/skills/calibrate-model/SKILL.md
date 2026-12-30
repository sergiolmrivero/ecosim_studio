---
name: calibrate-model
description: Chooses and applies calibration routines - steady state, direct assignment from literature or data, parameter sweeps - prepares the calibration request and explains the report. Use at the calibrate stage, when initial stocks or parameters are missing, or when a calibrated model starts far from its steady state.
---

# Calibrate a model

Numbers come from the calibration program, never from you. You prepare the request, start the program and explain the result.

## Inputs

- `docs/model_spec.json`, approved
- Existing requests and reports in `calibration/`
- Literature in `papers/` and data supplied by the user

## Procedure

1. Take the variables of the job: those with initial value `calibrated`. Do not assign a value that the specification already gives (CA-08).
   If the user has set such a value in the forms, the specification contains it as `initial.override`. Propose this value again, with the user as source, unless there is a reason against it. If your request differs, the program shows both values to the user (CA-10).
2. Choose routines:

   | Situation | Routine |
   |---|---|
   | Closed model with accounts, growth rate known | `steady_state`, after `direct_assignment` of the given parameters |
   | All values known from an article or data | `direct_assignment` |
   | Effect of a parameter is of interest | `parameter_sweep` |
   | Targets are moments of data | `simulation_estimation`, if a routine is installed |

   This version offers `direct_assignment` and `steady_state`. If another routine is needed, say so in a finding.

   For `steady_state` the request contains `growth_rate`, the growth of prices per period; `targets`, values that the steady state must have, such as `{"labor_market.unemployment_rate": 0.08}`; and `unknowns`, only for values that the specification gives but that you want to compare. All variables marked `calibrated` that have no value or target are solved. Do not write a program or calculate a value: the program solves the equations of the specification.

3. Give each assigned value its source: article and table, data series and period, or "assumption of the user". Check in the source whether a number is a rate per year or per period, and a variance or a standard deviation.
4. Propose distributions where agents should differ. Use lognormal for positive quantities. For financial stocks draw one side only.
5. Write `calibration/requests/<name>.json`, with the `spec_hash` of the job. The user approves it, and the program then runs it.
6. If the job gives you findings of the program, correct the request.
7. If you are asked to explain a report: for each finding say what it means for the economy.
8. Explain a steady state in a short table: employment, wage, prices, interest rates, main stocks relative to income, and differences from values in the document.

The steady-state method is explained in [steady-state.md](reference/steady-state.md).

## Outputs

Request, report, and through the program `scenarios/scenarios.json`.

## Checks

CA-01 to CA-10; the user accepts a calculated steady state before the next stage; `validate_config`; initial balance sheet within the tolerance.

## Stop and ask the user when

- a value has no source;
- there are more unknowns than equations: propose which parameter to fix;
- the solution is impossible or implausible, for example a negative risk aversion or a propensity to consume above one: show which given values cause it;
- the result can only be reached by changing an equation. That is not your task.
