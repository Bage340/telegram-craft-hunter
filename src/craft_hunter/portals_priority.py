"""Triage order for observed Portals listings. It never sets a price premium."""

from decimal import Decimal

from .portals_exit import entry_blocker
from .portals_listing import trait_rarities
from .purchase import money
from .valuation import classify_number

PRIORITY_TTL = 600
NUMBERS = {"N-S": 3, "N-A": 2, "N-B": 1}


def listing_priority(quote, kind):
    now = quote.observed_at
    if entry_blocker(quote, now):
        return 0
    floor = quote.market_floor
    floor_verified = money(floor, positive=True)
    near_floor = floor_verified and quote.price <= floor * Decimal("1.05")
    rarity = trait_rarities(quote)
    model_rarity = rarity.get("model")
    backdrop = dict(quote.attributes).get("backdrop", "").casefold().strip()
    traits = 3 * (model_rarity is not None and model_rarity <= 10)
    traits += 2 * (backdrop in {"black", "onyx black"})
    traits += NUMBERS.get(classify_number(quote.gift_number, now=now).pattern_class, 0)
    traits = min(8, traits + sum(rarity.get(key, 1000) <= 10 for key in ("backdrop", "symbol")))
    if kind == "price_drop":
        return 20 + 5 * near_floor + traits
    if kind != "new" or quote.source_at is None or not 0 <= now - quote.source_at <= PRIORITY_TTL:
        return 0
    return 5 * near_floor + traits
