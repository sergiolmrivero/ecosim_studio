"""Deposit_Market: market for deposits."""
from spaces.market import Market


class DepositMarket(Market):
    """Rules are in utils/model_data.py; add only what this market does differently."""

    market_id = 'deposit_market'

    def first_bank(self, customer):
        """The bank of a customer when a run starts."""
        return self.simulation.agents[self.partners[customer.name]]
