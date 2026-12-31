"""CentralBank: Issues reserves, buys bonds, lends to banks"""
from agents.equations.central_bank import CentralBankEquations as equations
from agents.model_agent import ModelAgent


class CentralBank(ModelAgent):
    """Issues reserves, buys bonds, lends to banks"""

    def start_run(self):
        super().start_run()
        self.ledger.open_loans('bonds', self, self.members('government')[0], self.bonds, self.economy.bond_rate)

    def central_bank_pays(self):
        """Event 16."""
        economy = self.economy
        self.profit = equations.profit(
            economy.bond_rate, self.past('bonds'), economy.advance_rate, self.past('advances'))
        self.ledger.settle('central_bank_transfer', self, self.members('government')[0], self.profit)
