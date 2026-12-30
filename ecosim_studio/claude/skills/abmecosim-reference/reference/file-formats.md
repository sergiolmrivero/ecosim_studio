# File formats of ABMEcoSim 0.3.0

Generated files always use the format with names as keys ("new format"), never lists.

## config.json

Paths are absolute, and directories end with the path separator, because the framework joins texts. The application writes this file; do not write paths by hand.

`paths`: `app`, `runs`, `results`, `analisys`, `models`, `scenarios`.

## model.json

| Key | Value |
|---|---|
| `simulation_name` | Used in names of output files |
| `model_name` | Text |
| `simulation_parameters` | `parallel_runs` if wanted; no `seed` |
| `schedule` | `{"Period": {"schedule_type": "EventSchedule", "ticks": true, "sampling": true, "tie_break": "fifo", "execution": "serial"}}` |
| `spaces.<name>` | `space_type` (class in `spaces`), `has_observer` |
| `agents.<PREFIX>` | `agent_type` (class in `agents`), `agent_role`, `agent_spaces` (`{"Market": true}`), `no_of_agents`, `has_observer` |

Agents are named `<PREFIX>_<n>`, from 0.

The technical agent is always present: `"SEQ": {"agent_type": "PeriodSequencer", "agent_spaces": {}, "no_of_agents": 1, "has_observer": false}`.

## scenarios.json

`scenarios.<name>` has:

| Key | Value |
|---|---|
| `scenario_type` | `"Scenario"` |
| `scenario_parameters` | `no_of_runs`, `no_of_steps`, `step_unit: "step"`, `step_interval: 1`, `reset_each_run: true`, `reset_spaces_each_run: true` |
| `scenario_variables.Scenario.<var>` | Values common to the economy |
| `spaces_init.<space name>.<var>` | Variables of a space |
| `agents_init.<agent type>.<var>` | Variables of an agent type; key is the class, not the prefix |

A variable:

```json
{"var_type": "deterministic", "var_value": 0.05, "observed": true, "description": "Wage"}
{"var_type": "stochastic", "var_dist": {"distribution": "lognormal", "parameters": {"mean": 1.608, "sigma": 0.05}}, "observed": true}
```

**Never write `var_dist` as text**: the framework would run it with `eval`.

## Distributions

| Name | Parameters |
|---|---|
| `normal` | `loc`, `scale` (standard deviation) |
| `lognormal` | `mean`, `sigma` **of the logarithm** |
| `uniform` | `low`, `high` |
| `bernoulli` | `p` |
| `exponential` | `scale` (mean) |
| `gamma` | `shape`, `scale` |
| `beta` | `a`, `b` |
| `triangular` | `left`, `mode`, `right` |
| `binomial` | `n`, `p` |
| `poisson` | `lam` |
| `randint` | `low`, `high` (not included) |
| `choice` | `a` (list), `p` |
| `multinomial` | `n`, `pvals` |

Lognormal with mean *m* and coefficient of variation *c*: `sigma = sqrt(ln(1 + c²))`, `mean = ln(m) − sigma²/2`. For *m* = 5 and *c* = 0.05: `sigma` = 0.049969, `mean` = 1.608189.

## Output

`runs/<simulation_name>_<observer>_<date>.parquet`; observer is `<agent type>_obs1` or `<space name>_obs1`. Columns: `simulation`, `observer`, `scenario`, `run`, `step`, `sim_time`, `time`, `agent_name` or `space_name`, `agent_role`, and one per observed variable. Runs and steps count from 0.
