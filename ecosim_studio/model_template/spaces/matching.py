"""Matching rules: who meets whom, and in which order (template)."""


class MatchingRule:
    """Yields the pairs (demand, offer) in the order in which they meet.

    The market trades each pair before the next one is asked for, so the
    remaining quantities are always current.
    """

    def __init__(self, partners_observed=None):
        self.partners_observed = partners_observed

    def meetings(self, demands, offers, random):
        raise NotImplementedError


class RandomMatching(MatchingRule):
    """Buyers in random order meet sellers in random order until they have enough."""

    def meetings(self, demands, offers, random):
        demands = list(demands)
        random.shuffle(demands)
        live = [offer for offer in offers if offer.quantity > 0]
        for demand in demands:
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


RULES = {'random': RandomMatching}
