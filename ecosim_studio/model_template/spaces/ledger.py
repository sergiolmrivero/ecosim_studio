"""The payment mechanism (template). No other code changes money, deposits or loans."""
from dataclasses import dataclass

from utils import model_data
from utils.vintages import vintages


@dataclass(frozen=True)
class Payment:
    """Answer of the ledger: what was paid, and 'paid', 'partly_paid' or 'unpaid'."""
    amount: float
    status: str


@dataclass(eq=False)
class Contract:
    """A loan. ``outstanding`` is what is still owed; ``instalment`` what is due in a period."""
    instrument: str
    lender: object
    borrower: object
    original: float
    outstanding: float
    rate: float
    duration: int
    age: int = 0

    @property
    def instalment(self):
        """Equal parts over the duration; after the last period, all that is left."""
        left = self.outstanding
        return left if self.age >= self.duration else min(self.original / self.duration, left)


ROUNDING = 1e-9  # as in utils/rounding.py
TOLERANCE = 1e-9  # as in spaces/national_accounts.py


class LedgerError(ValueError):
    """A payment that cannot be understood."""


class Ledger:
    """Makes every payment on all balance sheets at once, and records it."""

    def __init__(self, simulation=None):
        self.simulation = simulation
        self._contracts = []
        self._opening = None  # instruments with opening balances, while these can be set
        self.missed = set()  # names of agents with a missed payment that no rule has settled yet
        self.start_period()

    def start_period(self):
        self.records = []   # (transaction, payer, receiver, amount)
        self.unpaid = {}    # transaction -> [number, first payer, amount missing]
        self.flows = {}     # (sector, account, flow row) -> amount
        self.changes = {}   # (agent name, instrument, side) -> change of the stock
        self.revalued = {}  # (agent name, instrument, side) -> part of it without a payment
        for contract in self._contracts:
            contract.age += 1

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

    # opening balances ----------------------------------------------------

    def start_opening(self):
        self._opening = set()

    def open_balance(self, agent, instrument, side, amount):
        """A stock that an agent has when a run starts, instead of the value of its type.

        ``side`` is 'asset' or 'liability'. This is no payment. It changes one side only: the other
        side needs its own opening balance, and the sums of both must agree.
        """
        if self._opening is None:
            raise LedgerError('Opening balances can be set only before the first period, in open_balances')
        name = self.stock_name(agent, instrument, side)
        if model_data.INSTRUMENTS[instrument]['kind'] != 'financial':
            raise LedgerError(f'{instrument} is no financial stock; the agent sets it itself')
        if amount is None or not abs(amount) < float('inf'):
            raise LedgerError(f'The opening balance {amount} of {agent.name} is not valid')
        setattr(agent, name, amount)
        self._opening.add(instrument)

    def end_opening(self, agents):
        """Stops the run if what is owned and what is owed differ for an opened instrument."""
        opened, self._opening = self._opening, None
        for instrument in sorted(opened):
            sums = {'asset': 0.0, 'liability': 0.0}
            for agent in agents:
                for side in sums:
                    name = model_data.STOCKS.get(agent.type, {}).get(f'{instrument}.{side}')
                    sums[side] += getattr(agent, name) if name else 0
            gap = sums['asset'] - sums['liability']
            if abs(gap) > TOLERANCE * max(1.0, *map(abs, sums.values())):
                label = model_data.INSTRUMENTS[instrument]['label']
                raise LedgerError(f'{label} at the start: all agents together own {sums["asset"]:.10g}, but '
                                  f'{sums["liability"]:.10g} is owed')

    # payments -----------------------------------------------------------

    def settle(self, transaction, payer, receiver, amount):
        """Pay ``amount``. All effects of the transaction are applied, or none."""
        self._rule(transaction, 'payment')
        return self.apply(transaction, payer, receiver, amount)

    @staticmethod
    def _rule(transaction, kind=None):
        rule = model_data.TRANSACTIONS.get(transaction)
        if rule is None:
            raise LedgerError(f'Unknown transaction: {transaction}')
        if kind and rule['kind'] != kind:
            use = {'payment': 'settle', 'credit': 'lend or repay', 'write_off': 'write_off'}
            raise LedgerError(f'{rule["label"]}: use {use[rule["kind"]]}')
        return rule

    def apply(self, transaction, payer, receiver, amount):
        """Used by settle, lend, repay and write_off, which know the kind of transaction."""
        rule = self._rule(transaction)
        if amount is None or not amount >= 0 or amount == float('inf'):
            raise LedgerError(f'{rule["label"]}: the amount {amount} is not valid')
        asked = amount
        if rule['shortage'] != 'overdraft' and rule['kind'] != 'write_off':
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
                if rule['kind'] == 'write_off':
                    self.revalued[key] = self.revalued.get(key, 0) + change
            self._record(transaction, rule, payer, receiver, amount, effects)
        if amount < asked:
            entry = self.unpaid.setdefault(transaction, [0, payer.name, 0.0])
            entry[0] += 1
            entry[2] += asked - amount
            if rule['shortage'] == 'default':
                self.missed.add(payer.name)
        status = 'paid' if amount == asked else 'partly_paid' if amount > 0 else 'unpaid'
        return Payment(amount, status)

    # loans ----------------------------------------------------------------

    def contracts(self, instrument, borrower=None, lender=None):
        """Loans that are not repaid yet, the oldest first."""
        return [c for c in self._contracts if c.instrument == instrument
                and borrower in (None, c.borrower) and lender in (None, c.lender)]

    def lend(self, transaction, lender, borrower, amount, rate):
        """A new loan: the borrower receives the amount. Returns the contract, or None."""
        rule = self._rule(transaction, 'credit')
        paid = self.apply(transaction, lender, borrower, amount)
        if paid.amount <= 0:
            return None
        instrument = next(e['instrument'] for e in rule['effects']
                          if e['party'] == 'receiver' and e['side'] == 'liability')
        contract = Contract(instrument, lender, borrower, paid.amount, paid.amount, rate,
                            self._duration(instrument))
        self._contracts.append(contract)
        return contract

    def repay(self, transaction, contract, amount=None):
        """Repay a part of a loan; without ``amount``, what is due in this period."""
        self._rule(transaction, 'credit')
        amount = contract.instalment if amount is None else amount
        if amount > contract.outstanding * (1 + ROUNDING):
            raise LedgerError('More would be repaid than is owed')
        paid = self.apply(transaction, contract.borrower, contract.lender,
                          min(amount, contract.outstanding))
        self._reduce(contract, paid.amount)
        return paid

    def write_off(self, transaction, loser, debtor, amount):
        """Cancel a claim, such as a deposit, without a payment."""
        self._rule(transaction, 'write_off')
        return self.apply(transaction, loser, debtor, amount)

    def write_off_contract(self, transaction, contract):
        """Cancel all that is still owed; the lender bears the loss."""
        lost = self.write_off(transaction, contract.lender, contract.borrower, contract.outstanding)
        self._reduce(contract, lost.amount)
        return lost

    def _reduce(self, contract, amount):
        contract.outstanding -= amount
        if contract.outstanding <= 0:
            self._contracts.remove(contract)

    def open_loans(self, instrument, lender, borrower, total, rate, growth=0.0):
        """Loans of past periods, when a run starts. They must add up to the initial stock."""
        duration = self._duration(instrument)
        for age, original, left in reversed(vintages(total, duration, growth)):
            if left > 0:  # the next instalment is due in the first period
                self._contracts.append(Contract(instrument, lender, borrower, original, left, rate,
                                                duration, age + 1))

    def _duration(self, instrument):
        variable = model_data.INSTRUMENTS[instrument]['duration']
        if variable is None:
            raise LedgerError(f'{instrument} has no contracts')
        return int(getattr(self.simulation.active_scenario, variable.split('.')[1]))

    def _record(self, transaction, rule, payer, receiver, amount, effects):
        self.records.append((transaction, payer.name, receiver.name, amount))
        if rule['kind'] != 'payment':
            return  # a loan is no income, and a loss is no payment
        for party, agent in (('payer', payer), ('receiver', receiver)):
            # the flow of a party is the change of all it owns and owes. For a bank these are
            # its reserves and the deposits of its customers
            change = sum(c if e['side'] == 'asset' else -c for a, _, e, c in effects if a is agent
                         and model_data.INSTRUMENTS[e['instrument']]['kind'] == 'financial')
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
