---
name: abmecosim-reference
description: Reference for the ABMEcoSim framework 0.3.0 - file formats of config.json, model.json and scenarios.json, base classes, EventSchedule, random numbers, output files, and pitfalls that fail silently. Use before writing or debugging any file that the framework reads or any class that it creates.
---

# ABMEcoSim reference

Applies to ABMEcoSim 0.3.x. If another version is installed, stop and report it.

## Inputs

A question about the framework, or a file or class to be written.

## Procedure

1. For JSON files read [file-formats.md](reference/file-formats.md).
2. For classes, the schedule and random numbers read [classes.md](reference/classes.md).
3. Before finishing, go through the pitfalls below.

## Pitfalls that give no error

| Mistake | What happens | Prevention |
|---|---|---|
| Unknown variable, type or space name | A message is printed; the value is `None` or `{}` | `validate_config`, `validate_code` |
| Agent type without variables in `agents_init` of the **first** scenario | No agents of this type exist | At least one variable per type |
| Variable observed only in a later scenario | No column in the output | Same variables and `observed` in all scenarios |
| Wrong name or parameters of a distribution | Variable is `None` | Use the table in file-formats |
| `reset_each_run` missing | Run 2 continues from the end of run 1 | Always `true`, for spaces too |
| State outside scenario variables (lists, contracts, partners) | Passes to the next run even with reset | Reset it in `start_run` |
| Scenario variable changed during a run | The change stays in the next run: the framework resets agents and spaces, not scenario variables | The sequencer restores them |
| Several schedules | Only the last is used | Exactly one |
| `seed` in `simulation_parameters` | Used if the caller gives no seed | Leave it out; pass the seed when starting |
| `Simulation(...)` with default `clean_run` | Deletes earlier results in `runs/` | `clean_run=False` |
| `analysis` as key or folder | Path not found | The framework spells it `analisys` |
| No `if __name__ == "__main__":` | Parallel runs start themselves again | Always in the start file |

## Outputs

Answers with the relevant rule, or files that follow it.

## Checks

`validate_config` for JSON files, `validate_code` for classes.

## Stop and ask the user when

- a model needs a function that the framework does not have. Report it; do not change the framework.
