---
name: generate-config
description: Explains how the program writes model.json, scenarios.json and config.json for ABMEcoSim from an approved model specification, and how to read its findings. Use when a finding concerns these files, or when the user asks where a population, value or scenario comes from.
---

# Configuration files

The **program** writes these files in the step "Generate the configuration". No Claude agent writes them, so a value cannot be copied wrongly. If a value is wrong, correct the specification, not the file.

## Inputs

- `docs/model_spec.json`, approved
- Existing `models/model.json`, `scenarios/scenarios.json`, if any
- Framework rules: skill `abmecosim-reference`

## What the program does

1. **model.json:** one entry per agent type and market, with the population. An agent is in the spaces of its markets and in `National_Accounts`. `schedule` lists the phases of a period in their order (`PhaseSchedule`): the agent types that act, or the market.
2. **scenarios.json:** each scenario holds *all* variables:

   | Owner in the specification | Place |
   |---|---|
   | Agent type | `agents_init.<class>` |
   | Group (`base`) | `agents_init` of every member type |
   | Market | `spaces_init.<space name>` |
   | `model` | `scenario_variables.Scenario` |

   Observed variables of `model` also appear, with the value 0, in the space `Whole_Economy`. It only copies their values to the results at the end of each period; the initial values are those in `scenario_variables`.

3. Initial values: `constant` and `computed` become `deterministic`; `distribution` becomes `stochastic`.
4. `calibrated`: the value in an existing file is kept. Without one, the variable is listed as missing and the calibrate step asks for it. **Never invent a number.**
5. `changes` of a scenario are applied to its full set of values. A change with `from_period` becomes an entry of `changes` in the scenario, `{"step": 20, "variable": "markup", "value": 0.3}`, with `agents` or `space` if it does not belong to the economy. The framework applies it before the first event of that period.
6. A variable of an agent type or market that is needed with a lag gets `history`, the number of past values the framework keeps.
7. Entries that a user added are kept if they do not contradict the specification.

## Procedure for a finding

1. Call `validate_config` and read its findings.
2. Find the item in the specification. Compare it with the file.
3. If the specification is wrong, describe the change as a finding for the user. If the file was edited by hand, name the value and both versions.

## Outputs

A finding or an explanation. The files are written again by the program.

## Checks

`validate_config` has no finding, except missing calibrated values before calibration.

## Stop and ask the user when

- a value in an existing file differs from the specification and neither the decisions nor the calibration report explains it.
