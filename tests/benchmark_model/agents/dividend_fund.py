"""DividendFund: Collects all dividends and divides them among the households in proportion to their wealth"""
from agents.model_agent import ModelAgent


class DividendFund(ModelAgent):
    """Collects all dividends and divides them among the households in proportion to their wealth"""

    def start_run(self):
        super().start_run()
        self.bank = self.members('bank')[0]

    def dividends_received(self):
        """Event 25. The last household gets what is left, so that nothing stays in the fund."""
        households, received = self.members('household'), self.deposits
        wealth = [max(h.deposits, 0) for h in households]
        whole = sum(wealth)
        for household, own in zip(households, wealth):
            amount = min(received * own / whole, self.deposits) if whole else 0.0
            if household is households[-1]:
                amount = self.deposits
            household.receive_dividends(self.ledger.settle('dividend_share', self, household, amount).amount)
