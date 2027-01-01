"""What agents and spaces of this model have in common.

Written by EcoSimStudio from a template; the same in every model.
"""
from utils import model_data


class ModelObject:
    """Access to values of the economy and to other parts."""

    @property
    def economy(self):
        """Values common to the economy, e.g. ``self.economy.wage``."""
        return self.simulation.active_scenario

    @property
    def ledger(self):
        """The only way to pay (spaces/ledger.py)."""
        return self.simulation.spaces['National_Accounts'].ledger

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
