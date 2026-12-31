"""Bankruptcies, as the specification describes them (template).

The number of agents stays constant: a bankrupt firm or bank loses its debts
and goes on. Owners and creditors, or depositors, bear the loss.
"""
from utils import model_data

REASONS = {'payment_missed': 'missed a payment', 'negative_net_worth': 'negative net worth'}


def in_proportion(total, weights, limits=None):
    """Divide an amount in proportion to the weights; nobody gets more than the limit.

    What one cannot take falls on the others. The sum is smaller than the
    amount if all limits are reached.
    """
    limits = [float('inf')] * len(weights) if limits is None else limits
    shares, left = [0.0] * len(weights), total
    active = [i for i, w in enumerate(weights) if w > 0 and limits[i] > 0]
    while left > 0 and active:
        whole = sum(weights[i] for i in active)
        full = [i for i in active if shares[i] + left * weights[i] / whole >= limits[i]]
        if not full:
            for i in active:
                shares[i] += left * weights[i] / whole
            break
        for i in full:
            left -= limits[i] - shares[i]
            shares[i] = limits[i]
        active = [i for i in active if i not in full]
    return shares


class Bankruptcies:
    """Carries out the rules of utils/model_data.py, and keeps a list."""

    def __init__(self, accounts):
        self.accounts = accounts
        self.records = []  # (period, type, agent, reason, debt, paid by owners, written off)

    def run(self, actors):
        """One phase: all bankrupt members of these types, in random order."""
        for actor in actors:
            kind = model_data.CLASSES[actor]
            rule = model_data.BANKRUPTCY.get(kind)
            if rule is None:
                continue
            agents = self.accounts.members(actor)
            self.accounts.simulation.random.shuffle(agents)
            for agent in agents:
                reason = self._reason(agent, rule)
                if reason:
                    settle = self._bank if rule['capital_ratio'] else self._firm
                    amounts = settle(agent, rule)
                    self.accounts.ledger.missed.discard(agent.name)
                    self.records.append((self.accounts.my_step, kind, agent.name,
                                         REASONS[reason], *amounts))

    def _reason(self, agent, rule):
        if 'payment_missed' in rule['when'] and agent.name in self.accounts.ledger.missed:
            return 'payment_missed'
        if 'negative_net_worth' in rule['when'] and self.accounts.net_worth(agent) < 0:
            return 'negative_net_worth'
        return None

    def _firm(self, firm, rule):
        """Owners buy the collateral at a discount; lenders share the revenue and the loss."""
        ledger = self.accounts.ledger
        loans = ledger.contracts(rule['claims'], borrower=firm)
        debt, paid = sum(loan.outstanding for loan in loans), 0.0
        if rule['collateral'] and debt > 0:
            instrument, recovery = rule['collateral']
            worth = self.accounts.value(firm, instrument, 'asset')
            owners = [a for owner in rule['owners'] for a in self.accounts.members(owner)]
            shares = in_proportion(min(worth * self.accounts.value_of(recovery), debt),
                                   [max(self.accounts.net_worth(a), 0) for a in owners],
                                   [max(ledger.funds(a, rule['rescue']), 0) for a in owners])
            for owner, share in zip(owners, shares):
                paid += ledger.settle(rule['rescue'], owner, firm, share).amount
            for loan, part in zip(loans, in_proportion(paid, [x.outstanding for x in loans])):
                ledger.repay(rule['repayment'], loan, min(part, loan.outstanding))
        lost = 0.0
        for loan in ledger.contracts(rule['claims'], borrower=firm):
            lost += ledger.write_off_contract(rule['write_off'], loan).amount
        return debt, paid, lost

    def _bank(self, bank, rule):
        """Deposits are cut in proportion, until the bank has the capital it needs."""
        accounts, claims = self.accounts, rule['claims']
        ratio, assets = rule['capital_ratio']
        owed = accounts.value(bank, claims, 'liability')
        missing = accounts.value_of(ratio) * accounts.value(bank, assets, 'asset') \
            - accounts.net_worth(bank)
        depositors = [a for kind, stocks in model_data.STOCKS.items() if f'{claims}.asset' in stocks
                      for a in accounts.simulation.agents_of_type(kind).values()
                      if getattr(a, 'bank', None) is bank]
        held = [max(accounts.value(a, claims, 'asset'), 0) for a in depositors]
        cuts, lost = in_proportion(max(missing, 0), held, held), 0.0
        for agent, cut in zip(depositors, cuts):
            lost += accounts.ledger.write_off(rule['write_off'], agent, bank, cut).amount
        return owed, 0.0, lost
