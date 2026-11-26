"""Review Swift listing and exact-read observations from the local archive."""

import argparse
import json
import math
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from .markets import quote_from_payload
from .paths import project_root
from .swift_archive import ARCHIVE
from .swift_market import MARKETS, SOURCE

MAX_OBSERVATION_AGE = 120


def _fresh(stamp, now):
    return type(stamp) in (int, float) and 0 <= now - stamp <= MAX_OBSERVATION_AGE


def _describe(quote):
    return {
        "observed_at": quote.observed_at,
        "price_ton": str(quote.price),
        "seller_ask_ton": str(quote.provider_ask) if quote.provider_ask is not None else None,
        "currency": quote.currency,
        "number": quote.gift_number,
        "attributes": dict(quote.attributes),
        "exact_link_reference": quote.exact_url,
        "photo_reference": quote.photo_url,
    }


def _classify(listing, checked_at, upstream_status, detail, now):
    if not _fresh(listing.observed_at, now):
        return "listing_stale"
    if checked_at is None or checked_at < listing.observed_at:
        return "detail_required"
    if not _fresh(checked_at, now):
        return "detail_stale"
    if upstream_status == "empty":
        return "partner_listing_unavailable"
    if detail is None:
        return "detail_unavailable"
    if (listing.gift_number, dict(listing.attributes)) != (
        detail.gift_number,
        dict(detail.attributes),
    ):
        return "identity_changed"
    if (listing.price, listing.provider_ask) != (detail.price, detail.provider_ask):
        return "price_changed"
    if listing.gift_number is None or set(dict(listing.attributes)) != {
        "model",
        "backdrop",
        "symbol",
    }:
        return "identity_incomplete"
    return "partner_consistent"


def _read_rows(db, market, collection, limit):
    has_detail = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='partner_detail'"
    ).fetchone()
    listings = db.execute(
        """SELECT identity,payload FROM partner_quotes WHERE market=? AND side='ask'
           AND review_fold(json_extract(payload,'$.collection_id'))=?
           ORDER BY observed DESC,identity LIMIT ?""",
        (market, collection.casefold(), limit),
    ).fetchall()
    for native, payload in listings:
        detail = None
        if has_detail:
            detail = db.execute(
                """SELECT observed,status,payload FROM partner_detail
                   WHERE market=? AND identity=? AND collection=?""",
                (market, native, collection.casefold()),
            ).fetchone()
        yield native, payload, *(detail or (None, None, None))


def _quote(raw, market, collection, native):
    quote = quote_from_payload(json.loads(raw))
    if (quote.market, quote.side, quote.source, quote.currency, quote.native_id) != (
        market,
        "ask",
        SOURCE,
        "TON",
        native,
    ) or quote.collection_id.casefold() != collection.casefold():
        raise ValueError("review_evidence_scope_mismatch")
    return quote


def review(path, market, collection, *, now, limit=3):
    if (
        market not in MARKETS
        or not isinstance(collection, str)
        or not collection.strip()
        or len(collection) > 200
        or type(limit) is not int
        or not 1 <= limit <= 10
        or not math.isfinite(now)
    ):
        raise ValueError("invalid_review_scope")
    report = {
        "status": "NO_ARCHIVE",
        "market": market,
        "collection": collection,
        "network_reads": 0,
        "trading_ready": False,
        "items": [],
    }
    path = Path(path)
    if not path.is_file():
        return report
    with closing(sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)) as db:
        db.create_function(
            "review_fold", 1, lambda text: text.casefold() if text is not None else None
        )
        db.execute("BEGIN")
        rows = list(_read_rows(db, market, collection, limit))
    for native, raw, checked_at, upstream_status, detail_raw in rows:
        listing = _quote(raw, market, collection, native)
        detail = _quote(detail_raw, market, collection, native) if detail_raw is not None else None
        report["items"].append(
            {
                "native_id": native,
                "listing": _describe(listing),
                "detail": _describe(detail) if detail is not None else None,
                "detail_checked_at": checked_at,
                "check": _classify(listing, checked_at, upstream_status, detail, now),
                "manual_native_check_required": True,
            }
        )
    report["status"] = "LOCAL_REVIEW"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", choices=MARKETS, required=True)
    parser.add_argument("--collection", required=True)
    parser.add_argument("--limit", type=int, choices=range(1, 11), default=3)
    args = parser.parse_args()
    path = project_root() / "data" / "secure-market" / ARCHIVE
    try:
        result = review(path, args.market, args.collection, now=time.time(), limit=args.limit)
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
        print(json.dumps({"status": "ARCHIVE_UNVERIFIED", "network_reads": 0}))
        raise SystemExit(1) from None
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
