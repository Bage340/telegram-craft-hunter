"""Observed follow-up at fixed horizons for sampled Portals price episodes."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal

from .portals_listing import portals_share_url
from .purchase import money

HORIZONS = (900, 3600, 6 * 3600, 86400, 7 * 86400)
OUTCOMES = (
    "immature",
    "confirmed_sale_at_ask",
    "confirmed_sale_other_price",
    "seen_at_or_after_horizon",
    "episode_identity_ambiguous",
    "outcome_unknown",
)


@dataclass(frozen=True)
class PriceEpisode:
    gift: str
    collection: str
    currency: str
    listed: float
    first_seen: float
    last_seen: float
    amount: Decimal

    @property
    def identity(self):
        return self.gift, self.collection, self.currency


@dataclass(frozen=True)
class FrozenSale:
    gift: str
    collection: str
    currency: str
    sold: float
    received: float
    amount: Decimal

    @property
    def identity(self):
        return self.gift, self.collection, self.currency


def _first_episodes(episodes, as_of):
    candidates = defaultdict(list)
    for episode in episodes:
        if (
            episode.gift
            and 0 < episode.listed <= episode.first_seen <= episode.last_seen
            and episode.first_seen <= as_of
            and money(episode.amount, positive=True)
        ):
            candidates[episode.gift].append(episode)
    for group in candidates.values():
        group.sort(key=lambda row: row.first_seen)
        first = group[0]
        same_start = len(group) > 1 and group[1].first_seen == first.first_seen
        inconsistent_identity = any(row.identity != first.identity for row in group)
        ambiguous = same_start or inconsistent_identity
        if first.last_seen > as_of:
            first = replace(first, last_seen=first.first_seen)
        yield first, ambiguous


def _confirmed_sales(sales, as_of):
    confirmed = defaultdict(list)
    for sale in sales:
        if 0 < sale.sold <= sale.received <= as_of and money(sale.amount, positive=True):
            confirmed[sale.identity].append(sale)
    return confirmed


def _earliest_sale(episode, sales):
    after_first = [sale for sale in sales if sale.sold > episode.first_seen]
    soonest = min((sale.sold for sale in after_first), default=None)
    amounts = {sale.amount for sale in after_first if sale.sold == soonest}
    return soonest, amounts


def _outcome(episode, ambiguous, sold, amounts, end, as_of):
    if end > as_of:
        return "immature"
    sold_in_horizon = sold is not None and sold <= end
    seen_after_sale = sold is not None and episode.last_seen >= sold
    if ambiguous or seen_after_sale or (sold_in_horizon and len(amounts) != 1):
        return "episode_identity_ambiguous"
    if sold_in_horizon:
        return (
            "confirmed_sale_at_ask" if episode.amount in amounts else "confirmed_sale_other_price"
        )
    if episode.last_seen >= end:
        return "seen_at_or_after_horizon"
    return "outcome_unknown"


def horizon_outcomes(episodes, sales, *, as_of, horizons=HORIZONS):
    """Count recorded outcomes from one earliest price episode per native identity.

    Neither delayed sale receipts nor future observations are assumed available
    at the reporting cutoff. Repeated sightings prove offers at specific times.
    """
    sales_by_identity = _confirmed_sales(sales, as_of)
    counts = {str(seconds): Counter(dict.fromkeys(OUTCOMES, 0)) for seconds in horizons}
    for episode, ambiguous in _first_episodes(episodes, as_of):
        sold, amounts = _earliest_sale(episode, sales_by_identity.get(episode.identity, ()))
        for seconds in horizons:
            end = episode.first_seen + seconds
            kind = _outcome(episode, ambiguous, sold, amounts, end, as_of)
            counts[str(seconds)][kind] += 1
    return {seconds: {"episodes": values.total(), **values} for seconds, values in counts.items()}


def load_price_episodes(db):
    return [
        PriceEpisode(gift, collection, currency, listed, first_seen, last_seen, Decimal(amount))
        for gift, collection, currency, listed, first_seen, last_seen, amount in db.execute(
            """SELECT listing,collection,currency,listed_at,first_seen,last_seen,price
               FROM listing_price_episodes WHERE currency='GRAM'"""
        )
        if portals_share_url(gift) and portals_share_url(collection)
    ]


def _has_exact_presence(db):
    return (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='listing_exact_presence'"
        ).fetchone()
        is not None
    )


def latest_exact_observed_at(db):
    if not _has_exact_presence(db):
        return None
    return db.execute("SELECT max(observed) FROM listing_exact_presence").fetchone()[0]


def summarize_exact_presence(db, listings, sales, *, as_of):
    if not _has_exact_presence(db):
        return {"available": False}
    rows = db.execute(
        "SELECT listing,collection,status,observed FROM listing_exact_presence WHERE observed<=?",
        (as_of,),
    )
    quotes = {
        (q.native_id, q.collection_id): q.observed_at
        for q in listings
        if q.status == "active" and q.currency == "GRAM"
    }
    sold = _confirmed_sales(sales, as_of)

    latest = {}
    counts = Counter({"observed": 0, "not_listed": 0})
    unlinked = older_than_quote = 0
    for gift, collection, status, observed in rows:
        if status not in counts:
            continue
        counts[status] += 1
        latest[status] = max(latest.get(status, observed), observed)
        if status == "not_listed":
            key = gift, collection
            last_ask = quotes.get(key)
            older_than_quote += last_ask is not None and observed < last_ask
            past_sales = sold.get((gift, collection, "GRAM"), ())
            unlinked += last_ask is None or not any(
                last_ask < sale.sold <= observed for sale in past_sales
            )
    return {
        "available": True,
        "latest_by_status": {
            status: {"count": count, "most_recent_at": latest.get(status)}
            for status, count in counts.items()
        },
        "not_listed_without_linked_frozen_sale": unlinked,
        "not_listed_older_than_latest_ask": older_than_quote,
    }
