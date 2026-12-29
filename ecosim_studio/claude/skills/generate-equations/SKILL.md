---
name: generate-equations
description: Writes the bodies of the Python functions of approved equations of a model specification, grouped by economic agent type. Use at the generate-code stage before the agents, or when an equation or its inputs change.
---

# Write the equations

## Inputs

- `docs/model_spec.json`, approved: `equations`, `variables`
- The list of functions in the job
- `agents/equations/<type>.py`: the program has written each function with its arguments and docstring. If the user has edited a function, its new version belongs into `.ecosimstudio/proposals/agents/equations/<type>.py`; the job says so

Do not open the source document. If the specification is unclear, that is a finding, not a reason to look elsewhere.

## Procedure

For each function of the job, in the order given:

1. Read the equation in the specification: `latex`, `inputs`, `cases`, `examples`.
2. Replace `raise NotImplementedError(...)` by the calculation. Keep the name, the arguments, the docstring and its line `Equation: <id>`.
3. Write the cases in the given order with the conditions **exactly** as in the specification: `<=` is not `<`.
4. Return the result. Do not round, limit or correct values unless a case says so.
5. Compare with the LaTeX once more. If `expression` and LaTeX differ, stop and report.

After each file call `validate_code`; at the end `run_tests` with the names of the equations.

| Allowed | Not allowed |
|---|---|
| Arguments, local variables, `math`, `numpy` | `self`, other agents, scenario, files |
| `floor` and `ceil` of `utils.rounding`, already imported | `math.floor`, `math.ceil`: they turn 80.99999999999999 workers into 80 |
| A random number as an argument | Drawing a random number |
| `min`, `max`, conditions | Hidden protection such as `max(x, 1e-9)` |

Example:

```python
@staticmethod
def labor_demand(utilization, capital, capital_labor_ratio):
    r"""Workers needed for the planned output.

        N^D = u^D k / l_k

    utilization: Planned use of capacity [1]
    capital: Machines [machines]
    capital_labor_ratio: Machines per worker [machines/worker]

    Equation: cg_firm.labor_demand
    """
    return utilization * capital / capital_labor_ratio
```

## Outputs

`agents/equations/*.py`. The program writes `tests/test_equations.py` from the examples; own tests go into another file in `tests/`.

## Checks

UN-01, UN-03, UN-04 pass; ST-05 and ST-06 have no finding. If an example fails, calculate it again by hand from the LaTeX. If the example is wrong, report it.

## Stop and ask the user when

- expression, LaTeX and example disagree;
- a boundary case, such as division by zero, is not covered by the specification;
- the hook says that the user has changed a function that your job does not list as a proposal.
