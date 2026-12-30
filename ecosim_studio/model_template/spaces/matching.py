"""Matching rules: who meets whom, and in which order (template)."""


class OpenOffers:
    """The offers that are not sold out. Drawing and removing take little time."""

    def __init__(self, offers):
        self.items = [offer for offer in offers if offer.quantity > 0]
        self.places = {id(offer): place for place, offer in enumerate(self.items)}

    def __len__(self):
        return len(self.items)

    def __contains__(self, offer):
        return id(offer) in self.places

    def drop_if_sold_out(self, offer):
        if offer.quantity <= 0 and offer in self:
            place, last = self.places.pop(id(offer)), self.items.pop()
            if last is not offer:
                self.items[place] = last
                self.places[id(last)] = place

    def draw(self, number, random):
        """``number`` different offers in random order; all of them if there are fewer."""
        return random.sample(self.items, min(number or len(self.items), len(self.items)))


class MatchingRule:
    """Yields the pairs (demand, offer) in the order in which they meet.

    The market trades each pair before the next one is asked for, so the
    remaining quantities are always current.

    partners_observed: number of sellers that a buyer looks at; None for all
    price: function (demand, offer) -> price of this trade
    lower: True if a lower price is better for the buyer, False for a rate received
    probability: function (new price, old price) -> probability of changing the seller
    partners: {name of the buyer: name of the last seller}, kept by the market
    try_others: a buyer with demand left goes on to the other sellers observed
    per_unit: new sellers are observed for each unit, e.g. for each vacant job
    listed: buyers act in the order of their demands and not in random order
    """

    def __init__(self, partners_observed=None, price=None, lower=True, probability=None,
                 partners=None, try_others=True, per_unit=False, listed=False):
        self.partners_observed = partners_observed
        self.price = price or (lambda demand, offer: offer.price)
        self.lower = lower
        self.probability = probability
        self.partners = {} if partners is None else partners
        self.try_others = try_others
        self.per_unit = per_unit
        self.listed = listed

    def buyers(self, demands, random):
        demands = list(demands)
        if not self.listed:
            random.shuffle(demands)
        return demands

    def best_first(self, demand, offers):
        """Equal prices stay in the random order in which they were drawn."""
        return sorted(offers, key=lambda offer: self.price(demand, offer), reverse=not self.lower)

    def meetings(self, demands, offers, random):
        raise NotImplementedError


class RandomMatching(MatchingRule):
    """Buyers in random order meet sellers in random order until they have enough."""

    def meetings(self, demands, offers, random):
        live = [offer for offer in offers if offer.quantity > 0]
        for demand in self.buyers(demands, random):
            unseen = len(live)
            seen = 0
            while unseen and demand.quantity > 0 and seen != self.partners_observed:
                place = random.randrange(unseen)
                unseen -= 1
                seen += 1
                live[place], live[unseen] = live[unseen], live[place]
                offer = live[unseen]
                yield demand, offer
                if offer.quantity <= 0:  # sold out: nobody else needs to see it
                    live[unseen] = live[-1]
                    live.pop()


class BestPrice(MatchingRule):
    """Each buyer observes some random sellers and takes the best offers first."""

    def meetings(self, demands, offers, random):
        live = OpenOffers(offers)
        for demand in self.buyers(demands, random):
            while demand.quantity > 0 and len(live):
                before = demand.quantity
                for offer in self.best_first(demand, live.draw(self.partners_observed, random)):
                    yield demand, offer
                    live.drop_if_sold_out(offer)
                    if demand.quantity <= 0 or not self.try_others or \
                            self.per_unit and demand.quantity <= before - 1:
                        break
                if not self.per_unit or demand.quantity == before:
                    break  # seen everything once, or nothing could be bought


class PartnerSwitching(MatchingRule):
    """Each buyer stays with the last seller, or changes to a better one with a probability.

    The rule of Caiani et al. (2016): the better the new price, the more
    probable the change.
    """

    def meetings(self, demands, offers, random):
        live = OpenOffers(offers)
        of_seller = {}
        for offer in offers:
            of_seller.setdefault(offer.agent.name, offer)
        for demand in self.buyers(demands, random):
            if demand.quantity <= 0 or not len(live):
                continue
            observed = self.best_first(demand, live.draw(self.partners_observed, random))
            chosen = self.choose(demand, observed[0], of_seller.get(
                self.partners.get(demand.agent.name)), live, random)
            self.partners[demand.agent.name] = chosen.agent.name
            for offer in [chosen, *(o for o in observed if o is not chosen)]:
                yield demand, offer
                live.drop_if_sold_out(offer)
                if demand.quantity <= 0 or not self.try_others:
                    break

    def choose(self, demand, best, last, live, random):
        if last is None or last not in live:
            return best
        new, old = self.price(demand, best), self.price(demand, last)
        if not (new < old if self.lower else new > old):
            return last
        return best if random.random() < self.probability(new, old) else last


RULES = {'random': RandomMatching, 'best_price': BestPrice, 'partner_switching': PartnerSwitching}
