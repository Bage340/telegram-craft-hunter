"""Chronological evaluation against verified Portals sale receipts."""

import argparse
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from .flipping_calibration import Calibration, metrics
from .market_comparisons import ComparisonIndex, best_comparison, hierarchical_floor
from .market_history import DAY
from .markets import Quote
from .paths import project_root


def replay(rows, *, receipt_cutoff=True, frozen=False):
    rows = sorted(rows, key=lambda row: row[3])
    calibration = Calibration(rows, receipt_cutoff=receipt_cutoff, frozen=frozen)
    benchmarks = defaultdict(list)
    pools = defaultdict(list)
    evaluated = set()
    for market, collection, currency, sold, received, price, traits, quality, number, gift in rows:
        group = market, collection, currency
        pool = pools[group]
        identity = market, collection, currency, gift
        sale = sold, price, traits, quality, number, gift
        if identity in evaluated:
            pool.append((received, sale))
            continue
        evaluated.add(identity)
        history = [
            row
            for seen, row in pool
            if sold - 7 * DAY <= row[0] < sold and (not receipt_cutoff or seen < sold)
        ]
        quote = Quote(
            market,
            collection,
            "trade",
            Decimal(1),  # The target amount is an outcome, never a forecast input.
            currency,
            sold,
            attributes=tuple(traits.items()),
            gift_number=number,
        )
        index = ComparisonIndex(history, now=sold)
        windows = index.profile(quote, days=(7,), excluding_gift=gift)
        primary = best_comparison(windows)
        floor = hierarchical_floor(windows)
        calibration.record(group, sold, price, windows, primary, floor)
        for row in windows:
            if row.supported:
                outcome = row.median, row.conservative, price, row.price_low, row.price_high
                benchmarks[row.level].append(outcome)
        if primary:
            outcome = (
                primary.median,
                floor,
                price,
                primary.price_low,
                primary.price_high,
            )
            benchmarks["HIERARCHY"].append(outcome)
            benchmarks["SELECTED_" + primary.level].append(outcome)
        pool.append((received, sale))
    return {
        "sale_events": len(rows),
        "labels": len(evaluated),
        "receipt_cutoff": receipt_cutoff,
        "models": {key: metrics(values) for key, values in sorted(benchmarks.items())},
        "calibration": calibration.report(),
    }


def load_history(database: Path, limit, *, frozen=False):
    uri = database.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        if frozen:
            if not connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sales_frozen_receipts'"
            ).fetchone():
                return []
            source = "FROM sales_frozen_receipts WHERE market='portals' AND currency='GRAM' "
        else:
            source = (
                "FROM completed_sales WHERE market='portals' AND currency='GRAM' "
                "AND unit_verified=1 "
            )
        rows = connection.execute(
            "SELECT market,collection,currency,source_at,received_at,amount,traits,"
            "identity_quality,gift_number,gift "
            + source
            + "ORDER BY source_at DESC,event_id DESC LIMIT ?",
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
                "strict_as_received": replay(
                    load_history(args.database, args.limit, frozen=True), frozen=True
                ),
                "legacy_receipt_diagnostic": replay(rows),
                "event_time_reconstruction": replay(rows, receipt_cutoff=False),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
