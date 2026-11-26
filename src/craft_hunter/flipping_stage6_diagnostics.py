"""Audit Portals comparison coverage and observed listing outcomes from local archives."""

import argparse
import json
import math
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from statistics import median
from typing import NamedTuple
from unicodedata import normalize

from .flipping_backtest import replay
from .flipping_listing_outcomes import (
    FrozenSale,
    horizon_outcomes,
    latest_exact_observed_at,
    load_price_episodes,
    summarize_exact_presence,
)
from .market_history import DAY, TRAITS
from .markets import quote_from_payload
from .paths import project_root
from .portals_listing import portals_share_url
from .purchase import money
from .valuation import classify_number

COHORTS = (
    "collection",
    "model",
    "model_backdrop",
    "model_backdrop_symbol",
    "A",
    "A_normalized",
)


class Sale(NamedTuple):
    market: str
    collection: str
    currency: str
    sold: float
    received: float
    price: Decimal
    traits: dict
    quality: str
    number: int | None
    gift: str


@contextmanager
def read_only(path):
    uri = Path(path).resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("BEGIN")
        yield connection


def _sales(db, *, frozen=False, first_only=False):
    if frozen:
        query = """SELECT market,collection,currency,source_at,received_at,amount,traits,
                          identity_quality,gift_number,gift
                   FROM sales_frozen_receipts"""
        if first_only:
            query += " WHERE first_verification=1"
        query += " ORDER BY source_at,event_id"
    else:
        query = """SELECT market,collection,currency,source_at,received_at,amount,traits,
                          identity_quality,gift_number,gift
                   FROM completed_sales WHERE unit_verified=1 ORDER BY source_at,event_id"""
    sales = []
    for row in db.execute(query):
        market, collection, currency, sold, received, price, traits, quality, number, gift = row
        sales.append(
            Sale(
                market,
                collection,
                currency,
                sold,
                received,
                Decimal(price),
                json.loads(traits),
                quality,
                number,
                gift,
            )
        )
    return sales


def _listings(db, as_of):
    rows = db.execute(
        """SELECT id, collection, currency, last_seen, quote
           FROM market_listings WHERE last_seen <= ? ORDER BY last_seen,id""",
        (as_of,),
    )
    mismatches = 0
    quotes = []
    for gift, collection, currency, last_seen, payload in rows:
        quote = quote_from_payload(json.loads(payload))
        if (quote.native_id, quote.collection_id, quote.currency, quote.observed_at) != (
            gift,
            collection,
            currency,
            last_seen,
        ):
            mismatches += 1
        else:
            quotes.append(quote)
    superseded = db.execute(
        "SELECT count(*) FROM market_listings WHERE first_seen<=? AND last_seen>?",
        (as_of, as_of),
    ).fetchone()[0]
    return quotes, {
        "listing_rows": len(quotes) + mismatches,
        "listing_key_mismatches": mismatches,
        "listing_quotes_superseded_after_cutoff": superseded,
    }


def _normalize_trait(value):
    return " ".join(normalize("NFKC", value).casefold().split())


def _cohorts(traits, number, now):
    labels = [traits.get(key) for key in TRAITS]
    model, backdrop, symbol = (label if isinstance(label, str) else None for label in labels)
    number_class = classify_number(number, now=now).pattern_class
    exact = (model, backdrop, symbol, number_class)
    normalized = ()
    if all((model, backdrop, symbol)) and number_class != "UNKNOWN":
        names = tuple(_normalize_trait(value) for value in exact[:3])
        if all(names):
            normalized = (*names, number_class)
    keys = ((), (model,), (model, backdrop), (model, backdrop, symbol), exact, normalized)
    for name, values in zip(COHORTS, keys, strict=True):
        if any(not value for value in values) or (
            name in {"A", "A_normalized"} and (not values or number_class == "UNKNOWN")
        ):
            continue
        yield name, values


def _chronological_sale(sale):
    return (
        0 < sale.sold <= sale.received
        and math.isfinite(sale.received)
        and bool(sale.gift)
        and money(sale.price, positive=True)
    )


def _indexed_sales(sales):
    groups = defaultdict(list)
    for sale in sales:
        if _chronological_sale(sale):
            scope = sale.market, sale.collection, sale.currency
            for cohort, key in _cohorts(sale.traits, sale.number, sale.sold):
                groups[scope, cohort, key].append(sale)
    return groups


def _prior_counts(rows, observed, gift):
    earliest = observed - 30 * DAY
    week = observed - 7 * DAY
    month_gifts, week_gifts = set(), set()
    for row in rows:
        if earliest <= row.sold < observed and row.received < observed and row.gift != gift:
            month_gifts.add(row.gift)
            if row.sold >= week:
                week_gifts.add(row.gift)
    return len(week_gifts), len(month_gifts)


