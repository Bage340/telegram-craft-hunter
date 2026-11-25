"""Context for observed Portals asks, used only to prioritize PAPER investigation."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from statistics import median

from .portals_exit import entry_blocker

OBSERVATION_AGE = 120
MIN_PEERS = 3
MODEL_DISCOUNT = Decimal("0.15")
FLOOR_BUCKET_SECONDS = 900


@dataclass(frozen=True)
class ModelAskContext:
    floor: Decimal
    median: Decimal
    lots: int
    discount: Decimal

    @property
    def discounted(self):
        return self.discount >= MODEL_DISCOUNT


class ModelAsks:
    def __init__(self, quotes, *, collection, now):
        self.collection, self.now = collection, now
        groups = defaultdict(dict)
        for quote in quotes:
            if not self._eligible(quote):
                continue
            model = dict(quote.attributes).get("model")
            previous = groups[model].get(quote.native_id)
            if model and (previous is None or previous.observed_at < quote.observed_at):
                groups[model][quote.native_id] = quote
        self.groups = {
            model: tuple(sorted((quote.price, key) for key, quote in group.items()))
            for model, group in groups.items()
            if model and len(group) >= MIN_PEERS
        }

    def _eligible(self, quote):
        return (
            quote.collection_id == self.collection
            and 0 <= self.now - quote.observed_at <= OBSERVATION_AGE
            and (quote.source_at is None or quote.source_at <= quote.observed_at)
            and not entry_blocker(quote, quote.observed_at)
        )

    def context_for(self, quote):
        if not self._eligible(quote):
            return None
        model = dict(quote.attributes).get("model")
        prices = [price for price, key in self.groups.get(model, ()) if key != quote.native_id]
        if len(prices) < MIN_PEERS:
            return None
        floor = prices[0]
        return ModelAskContext(floor, median(prices), len(prices), (floor - quote.price) / floor)

    def floors(self):
        return {
            model: (values[0][0], len(values))
            for model, values in self.groups.items()
            if len(values) > MIN_PEERS
        }
