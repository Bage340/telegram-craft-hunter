import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import pytest

from craft_hunter.flipping_sources import Page, PortalsSource
from craft_hunter.markets import HttpResponse, MarketSnapshot, PortalsAdapter, Quote
from craft_hunter.portals_catalog import Collection, ListingStore, scan_catalog
from craft_hunter.portals_price_updates import PriceUpdatePage, decode_price_updates

NOW = 1_700_000_000
COLLECTION = str(UUID(int=42))


def action(identity, *, source_at=NOW - 5, previous="10", price="8"):
    return {
        "type": "price_update",
        "created_at": datetime.fromtimestamp(source_at, UTC).isoformat(),
        "old_price": previous,
        "amount": price,
        "nft": {"id": str(UUID(int=identity)), "collection_id": COLLECTION},
    }


def decode(actions, *, now=NOW):
    return decode_price_updates({"actions": actions}, now=now)


def row_range(first, last):
    return [action(n, source_at=NOW - 200 + n) for n in range(first, last - 1, -1)]


def test_partner_request_has_only_documented_read_parameters():
    calls = []

    def get(url, *, params, headers):
        calls.append((url, params))
        return HttpResponse(200, {"actions": [action(100)]})

    source = PortalsSource(PortalsAdapter(get, partner_key="fixture"))
    page = source.price_update_page(16)
    assert page.status == "ok"
    assert calls == [
        (
            "https://portal-market.com/partners/market/actions/",
            {
                "action_types": "price_update",
                "sort_by": "created_at desc",
                "limit": "20",
                "offset": "16",
            },
        )
    ]


@pytest.mark.parametrize(
    "overrides",
    (
        {"type": "buy"},
        {"nft": {"id": "valid_collection_missing"}},
        {"created_at": "2026-01-01T01:02:03"},
        {"amount": "NaN"},
        {"old_price": "-1"},
        {"currency": "TON"},
    ),
)
def test_invalid_rows_are_not_hints_or_continuity_proof(overrides):
    result = decode([action(100) | overrides, action(101)])
    assert result.rows == 2 and result.rejected == 1
    assert len(result.events) == 1
    assert not result.contiguous


def test_equivalent_money_and_time_have_the_same_identity():
    pristine = action(100)
    reformatted = pristine | {
        "old_price": "10.000000000000000000",
        "amount": "8.0",
        "created_at": pristine["created_at"].replace("+00:00", "Z"),
    }
    assert decode([pristine]).events[0].key == decode([reformatted]).events[0].key
    assert not decode([pristine, reformatted]).contiguous


def test_overlap_survives_restart_and_duplicate_page_has_no_new_hints(tmp_path):
    path = tmp_path / "listings.sqlite3"
    with ListingStore(path) as store:
        store.refresh((Collection(COLLECTION, "test", Decimal(1), False),), NOW)
        report = store.price_updates.ingest(decode(row_range(100, 81)), 0, NOW)
        assert report["coverage"] == "bootstrap"
        assert report["unique_events"] == 20
        assert report["queued"] == 20
        assert store.price_updates.offset() == 0

    with ListingStore(path) as store:
        report = store.price_updates.ingest(decode(row_range(122, 103)), 0, NOW + 60)
        assert report["coverage"] == "backfill" and report["gaps"] == 0
        assert store.price_updates.offset() == 16

    with ListingStore(path) as store:
        report = store.price_updates.ingest(decode(row_range(106, 87)), 16, NOW + 120)
        assert report["coverage"] == "anchored"
        assert report["unique_events"] == 2
        assert store.price_updates.offset() == 0
        again = store.price_updates.ingest(decode(row_range(122, 103)), 0, NOW + 180)
        assert again["unique_events"] == 0 and again["duplicate_events"] == 20
        assert again["coverage"] == "anchored"


def test_missing_offset_overlap_is_recorded_as_gap(tmp_path):
    with ListingStore(tmp_path / "listings.sqlite3") as store:
        feed = store.price_updates
        feed.ingest(decode(row_range(100, 81)), 0, NOW)
        feed.ingest(decode(row_range(130, 111)), 0, NOW + 60)
        invalid = feed.ingest(decode(row_range(109, 90)), 16, NOW + 120)
        assert invalid["coverage"] == "gap_offset_drift"
        assert invalid["gaps"] == 1
        assert feed.offset() == 0


