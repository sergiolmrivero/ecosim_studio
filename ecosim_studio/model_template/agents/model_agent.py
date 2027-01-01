"""Base class of the economic agents of this model (template)."""
from ABMEcoSim import PhasedAgent

from utils.model_object import ModelObject


class ModelAgent(ModelObject, PhasedAgent):
    """An economic agent. It acts in the phases of a period (``schedule`` in model.json).

    The framework calls the method named like the phase. ``start_run``, ``past``,
    ``past_values`` and ``remember`` come from the framework too.
    """

    def open_balances(self):
        """Own stocks of money, deposits or loans at the start, if they differ between agents.

        Called before ``start_run``, in the order of the types in the specification.
        Use ``self.ledger.open_balance``.
        """

    def traded(self, market, quantity, price, partner, bought):
        """A market tells the agent about one trade. ``bought`` is False for the seller."""
