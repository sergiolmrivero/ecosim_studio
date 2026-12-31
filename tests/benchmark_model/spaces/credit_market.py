"""Credit_Market: market for credit."""
from spaces.market import Market


class CreditMarket(Market):
    """Rules are in utils/model_data.py; add only what this market does differently."""

    market_id = 'credit_market'

    def first_bank(self, customer):
        """The bank of a customer when a run starts."""
        return self.simulation.agents[self.partners[customer.name]]
