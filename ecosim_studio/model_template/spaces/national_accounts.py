"""Balance sheet and transaction flow matrix of the economy (template).

At the end of every period the accounts are closed and five sums are checked.
A gap is written to gaps.csv with the period, the row or column and the
payments that could explain it; the model continues, so that all gaps are seen.
"""
import csv
from pathlib import Path

from ABMEcoSim import PhasedSpace

from spaces.bankruptcy import Bankruptcies
from spaces.ledger import Ledger
from utils import model_data
from utils.model_object import ModelObject

TOLERANCE = 1e-9  # share of the sum of all entries of the balance sheet


class NationalAccounts(ModelObject, PhasedSpace):

    def prepare_run(self):
        """A new ledger, and the opening balances of the agents that have their own.

        The framework calls this before any ``start_run``.
        """
        agents = list(self.simulation.agents.values())
        self.ledger_book = self._new_book = Ledger(self.simulation)
        self.ledger_book.start_opening()
        for agent in agents:
            agent.open_balances()
        self.ledger_book.end_opening(agents)

    def start_run(self):
        super().start_run()
        self.ledger_book = getattr(self, '_new_book', None) or Ledger(self.simulation)
        self._new_book = None  # the next run needs another one
        self.bankruptcies = Bankruptcies(self)
        self._stocks = self._read_stocks()
        self._folder = None
        self._gaps = []
        self._trouble = []
        self._in_debt = {n for n, worth in self._net_worth().items() if worth < 0}
        self._write('balance_sheet_initial.csv', self.balance_sheet())

    @property
    def ledger(self):
        return self.ledger_book

    def run_phase(self, phase):
        """An event of the kind 'accounting': bankruptcies of its actors."""
        self.bankruptcies.run(model_data.ACCOUNTING_PHASES[phase])

    # present values of one agent -------------------------------------------

    def value_of(self, variable):
        """Value of a variable of the economy, by its id."""
        return getattr(self.economy, variable.split('.')[1])

    def value(self, agent, instrument, side):
        """Value of one account of an agent, now."""
        name = model_data.STOCKS.get(agent.type, {}).get(f'{instrument}.{side}')
        return 0.0 if name is None else self._valued(agent, instrument, getattr(agent, name))

    def net_worth(self, agent):
        """Assets minus liabilities of an agent, now."""
        total = 0.0
        for account in model_data.STOCKS.get(agent.type, {}):
            instrument, side = account.split('.')
            value = self.value(agent, instrument, side)
            total += value if side == 'asset' else -value
        return total

    def _valued(self, agent, instrument, amount):
        unit_value = model_data.INSTRUMENTS[instrument]['unit_value'].get(agent.type)
        return amount * self._price(agent, *unit_value) if unit_value else amount

    def _price(self, agent, owner, variable, statistic=None):
        """Value of one unit: of the economy, of the holder itself, or of other owners (a tuple)."""
        if owner == 'model':
            return getattr(self.economy, variable)
        if isinstance(owner, str):
            return getattr(agent, variable)
        sources = [self.simulation.spaces[model_data.MARKETS[o]['space']] for o in owner
                   if o in model_data.MARKETS]
        sources += [a for o in owner if o in model_data.CLASSES for a in self.members(o)]
        values = [getattr(source, variable) for source in sources]
        return sum(values) / len(values) if statistic == 'mean' else {'min': min, 'max': max}[statistic](values)

    # tables --------------------------------------------------------------

    def _read_stocks(self):
        """{(agent name, instrument, side): value} of all accounts."""
        stocks = {}
        for kind, accounts in model_data.STOCKS.items():
            for agent in self.simulation.agents_of_type(kind).values():
                for account, name in accounts.items():
                    instrument, side = account.split('.')
                    stocks[agent.name, instrument, side] = getattr(agent, name)
        return stocks

    def _sector_stocks(self, stocks):
        totals = {}
        for (name, instrument, side), value in stocks.items():
            agent = self.simulation.agents[name]
            value = self._valued(agent, instrument, value)
            key = (instrument, model_data.SECTORS[agent.type])
            totals[key] = totals.get(key, 0) + (value if side == 'asset' else -value)
        return totals

    def _net_worth(self):
        """{agent name: net worth} of all agents with an account."""
        worth = {}
        for (name, instrument, side), value in self._stocks.items():
            agent = self.simulation.agents[name]
            value = self._valued(agent, instrument, value)
            worth[name] = worth.get(name, 0) + (value if side == 'asset' else -value)
        return worth

    def _note_trouble(self, period, limit):
        """Payments not made, and agents whose net worth has turned negative since the start."""
        for transaction, (number, payer, amount) in self.ledger_book.unpaid.items():
            self._trouble.append([period, 'unpaid', transaction, number, payer, amount])
        found = {}
        for name, worth in self._net_worth().items():
            if worth < -limit and name not in self._in_debt:
                entry = found.setdefault(self.simulation.agents[name].type, [0, name, worth])
                entry[0] += 1
        self._trouble += [[period, 'net_worth', kind, *entry] for kind, entry in found.items()]

    def balance_sheet(self):
        """Rows: instruments and net worth. Columns: sectors and their sum."""
        totals = self._sector_stocks(self._stocks)
        sectors = model_data.SECTOR_ORDER
        table = [['', *sectors, 'Sum']]
        for instrument, data in model_data.INSTRUMENTS.items():
            row = [totals.get((instrument, sector), 0) for sector in sectors]
            table.append([data['label'], *row, sum(row)])
        worth = [sum(line[i + 1] for line in table[1:]) for i in range(len(sectors))]
        table.append(['Net worth', *worth, sum(worth)])
        return table

    def flow_matrix(self, before, after):
        """Rows: payments and changes of stocks, without losses. Receipts are positive.

        The changes come from the balance sheets and the payments from the
        ledger, so a payment that reaches only one side leaves a gap.
        """
        book = self.ledger_book
        capital = {s for s, account, _ in book.flows if account == 'capital'}
        columns = [(s, a) for s in model_data.SECTOR_ORDER
                   for a in (('current', 'capital') if s in capital else ('current',))]
        table = [['', *(f'{s} ({a})' if s in capital else s for s, a in columns), 'Sum']]
        for row_id, label in model_data.FLOW_ROWS.items():
            row = [book.flows.get((s, a, row_id), 0) for s, a in columns]
            table.append([label, *row, sum(row)])
        if capital:
            saving = {s: sum(line[i + 1] for line in table[1:])
                      for i, (s, a) in enumerate(columns) if a == 'current' and s in capital}
            row = [0 if s not in capital else -saving[s] if a == 'current' else saving[s]
                   for s, a in columns]
            table.append(['Carried to capital account', *row, sum(row)])
        old, new = self._sector_stocks(before), self._sector_stocks(after)
        for key, amount in self._sector_stocks(book.revalued).items():  # losses are no flows
            new[key] = new.get(key, 0) - amount
        for instrument, data in model_data.INSTRUMENTS.items():
            if data['kind'] != 'financial':
                continue
            row = [0 if a == 'current' and s in capital else
                   old.get((instrument, s), 0) - new.get((instrument, s), 0) for s, a in columns]
            table.append([f'Change in {data["label"].lower()}', *row, sum(row)])
        table.append(['Sum', *(sum(line[i + 1] for line in table[1:])
                               for i in range(len(columns) + 1))])
        return table

    # closing of a period --------------------------------------------------

    def update(self):
        period = self.my_step
        before, self._stocks = self._stocks, self._read_stocks()
        flows, balance = self.flow_matrix(before, self._stocks), self.balance_sheet()
        self.gross_assets = float(sum(abs(v) for row in balance[1:-1] for v in row[1:-1]))
        limit = TOLERANCE * self.gross_assets
        financial = {d['label'] for d in model_data.INSTRUMENTS.values() if d['kind'] == 'financial'}
        real = sum(row[-1] for row in balance[1:-1] if row[0] not in financial)
        checks = {
            'AC-01': [(row[0], row[-1]) for row in flows[1:-1]],
            'AC-02': list(zip(flows[0][1:-1], flows[-1][1:-1])),
            'AC-03': [(row[0], row[-1]) for row in balance[1:-1] if row[0] in financial],
            'AC-04': [('Net worth', balance[-1][-1] - real)],
            'AC-05': [(f'{name}, {instrument}', value - before[name, instrument, side]
                       - self.ledger_book.changes.get((name, instrument, side), 0))
                      for (name, instrument, side), value in self._stocks.items()
                      if model_data.INSTRUMENTS[instrument]['kind'] == 'financial']
            + self._contract_gaps(),
        }
        worst = 0.0
        for code, sums in checks.items():
            for place, gap in sums:
                worst = max(worst, abs(gap))
                if not abs(gap) <= limit:  # also true for "not a number"
                    self._gaps.append([period, code, place, gap, limit, self._explain(gap, limit)])
        self.accounting_gap = float(worst)
        self._note_trouble(period, limit)
        if period == 0:
            self._write('flow_matrix_initial.csv', flows)
        if period == int(self.economy.no_of_steps) - 1:
            self._write('flow_matrix_final.csv', flows)
            self._write('balance_sheet_final.csv', balance)
            self._write('gaps.csv', [['period', 'code', 'place', 'gap', 'tolerance', 'payments'],
                                     *self._gaps])
            self._write('solvency.csv', [['period', 'kind', 'item', 'number', 'example', 'amount'],
                                         *self._trouble])
            if model_data.BANKRUPTCY:
                self._write('bankruptcies.csv', [['period', 'type', 'agent', 'reason', 'debt',
                                                  'paid_by_owners', 'written_off'],
                                                 *self.bankruptcies.records])
        self.ledger_book.start_period()

    def _contract_gaps(self):
        """The loans of each agent must add up to the amount in the balance sheet."""
        sums = {}
        for instrument, data in model_data.INSTRUMENTS.items():
            if data['duration'] is None:
                continue
            for key in self._stocks:
                if key[1] == instrument:
                    sums[key] = 0.0
            for contract in self.ledger_book.contracts(instrument):
                for agent, side in ((contract.lender, 'asset'), (contract.borrower, 'liability')):
                    sums[agent.name, instrument, side] += contract.outstanding
        return [(f'{name}, {instrument}', self._stocks[name, instrument, side] - total)
                for (name, instrument, side), total in sums.items()]

    def _explain(self, gap, limit):
        """Payments of this period with the amount of the gap."""
        records = self.ledger_book.records
        found = [f'{label(t)} from {payer} to {receiver}' for t, payer, receiver, amount in records
                 if abs(amount - abs(gap)) <= limit]
        if found:
            more = f' and {len(found) - 1} others of this amount' if len(found) > 1 else ''
            return found[0] + more
        sums = {}
        for transaction, *_, amount in records:
            sums[transaction] = sums.get(transaction, 0) + amount
        return ', '.join(f'all payments "{label(t)}"' for t, s in sums.items()
                         if abs(s - abs(gap)) <= limit)

    def _write(self, name, table):
        if self._folder is None:
            schedule = self.simulation.schedule
            self._folder = (Path(self.simulation.simulation_config['paths']['results']) / 'sfc'
                            / str(schedule.scenario_name) / f'run_{schedule.run_nr}')
            self._folder.mkdir(parents=True, exist_ok=True)
        with open(self._folder / name, 'w', newline='', encoding='utf-8') as file:
            csv.writer(file).writerows(table)


def label(transaction):
    return model_data.TRANSACTIONS[transaction]['label']