def test_price_event_is_only_hint_and_exact_read_leaves_background_capacity(tmp_path):
    listing = str(UUID(int=101))

    class Source:
        calls = []

        async def price_update_page(self, offset):
            self.calls.append(("price event", offset))
            return decode([action(101, price="6")])

        async def detail(self, collection, identity):
            self.calls.append(("exact", collection, identity))
            quote = Quote(
                "portals",
                COLLECTION,
                "ask",
                Decimal("8"),
                "GRAM",
                NOW,
                native_id=listing,
                single_gift=True,
                unlocked=True,
                self_owned=False,
                fiat_in_progress=False,
            )
            return MarketSnapshot("portals", "ok", (quote,), rows=1)

        async def listing_page(self, collection, offset):
            self.calls.append(("background", collection, offset))
            return Page(MarketSnapshot("portals", "empty"), None, True)

    class Screen:
        seen = set()
        filters = None
        prices = []

        async def page(self, collection, quotes, commission, *, sample):
            self.prices.extend(q.price for q in quotes)
            return ""

        async def backfill(self, store):
            return ""

    async def exercise():
        source, screen = Source(), Screen()
        with ListingStore(tmp_path / "listings.sqlite3") as store:
            store.refresh((Collection(COLLECTION, "test", Decimal(1), False),), NOW)
            report = await scan_catalog(
                source,
                store,
                page_budget=3,
                clock=lambda: NOW,
                screen=screen,
                price_update_watch=True,
                priority_watch=True,
            )
            assert source.calls == [
                ("price event", 0),
                ("exact", COLLECTION, listing),
                ("background", COLLECTION, None),
            ]
            assert screen.prices == [Decimal("8")]
            assert store.db.execute("SELECT price FROM market_listings").fetchall() == [("8",)]
            result = report["price_updates"]
            assert result["exact_active"] == 1 and result["exact_event_only"] == 1
            assert result["exact_drop_confirmed"] == 0
            assert result["event_to_detail_s"] == 5
            assert result["observed_to_detail_s"] == 0

    asyncio.run(exercise())


def test_feed_retry_pauses_without_discarding_head_progress(tmp_path):
    class Source:
        async def price_update_page(self, offset):
            assert offset == 16
            return PriceUpdatePage("unavailable", reason="rate_limited", retry_at=NOW + 600)

    async def exercise():
        with ListingStore(tmp_path / "listings.sqlite3") as store:
            store.refresh((Collection(COLLECTION, "test", Decimal(1), False),), NOW)
            store.price_updates.ingest(decode(row_range(100, 81)), 0, NOW)
            store.price_updates.ingest(decode(row_range(130, 111)), 0, NOW)
            report = await scan_catalog(
                Source(),
                store,
                page_budget=2,
                clock=lambda: NOW,
                price_update_watch=True,
            )
            assert report["reason"] == "rate_limited"
            assert store.price_updates.offset() == 16
            assert store.stamp("retry", 0) == NOW + 600

    asyncio.run(exercise())


def test_unverified_offset_is_a_gap_and_resumes_fresh_head(tmp_path):
    with ListingStore(tmp_path / "listings.sqlite3") as store:
        feed = store.price_updates
        feed.ingest(decode(row_range(100, 81)), 0, NOW)
        feed.ingest(decode(row_range(130, 111)), 0, NOW + 60)
        wrong = [row | {"type": "purchase"} for row in row_range(109, 90)]
        result = feed.ingest(decode(wrong), 16, NOW + 120)
        assert result["coverage"] == "gap_unverified_page"
        assert result["gaps"] == 1 and result["next_offset"] == 0
        assert result["unexpected_actions"] == 20 and result["unique_events"] == 0


def test_near_future_price_action_waits_for_the_clock_and_cannot_extend_coverage(tmp_path):
    candidate = str(UUID(int=1200))
    page = decode([action(1200, source_at=NOW + 24), action(1201, source_at=NOW + 120)])
    assert page.rejected == 1
    assert not page.contiguous
    with ListingStore(tmp_path / "listings.sqlite3") as store:
        store.refresh((Collection(COLLECTION, "test", Decimal(1), False),), NOW)
        result = store.price_updates.ingest(page, 0, NOW)
        assert result["deferred_clock"] == 1 and result["queued"] == 1
        assert result["coverage"] == "unverified_page"
        ordinary = Quote(
            "portals",
            COLLECTION,
            "ask",
            Decimal(9),
            "GRAM",
            NOW,
            native_id=candidate,
            source_at=NOW,
            single_gift=True,
            unlocked=True,
            self_owned=False,
            fiat_in_progress=False,
        )
        store.record_priority_detail(ordinary)
        assert store.set_owner_watch(candidate, True, NOW)
        assert store.queue_owner_review(NOW)
        early = store.claim_priority(NOW + 1, set(), lambda _: False, allow_events=True)
        assert early and early.event_at is None
        store.finish_priority(candidate, early.observed, checked_at=NOW + 2)
        assert store.claim_priority(NOW + 23, set(), None, allow_events=True) is None
        claim = store.claim_priority(NOW + 24, set(), None, allow_events=True)
        assert claim.listing == candidate and claim.event_at == NOW + 24
