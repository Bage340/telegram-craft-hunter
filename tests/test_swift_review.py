from dataclasses import replace
from decimal import Decimal

from craft_hunter.flipping_sources import Page
from craft_hunter.markets import MarketSnapshot, Quote
from craft_hunter.swift_probe import SwiftArchive
from craft_hunter.swift_review import review

NOW = 1800000000
COLLECTION = "Artisan Brick"


def ask(native, *, observed=NOW - 30):
    return Quote(
        "mrkt",
        COLLECTION,
        "ask",
        Decimal("1.23"),
        "TON",
        observed,
        native_id=native,
        gift_number=42,
        attributes=(("model", "M"), ("backdrop", "B"), ("symbol", "S")),
        source="swift_gifts_partner",
        price_basis="live_listing_total",
        provider_ask=Decimal("1.20"),
    )


def add_asks(archive, *quotes):
    archive.record(
        ("mrkt", COLLECTION, "ask", ""),
        Page(MarketSnapshot("mrkt", "ok", quotes), "1", False),
    )


def test_local_review_keeps_discovery_and_exact_recheck_as_separate_evidence(tmp_path):
    path = tmp_path / "swift.sqlite3"
    initial = ask("gift-1")
    exact = replace(initial, price=Decimal("1.24"), observed_at=NOW - 3)
    with SwiftArchive(path) as archive:
        add_asks(archive, initial)
        archive.record_detail(
            "mrkt", COLLECTION, "gift-1", MarketSnapshot("mrkt", "ok", (exact,)), observed=NOW - 2
        )
        assert archive.cursor(("mrkt", COLLECTION, "ask", "")) == "1"
    result = review(path, "mrkt", COLLECTION.lower(), now=NOW)
    (item,) = result["items"]
    assert item["native_id"] == "gift-1" and item["check"] == "price_changed"
    assert item["listing"]["price_ton"] == "1.23"
    assert item["detail"]["price_ton"] == "1.24"
    assert result["network_reads"] == 0 and result["trading_ready"] is False


def test_review_handles_missing_partial_and_stale_before_manual_verification(tmp_path):
    path = tmp_path / "swift.sqlite3"
    missing, partial = ask("missing"), ask("partial")
    stale = ask("stale", observed=NOW - 300)
    seen = ask("seen")
    with SwiftArchive(path) as archive:
        add_asks(archive, missing, partial, stale, seen)
        archive.record_detail(
            "mrkt", COLLECTION, "missing", MarketSnapshot("mrkt", "empty"), observed=NOW - 1
        )
        archive.record_detail(
            "mrkt",
            COLLECTION,
            "partial",
            MarketSnapshot("mrkt", "partial", (partial,)),
            observed=NOW - 1,
        )
        archive.record_detail(
            "mrkt", COLLECTION, "seen", MarketSnapshot("mrkt", "ok", (seen,)), observed=NOW - 1
        )
    result = review(path, "mrkt", COLLECTION, now=NOW, limit=4)
    assert {row["native_id"]: row["check"] for row in result["items"]} == {
        "missing": "partner_listing_unavailable",
        "partial": "detail_unavailable",
        "seen": "partner_consistent",
        "stale": "listing_stale",
    }


def test_review_is_local_and_does_not_create_a_missing_ledger(tmp_path):
    path = tmp_path / "absent.sqlite3"
    result = review(path, "mrkt", COLLECTION, now=NOW)
    assert result["status"] == "NO_ARCHIVE"
    assert result["network_reads"] == 0 and not path.exists()


def test_legacy_archive_read_keeps_existing_schema_unchanged(tmp_path):
    import sqlite3
    from contextlib import closing

    path = tmp_path / "swift.sqlite3"
    with SwiftArchive(path) as archive:
        add_asks(archive, ask("legacy"))
        with archive.db:
            archive.db.execute("DROP TABLE partner_detail")
    result = review(path, "mrkt", COLLECTION, now=NOW)
    assert result["items"][0]["check"] == "detail_required"
    with closing(sqlite3.connect(path)) as db:
        assert (
            db.execute("SELECT 1 FROM sqlite_master WHERE name='partner_detail'").fetchone() is None
        )
