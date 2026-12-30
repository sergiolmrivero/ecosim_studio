# Classes of ABMEcoSim 0.3.0

## Agents

- Base classes: `DiscreteEventAgent`, and `EventAgent`, which can also react to the start of a run (`on_start(now)`) and schedule events (`schedule_at`). Generated agents use `ModelAgent` (`agents/model_agent.py`), which is based on `EventAgent`.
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

`Space` with `update()`; `self.agents` holds the agents in the space by name.

## EventSchedule and phases

Order of events: time, then priority (low first), then order of scheduling. The framework calls agents' `step()` at priority 0 and spaces' `update()` at 100. It records an agent directly after its `step()`, and a space after its `update()`.

`PeriodSequencer` (from a template) schedules in `on_start`, for each period `t` and phase `i`, one event at time `t` with priority `−1000 + i`. In a phase of agents it calls the method named like the phase for all members, in an order shuffled with `simulation.random`. In a phase of a market it calls the space's method.

Consequences:

- `self.schedule_at(time, action, *args)` passes the agent as an additional first argument, unless `action` is a method of this agent. Use the sequencer's own methods as actions, not built-in or lambda functions.
- Behavior belongs in phase methods. `step()` stays empty.
- Agents are recorded after all phases, so observed values are those at the end of the period.
- Closing of the accounts is in `NationalAccounts.update()`.

## Start of a run

The framework draws all variables again, then calls `on_start`. In a generated model the sequencer uses it to call `start_run()` of every agent and space. Reset there everything that is not a scenario variable, and call `super().start_run()` first.

## Random numbers

| Generator | Use |
|---|---|
| `numpy.random` | Values for agents and equations; the framework seeds it for every run |
| `self.simulation.random` | Shuffling and choosing agents |
| A new generator or time | Never: results could not be repeated |

Do not iterate over a Python `set` of agents where the order matters.

## Start of a simulation

`Simulation(app_dir, clean_run=False, seed=...)` and `execute_simulation()`. In EcoSimStudio, use the tool `start_run`.
