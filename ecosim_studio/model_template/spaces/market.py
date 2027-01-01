"""The general market (template). Specific markets are small subclasses."""
from dataclasses import dataclass

from ABMEcoSim import PhasedSpace

from spaces.matching import RULES
from utils import model_data
from utils.model_object import ModelObject


@dataclass
class Order:
    """A demand or an offer; ``quantity`` is what is still open."""
    agent: object
    quantity: float
    price: float | None = None


class Market(ModelObject, PhasedSpace):
    """Collects demands and offers, matches, settles, records and clears."""

    market_id = None  # set by the subclass

    @property
    def rules(self):
        return model_data.MARKETS[self.market_id]

    def start_run(self):
        super().start_run()
        self._clear()
        self.partners = self._first_partners() if self.rules['keeps_partner'] else {}
        self.traded_quantity = 0.0
        self.unmet_demand = 0.0
        self.unsold_supply = 0.0

    def _first_partners(self):
        """A random last seller for each buyer; each seller gets equal numbers of each type."""
        groups = [[a.name for a in self.members(side)] for side in self.rules['demand']]
        sellers = [a.name for side in self.rules['supply'] for a in self.members(side)]
        for buyers in groups:
            self.simulation.random.shuffle(buyers)
        self.simulation.random.shuffle(sellers)
        return {buyer: sellers[i % len(sellers)] for buyers in groups
                for i, buyer in enumerate(buyers)} if sellers else {}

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
        self._probabilities = []
        for side in ('demand', 'supply'):
            for agent_id in self.rules[side]:
                for agent in self.members(agent_id):
                    getattr(agent, phase)()
        rules, observed = self.rules, self.rules['partners_observed']
        rule = RULES[rules['rule']](
            int(self.value_of(observed)) if isinstance(observed, str) else observed,
            price=self.price, lower=rules['better_offer'] == 'lower',
            probability=self.switching_probability,
            partners=self.partners if rules['keeps_partner'] else None,
            try_others=rules['residual_demand'] != 'unsatisfied',
            per_unit=rules['observed_per'] == 'unit', listed=rules['demand_order'] == 'listed')
        traded = 0
        for demand, offer in rule.meetings(self.demands, self.offers, self.simulation.random):
            quantity = self.trade(demand, offer)
            demand.quantity -= quantity
            offer.quantity -= quantity
            traded += quantity
        self.traded_quantity = float(traded)
        self.unmet_demand = float(sum(d.quantity for d in self.demands))
        self.unsold_supply = float(sum(o.quantity for o in self.offers))
        if rules['switching'] and rules['switching']['result']:  # average of the buyers who could change
            tried = self._probabilities
            setattr(self, rules['switching']['result'], sum(tried) / len(tried) if tried else 0.0)
        self._clear()

    def value_of(self, variable):
        """Value of a variable of the model or of this market, by its id."""
        owner, name = variable.split('.')
        return getattr(self.economy if owner == 'model' else self, name)

    def switching_probability(self, new_price, old_price):
        """The switching equation of the specification, for the offers of two sellers."""
        from agents import equations  # here, because the agents may still be unfinished in tests
        rule = self.rules['switching']
        prices = {'new_price': new_price, 'old_price': old_price}
        values = {name: prices[name] if variable is None else self.value_of(variable)
                  for name, variable in rule['inputs'].items()}
        probability = getattr(getattr(equations, rule['class']), rule['function'])(**values)
        self._probabilities.append(probability)
        return probability

    def price(self, demand, offer):
        rule = self.rules['price_rule']
        if rule == 'posted_by_supplier':
            return offer.price
        return demand.price if rule == 'posted_by_demander' else (demand.price + offer.price) / 2

    def trade(self, demand, offer):
        """One trade; returns the quantity that was paid for."""
        buyer, seller = demand.agent, offer.agent
        quantity, price = min(demand.quantity, offer.quantity), self.price(demand, offer)
        if self.rules['loan']:  # the quantity is an amount of money, the price its rate
            quantity = min(seller.grants(self.market_id, buyer, quantity, price), quantity)
            loan = self.ledger.lend(self.rules['loan'], seller, buyer, quantity, price) \
                if quantity > 0 else None
            quantity = loan.original if loan else 0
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
