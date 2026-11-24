"""Chronological evaluation against verified Portals sale receipts."""

import argparse
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from statistics import median

from .market_comparisons import ComparisonIndex, best_comparison, hierarchical_floor
from .market_history import DAY
from .markets import Quote
from .paths import project_root


def replay(rows, *, receipt_cutoff=True):
    benchmarks = defaultdict(list)
    pools = defaultdict(list)
    evaluated = set()
    cohort_size = 0
    for market, collection, currency, sold, received, price, traits, quality, number, gift in rows:
        cohort_size += 1
        pool = pools[(market, collection, currency)]
        identity = market, collection, currency, gift
        if identity in evaluated:
            pool.append((received, (sold, price, traits, quality, number, gift)))
            continue
        evaluated.add(identity)
        history = [
            row
            for seen, row in pool
            if sold - 30 * DAY <= row[0] < sold and (not receipt_cutoff or seen <= sold)
        ]
        quote = Quote(
            market,
            collection,
            "trade",
            price,
            currency,
            sold,
            attributes=tuple(traits.items()),
            gift_number=number,
        )
        index = ComparisonIndex(history, now=sold)
        windows = index.profile(quote, days=(7,), excluding_gift=gift)
        for row in windows:
            if row.supported:
                outcome = row.median, row.conservative, price, row.price_low, row.price_high
                benchmarks[row.level].append(outcome)
        if primary := best_comparison(windows):
            outcome = (
                primary.median,
                hierarchical_floor(windows),
                price,
                primary.price_low,
                primary.price_high,
            )
            benchmarks["HIERARCHY"].append(outcome)
            benchmarks["SELECTED_" + primary.level].append(outcome)
        pool.append((received, (sold, price, traits, quality, number, gift)))
    return {
        "sale_events": cohort_size,
        "labels": len(evaluated),
        "receipt_cutoff": receipt_cutoff,
        "models": {key: _metrics(values) for key, values in sorted(benchmarks.items())},
    }


def _metrics(rows):
    errors = [abs(point / actual - 1) * 100 for point, _, actual, _, _ in rows]
    count = len(rows)
    oversized = sum(floor > actual for _, floor, actual, _, _ in rows)
    intervals = [low <= actual <= high for _, _, actual, low, high in rows if low is not None]
    return {
        "forecasts": count,
        "median_absolute_pct_error": round(float(median(errors)), 2),
        "mean_absolute_pct_error": round(float(sum(errors) / count), 2),
        "conservative_above_realized": oversized,
        "conservative_above_realized_pct": round(100 * oversized / count, 2),
        "empirical_price_bands": len(intervals),
        "realized_within_band_pct": round(100 * sum(intervals) / len(intervals), 2)
        if intervals
        else None,
    }


def load_history(database: Path, limit):
    uri = database.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        rows = connection.execute(
            "SELECT market,collection,currency,source_at,received_at,amount,traits,"
            "identity_quality,gift_number,gift FROM completed_sales "
            "WHERE market='portals' AND currency='GRAM' AND unit_verified=1 "
            "ORDER BY source_at DESC,event_id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [
        (
            market,
            collection,
            currency,
            sold,
            received,
            Decimal(amount),
            json.loads(traits),
            quality,
            number,
            gift,
        )
        for (
            market,
            collection,
            currency,
            sold,
            received,
            amount,
            traits,
            quality,
            number,
            gift,
        ) in reversed(rows)
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database",
        type=Path,
        default=project_root() / "data/secure-market/v15-sales.sqlite3",
    )
    parser.add_argument(
        "--limit", type=int, default=6000, choices=range(1, 20001), metavar="1..20000"
    )
    args = parser.parse_args()
    rows = load_history(args.database, args.limit)
    print(
        json.dumps(
            {
                "strict_as_received": replay(rows),
                "event_time_reconstruction": replay(rows, receipt_cutoff=False),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