def cohort_support(listings, sales):
    """Count independently observed gifts using strictly prior receipt and source times."""
    groups = _indexed_sales(sales)
    strength = {str(days): {name: Counter() for name in COHORTS} for days in (7, 30)}
    for ask in listings:
        scope = ask.market, ask.collection_id, ask.currency
        keys = dict(_cohorts(dict(ask.attributes), ask.gift_number, ask.observed_at))
        for cohort in COHORTS:
            rows = groups.get((scope, cohort, keys.get(cohort)), ())
            week, month = _prior_counts(rows, ask.observed_at, ask.native_id)
            strength["7"][cohort][week] += 1
            strength["30"][cohort][month] += 1
    return {
        days: {
            level: {
                "no_gifts": counts[0],
                "at_least_one": counts.total() - counts[0],
                "at_least_three": sum(count for size, count in counts.items() if size >= 3),
                "max_gifts": max(counts, default=0),
            }
            for level, counts in cohorts.items()
        }
        for days, cohorts in strength.items()
    }


def _traits_complete(traits):
    return all(isinstance(traits.get(key), str) and traits[key].strip() for key in TRAITS)


def _traits_differ(quote, sale):
    traits = dict(quote.attributes)
    return any(traits.get(key) != sale.traits.get(key) for key in TRAITS)


def _link_integrity(listings, sales):
    asks = {quote.native_id: quote for quote in listings}
    linked = [(asks[sale.gift], sale) for sale in sales if sale.gift in asks]
    return {
        "same_native_id_sale_events": len(linked),
        "same_native_id_gifts": len({sale.gift for _, sale in linked}),
        "collection_mismatch": sum(ask.collection_id != sale.collection for ask, sale in linked),
        "currency_mismatch": sum(ask.currency != sale.currency for ask, sale in linked),
        "known_number_mismatch": sum(
            ask.gift_number is not None
            and sale.number is not None
            and ask.gift_number != sale.number
            for ask, sale in linked
        ),
        "trait_label_mismatch": sum(_traits_differ(ask, sale) for ask, sale in linked),
    }


def _listing_inventory(listings, integrity, episodes, event_counts, as_of):
    quotes = [quote for quote in listings if quote.status == "active"]
    future_stamps = [
        quote.source_at - quote.observed_at
        for quote in quotes
        if quote.source_at is not None and quote.source_at > quote.observed_at
    ]
    return {
        **integrity,
        "active_listing_snapshots": len(quotes),
        "listing_missing_traits": sum(not _traits_complete(dict(q.attributes)) for q in quotes),
        "listing_missing_number": sum(q.gift_number is None for q in quotes),
        "listing_invalid_native_id": sum(not portals_share_url(q.native_id) for q in quotes),
        "listing_invalid_collection_id": sum(
            not portals_share_url(q.collection_id) for q in quotes
        ),
        "listing_source_after_observation": len(future_stamps),
        "listing_source_after_observation_median_s": median(future_stamps)
        if future_stamps
        else None,
        "listing_source_after_observation_max_s": max(future_stamps, default=None),
        "listing_price_episodes_first_seen": sum(e.first_seen <= as_of for e in episodes),
        "listing_events_by_kind": event_counts,
    }


def _sales_inventory(history, frozen, coverage, as_of):
    by_scope = Counter((sale.market, sale.currency) for sale in history)
    return {
        "sales_by_market_currency": {f"{m}/{c}": n for (m, c), n in sorted(by_scope.items())},
        "strict_frozen_portals_sales": len(frozen),
        "fresh_coverage": {
            str(days): sum(
                oldest <= as_of - days * DAY and 0 <= as_of - newest <= 300
                for oldest, newest in coverage
            )
            for days in (7, 30)
        },
    }


def _sales_integrity(sales):
    return {
        "verified_sales": len(sales),
        "independent_gifts": len({sale.gift for sale in sales}),
        "missing_traits": sum(not _traits_complete(sale.traits) for sale in sales),
        "missing_number": sum(sale.number is None for sale in sales),
        "invalid_native_id": sum(not portals_share_url(sale.gift) for sale in sales),
        "invalid_collection_id": sum(not portals_share_url(sale.collection) for sale in sales),
        "source_after_receipt": sum(sale.sold > sale.received for sale in sales),
    }


def _portals(rows):
    return [row for row in rows if (row.market, row.currency) == ("portals", "GRAM")]


