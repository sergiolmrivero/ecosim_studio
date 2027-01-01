# Classes of ABMEcoSim

## Agents

- Base class: `PhasedAgent`, whose methods the phases of `PhaseSchedule` call. Generated agents use `ModelAgent` (`agents/model_agent.py`), which is based on it.
- If `__init__` is changed: signature `(simulation, scenario, agent_number, agent_def)`, and call the parent's first. Variables do not exist yet at this moment.

| Member | Meaning |
|---|---|
| `self.name`, `self.type`, `self.role` | `HH_12`, `Household`, `default` |
| `self.<variable>` | Variables of `agents_init` |
| `self.active_scenario.<variable>` | Scenario variables and parameters |
| `self.spaces`, `self.get_a_space(name)` | Spaces the agent is in |
| `self.simulation.agents_of_type(type)` | Dictionary of agents by name; `{}` if the type is unknown |
| `self.simulation.spaces` | All spaces by name |
| `self.my_step` | Current step |
| `self.set_dead()` | Leave the simulation |

## Spaces

`PhasedSpace` with `run_phase(phase)` and `update()`; `self.agents` holds the agents in the space by name.

## PhaseSchedule

`schedule` in model.json lists the phases. In every period the framework goes through them in this order:

- **Phase of agents:** it calls the method named like the phase for all members of the types, in an order shuffled with `simulation.random`.
- **Phase of a space:** it calls the space's `run_phase(phase)`. A `Market` lets both sides place their orders, then matches and settles.

After the last phase come `end_period()` of spaces and agents, the recording of the past values, the observation of the agents, and at last `update()` and the observation of the spaces.

Consequences:

- Behavior belongs in phase methods. `step()` stays empty.
- Agents are recorded after all phases, so observed values are those at the end of the period.
- Closing of the accounts is in `NationalAccounts.update()`.
- Changes of values (`changes` of the scenario) happen before the first phase of their period.

## Start of a run

The framework draws all variables again. Then it calls, for every space and agent:

1. `prepare_run()`: the national accounts open the books, and call `open_balances()` of the agents. Past values do not exist yet.
2. The past of every variable with `history` is filled with its starting value.
3. `start_run()`: reset there everything that is not a scenario variable, and call `super().start_run()` first. `self.remember('price', [1.0, 0.98])` gives a past that differs from the starting value, the latest first; it needs exactly as many values as the `history`.

## Past values

`self.past(name, lag)` and `self.past_values(name, window)` read variables with `history` in scenarios.json. A longer lag than the `history` is an error.

## Random numbers

| Generator | Use |
|---|---|
| `numpy.random` | Values for agents and equations; the framework seeds it for every run |
| `self.simulation.random` | Shuffling and choosing agents |
| A new generator or time | Never: results could not be repeated |

Do not iterate over a Python `set` of agents where the order matters.

## Start of a simulation

`Simulation(app_dir, clean_run=False, seed=...)` and `execute_simulation()`. In EcoSimStudio, use the tool `start_run`.
