"""Chronological comparison of fixed, research-only Portals forecasts."""

import argparse
import json
import time
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from .flipping_calibration import metrics
from .flipping_stage6_diagnostics import _chronological_sale, _listings, _sales, read_only
from .market_comparisons import ComparisonIndex, best_comparison, hierarchical_floor
from .market_history import DAY
from .markets import Quote
from .paths import project_root
from .portals_exit import entry_blocker

MODELS = ("EXACT_7", "HIERARCHY_7", "MODEL_7", "MODEL_30", "MODEL_BACKDROP_SHRINK_30")
GROSS_MARKUP = Decimal("1.05")


def forecasts(sales, quote):
    stamp = quote.observed_at
    history = [
        (s.sold, s.price, s.traits, s.quality, s.number, s.gift)
        for s in sales
        if stamp - 30 * DAY <= s.sold < stamp and s.received < stamp
    ]
    windows = ComparisonIndex(history, now=stamp).profile(
        quote, days=(7, 30), excluding_gift=quote.native_id
    )
    indexed = {(row.level, row.days): row for row in windows}
    exact, backdrop, model = (indexed[key] for key in (("A", 7), ("B", 30), ("C", 30)))
    result = {}
    if exact.supported:
        result["EXACT_7"] = exact.median, exact.conservative
    if broad := best_comparison(windows):
        result["HIERARCHY_7"] = broad.median, hierarchical_floor(windows)
    for label, row in (("MODEL_7", indexed["C", 7]), ("MODEL_30", model)):
        if row.gifts >= 3 and row.sale_days >= 2:
            result[label] = row.median, row.conservative
    if "MODEL_30" in result and backdrop.gifts >= 3 and backdrop.sale_days >= 2:
        weight = Decimal(backdrop.gifts) / (backdrop.gifts + 5)
        result[MODELS[-1]] = (
            weight * backdrop.median + (1 - weight) * model.median,
            min(backdrop.conservative, model.conservative),
        )
    return result


def _forecast_metrics(rows, quotes):
    result = defaultdict(list)
    for quote, sales, actual in quotes:
        for name, (point, floor) in forecasts(sales, quote).items():
            result[name].append((point, floor, actual, None, None))
    return {"targets": rows, "models": {name: metrics(result[name]) for name in MODELS}}


def _outcome(quote, sales):
    cutoff = quote.observed_at + DAY
    after = [sale for sale in sales if quote.observed_at < sale.sold <= cutoff]
    if not after:
        return None
    earliest = min(sale.sold for sale in after)
    matches = [sale for sale in after if sale.sold == earliest]
    if len(matches) == 1:
        sale = matches[0]
        if sale.number == quote.gift_number and sale.traits == dict(quote.attributes):
            return sale.price
    return None


def evaluate(sales, quotes, *, as_of):
    pools, outcomes = defaultdict(list), defaultdict(list)
    for sale in sorted(sales, key=lambda row: row.sold):
        if (
            (sale.market, sale.currency) == ("portals", "GRAM")
            and _chronological_sale(sale)
            and sale.received <= as_of
        ):
            pools[sale.collection].append(sale)
            outcomes[sale.collection, sale.gift].append(sale)
    targets = sorted((rows[0] for rows in outcomes.values()), key=lambda row: row.sold)
    cutoff = targets[len(targets) * 7 // 10].sold if targets else as_of
    partitions = {"development": [], "holdout": []}
    for target in targets:
        quote = Quote(
            target.market,
            target.collection,
            "trade",
            Decimal(1),
            target.currency,
            target.sold,
            native_id=target.gift,
            attributes=tuple(target.traits.items()),
            gift_number=target.number,
        )
        split = "development" if target.sold < cutoff else "holdout"
        partitions[split].append((quote, pools[target.collection], target.price))
    proxies = {name: Counter() for name in MODELS}
    matured = linked = 0
    for quote in quotes:
        if (
            (quote.market, quote.currency) != ("portals", "GRAM")
            or not cutoff <= quote.observed_at <= as_of - DAY
            or entry_blocker(quote, quote.observed_at)
        ):
            continue
        matured += 1
        actual = _outcome(quote, outcomes[quote.collection_id, quote.native_id])
        linked += actual is not None
        threshold = quote.price * GROSS_MARKUP
        for name, (_, floor) in forecasts(pools[quote.collection_id], quote).items():
            if floor >= threshold:
                category = (
                    "unknown"
                    if actual is None
                    else "false_positive"
                    if actual < threshold
                    else "true_positive"
                )
                proxies[name][category] += 1
    return {
        "as_of": as_of,
        "holdout_from": cutoff,
        "eligible_receipts": sum(map(len, pools.values())),
        "sales": {name: _forecast_metrics(len(rows), rows) for name, rows in partitions.items()},
        "gross_ask_proxy_24h": {
            "matured_asks": matured,
            "linked_sales": linked,
            "gross_markup_pct": 5,
            "models": {
                name: dict.fromkeys(("unknown", "false_positive", "true_positive"), 0)
                | proxies[name]
                for name in MODELS
            },
        },
        "limitations": [
            "fixed_models_research_only",
            "latest_archived_ask_per_gift",
            "unknown_outcomes_are_not_negatives",
            "gross_proxy_before_fees_and_risk_reserve",
            "sale_forecasts_condition_on_a_completed_sale",
        ],
    }


def main():
    base = project_root() / "data/secure-market"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sales", type=Path, default=base / "v15-sales.sqlite3")
    parser.add_argument("--listings", type=Path, default=base / "v15-listings.sqlite3")
    parser.add_argument("--as-of", type=float, default=time.time())
    args = parser.parse_args()
    with read_only(args.sales) as sales, read_only(args.listings) as listings:
        quotes, _ = _listings(listings, args.as_of)
        report = evaluate(_sales(sales, frozen=True), quotes, as_of=args.as_of)
        report["first_verification_only"] = evaluate(
            _sales(sales, frozen=True, first_only=True), quotes, as_of=args.as_of
        )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