def _price_replay(rows, *, frozen):
    result = replay([row for row in rows if _chronological_sale(row)], frozen=frozen)
    calibration = result["calibration"]
    holdout = calibration["splits"]["holdout"]
    return {
        "events": result["sale_events"],
        "labels": result["labels"],
        "point_in_time_certified": calibration["point_in_time_certified"],
        "holdout_labels": holdout["labels"],
        "all_targets_metrics": result["models"],
        "holdout_metrics": holdout["levels"],
    }


def _as_of(sales_db, listings_db):
    stamps = [
        sales_db.execute("SELECT max(received_at) FROM completed_sales").fetchone()[0],
        sales_db.execute("SELECT max(received_at) FROM sales_frozen_receipts").fetchone()[0],
        sales_db.execute("SELECT max(newest) FROM sales_verified_coverage").fetchone()[0],
        listings_db.execute("SELECT max(last_seen) FROM market_listings").fetchone()[0],
        latest_exact_observed_at(listings_db),
    ]
    return max((stamp for stamp in stamps if stamp is not None and math.isfinite(stamp)), default=0)


def diagnostics(sales_path, listings_path, *, as_of=None):
    with read_only(sales_path) as sales_db, read_only(listings_path) as listings_db:
        cutoff = _as_of(sales_db, listings_db) if as_of is None else as_of
        if not math.isfinite(cutoff) or not 0 <= cutoff < 253402300800:
            raise ValueError("Invalid reporting cutoff")
        history = [row for row in _sales(sales_db) if row.received <= cutoff]
        frozen = _portals([row for row in _sales(sales_db, frozen=True) if row.received <= cutoff])
        listings, listing_integrity = _listings(listings_db, cutoff)
        receipts = [
            FrozenSale(r.gift, r.collection, r.currency, r.sold, r.received, r.price)
            for r in frozen
        ]
        exact_presence = summarize_exact_presence(listings_db, listings, receipts, as_of=cutoff)
        episodes = load_price_episodes(listings_db)
        event_counts = dict(
            listings_db.execute(
                "SELECT kind,count(*) FROM listing_events WHERE at<=? GROUP BY kind",
                (cutoff,),
            )
        )
        coverage = sales_db.execute(
            "SELECT oldest,newest FROM sales_verified_coverage WHERE market='portals'"
        ).fetchall()
    legacy = _portals(history)
    asks = [
        q
        for q in listings
        if (q.market, q.currency, q.side, q.status) == ("portals", "GRAM", "ask", "active")
        and q.single_gift is True
        and q.self_owned is False
        and portals_share_url(q.native_id)
        and portals_share_url(q.collection_id)
    ]
    outcomes = horizon_outcomes(episodes, receipts, as_of=cutoff)
    return {
        "as_of": cutoff,
        "as_of_utc": datetime.fromtimestamp(cutoff, UTC).isoformat(),
        "inventory": _listing_inventory(listings, listing_integrity, episodes, event_counts, cutoff)
        | _sales_inventory(history, frozen, coverage, cutoff),
        "portals_sale_integrity": _sales_integrity(legacy),
        "portals_same_native_id_integrity": _link_integrity(asks, legacy),
        "asks_in_cohort_diagnostic": len(asks),
        "cohort_support": {
            "frozen": cohort_support(asks, frozen),
            "legacy_diagnostic": cohort_support(asks, legacy),
        },
        "chronological_prices": {
            "frozen": _price_replay(frozen, frozen=True),
            "legacy_diagnostic": _price_replay(legacy, frozen=False),
        },
        "listing_outcomes": outcomes,
        "listing_exact_presence": exact_presence,
        "evidence_limits": [
            "legacy_sale_fields_may_have_changed_after_original_receipt",
            "latest_archived_ask_per_gift_is_an_observation_sample",
            "a_prior_gift_count_is_neither_complete_coverage_nor_policy_clearance",
            "price_replay_uses_only_realized_sale_targets",
            "horizon_is_since_first_observation_of_first_eligible_price_episode",
            "seen_at_or_after_horizon_does_not_imply_continuous_offering",
            "unseen_has_unknown_outcome",
            "exact_presence_is_a_latest_snapshot_not_a_removal_or_sale_event_log",
            "no_sell_through_probability_estimated",
        ],
    }


def main():
    folder = project_root() / "data" / "secure-market"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sales", type=Path, default=folder / "v15-sales.sqlite3")
    parser.add_argument("--listings", type=Path, default=folder / "v15-listings.sqlite3")
    parser.add_argument("--as-of", type=float, help="Reporting cutoff as UTC Unix seconds")
    args = parser.parse_args()
    print(json.dumps(diagnostics(args.sales, args.listings, as_of=args.as_of), indent=2))


if __name__ == "__main__":
    main()
