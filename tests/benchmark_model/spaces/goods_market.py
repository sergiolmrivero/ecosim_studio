"""Goods_Market: market for consumption goods."""
from spaces.market import Market


class GoodsMarket(Market):
    """Rules are in utils/model_data.py; add only what this market does differently."""

    market_id = 'goods_market'

    def run_phase(self, phase):
        """Also calculates the average price, weighted with the quantities."""
        self._value = 0.0
        super().run_phase(phase)
        if self.traded_quantity > 0:
            self.average_price = self._value / self.traded_quantity

    def trade(self, demand, offer):
        quantity = super().trade(demand, offer)
        self._value += offer.price * quantity
        return quantity
