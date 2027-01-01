"""Base class of the economic agents of this model (template)."""
from ABMEcoSim import EventAgent

from utils.model_object import ModelObject


class ModelAgent(ModelObject, EventAgent):
    """An economic agent. It acts in the phases of a period (agents/sequencer.py)."""

    def step(self):
        """Empty: the sequencer calls the phases."""

    def open_balances(self):
        """Own stocks of money, deposits or loans at the start, if they differ between agents.

        Called before ``start_run``, in the order of the types in the specification.
        Use ``self.ledger.open_balance``.
        """

    def traded(self, market, quantity, price, partner, bought):
        """A market tells the agent about one trade. ``bought`` is False for the seller."""
