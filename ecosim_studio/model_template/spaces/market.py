"""The general market (template). Specific markets are small subclasses."""
from dataclasses import dataclass

from ABMEcoSim import Space

from spaces.matching import RULES
from utils import model_data
from utils.model_object import ModelObject


@dataclass
class Order:
    """A demand or an offer; ``quantity`` is what is still open."""
    agent: object
    quantity: float
    price: float | None = None


class Market(ModelObject, Space):
    """Collects demands and offers, matches, settles, records and clears."""

    market_id = None  # set by the subclass

    @property
    def rules(self):
        return model_data.MARKETS[self.market_id]

    def start_run(self):
        super().start_run()
        self._clear()
        self.traded_quantity = 0.0
        self.unmet_demand = 0.0
        self.unsold_supply = 0.0

    def _clear(self):
        self.demands, self.offers = [], []

    # orders of the agents -------------------------------------------------

    def place_demand(self, agent, quantity, price=None):
        if quantity > 0:
            self.demands.append(Order(agent, quantity, price))

    def place_offer(self, agent, quantity, price=None):
        if quantity > 0:
            self.offers.append(Order(agent, quantity, price))

    # the phase ------------------------------------------------------------

    def run_phase(self, phase):
        self._clear()
        for side in ('demand', 'supply'):
            for agent_id in self.rules[side]:
                for agent in self.members(agent_id):
                    getattr(agent, phase)()
        observed = self.rules['partners_observed']
        if isinstance(observed, str):
            owner, name = observed.split('.')
            observed = int(getattr(self.economy if owner == 'model' else self, name))
        rule = RULES[self.rules['rule']](observed)
        traded = 0
        for demand, offer in rule.meetings(self.demands, self.offers, self.simulation.random):
            quantity = self.trade(demand, offer)
            demand.quantity -= quantity
            offer.quantity -= quantity
            traded += quantity
        self.traded_quantity = float(traded)
        self.unmet_demand = float(sum(d.quantity for d in self.demands))
        self.unsold_supply = float(sum(o.quantity for o in self.offers))
        self._clear()

    def price(self, demand, offer):
        rule = self.rules['price_rule']
        if rule == 'posted_by_supplier':
            return offer.price
        return demand.price if rule == 'posted_by_demander' else (demand.price + offer.price) / 2

    def trade(self, demand, offer):
        """One trade; returns the quantity that was paid for."""
        buyer, seller = demand.agent, offer.agent
        quantity, price = min(demand.quantity, offer.quantity), self.price(demand, offer)
        for transaction in self.rules['settled_at_once']:
            if self.rules['budget_limited']:
                funds = self.ledger.funds(buyer, transaction)
                if price * quantity > funds:
                    quantity = max(funds, 0) / price
            amount = price * quantity
            if self.rules['budget_limited']:
                amount = min(amount, max(funds, 0))  # last digit of the division
            paid = self.ledger.settle(transaction, buyer, seller, amount)
            if paid.status != 'paid':
                quantity = paid.amount / price
        if quantity > 0:
            buyer.traded(self.market_id, quantity, price, seller, True)
            seller.traded(self.market_id, quantity, price, buyer, False)
        return quantity
