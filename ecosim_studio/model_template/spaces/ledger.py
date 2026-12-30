"""The payment mechanism (template). No other code changes money, deposits or loans."""
from dataclasses import dataclass

from utils import model_data


@dataclass(frozen=True)
class Payment:
    """Answer of the ledger: what was paid, and 'paid', 'partly_paid' or 'unpaid'."""
    amount: float
    status: str


ROUNDING = 1e-9  # as in utils/rounding.py


class LedgerError(ValueError):
    """A payment that cannot be understood."""


class Ledger:
    """Makes every payment on all balance sheets at once, and records it."""

    def __init__(self, simulation=None):
        self.simulation = simulation
        self.start_period()

    def start_period(self):
        self.records = []   # (transaction, payer, receiver, amount)
        self.unpaid = {}    # transaction -> [number, first payer, amount missing]
        self.flows = {}     # (sector, account, flow row) -> amount
        self.changes = {}   # (agent name, instrument, side) -> change of the stock

    # stocks -------------------------------------------------------------

    @staticmethod
    def stock_name(agent, instrument, side):
        try:
            return model_data.STOCKS[agent.type][f'{instrument}.{side}']
        except KeyError:
            raise LedgerError(f'{agent.type} has no account for {instrument} ({side})') from None

    def funds(self, agent, transaction):
        """What the agent can spend with the means of payment of a transaction."""
        instrument = model_data.TRANSACTIONS[transaction]['instrument']
        return getattr(agent, self.stock_name(agent, instrument, 'asset'))

    # payments -----------------------------------------------------------

    def settle(self, transaction, payer, receiver, amount):
        """Pay ``amount``. All effects of the transaction are applied, or none."""
        rule = model_data.TRANSACTIONS.get(transaction)
        if rule is None:
            raise LedgerError(f'Unknown transaction: {transaction}')
        if amount is None or not amount >= 0 or amount == float('inf'):
            raise LedgerError(f'{rule["label"]}: the amount {amount} is not valid')
        asked = amount
        if rule['shortage'] != 'overdraft':
            funds = self.funds(payer, transaction)
            if funds < amount <= funds + ROUNDING * max(1, amount):
                asked = amount = funds  # only the last digits are missing: paid in full
            elif amount > funds:
                amount = 0 if rule['shortage'] == 'refuse' else max(funds, 0)
        if amount > 0:
            parties = {'payer': payer, 'receiver': receiver}
            effects = []
            for effect in rule['effects']:
                if not self._applies(effect, payer, receiver):
                    continue
                agent = parties.get(effect['party']) or self._bank(effect, payer, receiver)
                name = self.stock_name(agent, effect['instrument'], effect['side'])
                effects.append((agent, name, effect, effect['sign'] * amount))
            for agent, name, effect, change in effects:  # nothing can fail from here on
                setattr(agent, name, getattr(agent, name) + change)
                key = (agent.name, effect['instrument'], effect['side'])
                self.changes[key] = self.changes.get(key, 0) + change
            self._record(transaction, rule, payer, receiver, amount, effects)
        if amount < asked:
            entry = self.unpaid.setdefault(transaction, [0, payer.name, 0.0])
            entry[0] += 1
            entry[2] += asked - amount
        status = 'paid' if amount == asked else 'partly_paid' if amount > 0 else 'unpaid'
        return Payment(amount, status)

    def _record(self, transaction, rule, payer, receiver, amount, effects):
        self.records.append((transaction, payer.name, receiver.name, amount))
        for party, agent in (('payer', payer), ('receiver', receiver)):
            # the flow of a party is the change of its means of payment
            change = sum(c for a, _, e, c in effects if e['party'] == party
                         and e['instrument'] == rule['instrument'] and e['side'] == 'asset')
            key = (model_data.SECTORS[agent.type], rule[f'{party}_account'], rule['flow_row'])
            self.flows[key] = self.flows.get(key, 0) + change

    @staticmethod
    def _applies(effect, payer, receiver):
        condition = effect.get('only_if')
        if condition is None:
            return True
        same = getattr(payer, 'bank', None) is getattr(receiver, 'bank', None)
        return same == (condition == 'same_bank')

    def _bank(self, effect, payer, receiver):
        party = effect['party']
        if party == 'payer_bank':
            return payer.bank
        if party == 'receiver_bank':
            return receiver.bank
        issuer = model_data.INSTRUMENTS[effect['instrument']]['issuers'][0]  # central bank
        return next(iter(self.simulation.agents_of_type(model_data.CLASSES[issuer]).values()))
