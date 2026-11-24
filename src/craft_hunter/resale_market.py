"""Fresh exact-trait competition evidence shared by screening and PAPER rechecks."""

from dataclasses import dataclass
from decimal import Decimal

from .portals_exit import MAX_SNAPSHOT_AGE, entry_blocker
from .purchase import money

TRAIT_KEYS = {"model": "models", "backdrop": "backdrops", "symbol": "symbols"}


@dataclass(frozen=True)
class Competition:
    floor: Decimal | None = None
    count: int = 0
    valid_until: float | None = None
    reason: str = ""


def competition_filters(quote):
    traits = dict(quote.attributes)
    if (
        set(traits) != TRAIT_KEYS.keys()
        or len(quote.attributes) != 3
        or any(not value.strip() or "," in value for value in traits.values())
    ):
        return None
    return {TRAIT_KEYS[name]: value for name, value in traits.items()}


def exact_competition(ask, book, *, now):
    if competition_filters(ask) is None:
        return Competition(reason="resale_traits_unverified")
    if book.status != "ok":
        return Competition(reason=book.reason or "resale_competition_unverified")
    traits = dict(ask.attributes)
    competitors = [
        other
        for other in book.quotes
        if other.native_id
        and other.native_id != ask.native_id
        and other.collection_id == ask.collection_id
        and other.currency == ask.currency
        and other.status == "active"
        and other.side == "ask"
        and other.single_gift is not False
        and 0 <= now - other.observed_at < MAX_SNAPSHOT_AGE
        and money(other.price, positive=True)
        and len(other.attributes) == 3
        and dict(other.attributes) == traits
    ]
    count = len({quote.native_id for quote in competitors})
    if not any(not entry_blocker(other, now) for other in competitors):
        return Competition(count=count, reason="resale_competition_unverified")
    floor = min(competitors, key=lambda q: q.price)
    verified_until = max(
        quote.observed_at + MAX_SNAPSHOT_AGE
        for quote in competitors
        if not entry_blocker(quote, now)
    )
    return Competition(
        floor.price, count, min(floor.observed_at + MAX_SNAPSHOT_AGE, verified_until)
    )
