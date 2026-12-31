"""What agents and spaces of this model have in common.

Written by EcoSimStudio from a template; the same in every model.
"""
from collections import deque

from utils import model_data


class ModelObject:
    """Access to values of the economy, to past values and to other parts."""

    def start_run(self):
        """Forget the last run. Subclasses reset their own working values here."""
        self._past = {name: deque([getattr(self, name)] * length, maxlen=length)
                      for name, length in model_data.HISTORY.get(self.type, {}).items()}

    def end_period(self):
        """Remember the values of this period (called by the sequencer)."""
        for name, values in self._past.items():
            values.appendleft(getattr(self, name))

    def remember(self, name, values):
        """Past values of an own variable when a run starts, the latest first.

        For a start in which prices have been growing; without it, the past is
        as the first value.
        """
        self._past[name] = deque(values, maxlen=self._past[name].maxlen)

    @property
    def economy(self):
        """Values common to the economy, e.g. ``self.economy.wage``."""
        return self.simulation.active_scenario

    @property
    def ledger(self):
        """The only way to pay (spaces/ledger.py)."""
        return self.simulation.spaces['National_Accounts'].ledger

    def past(self, name, lag=1):
        """Value of an own variable ``lag`` periods ago."""
        return self._past[name][lag - 1]

    def past_values(self, name, window, lag=1):
        """The values of ``window`` periods, the latest first."""
        return [self._past[name][lag - 1 + i] for i in range(window)]

    def members(self, agent_id):
        """All agents of a type, by the identifier in the specification."""
        return list(self.simulation.agents_of_type(model_data.CLASSES[agent_id]).values())

    def total(self, agent_id, name, lag=0):
        """Sum of a variable over all agents of a type."""
        if lag:
            return sum(agent.past(name, lag) for agent in self.members(agent_id))
        return sum(getattr(agent, name) for agent in self.members(agent_id))

    def market(self, market_id):
        return self.simulation.spaces[model_data.MARKETS[market_id]['space']]
