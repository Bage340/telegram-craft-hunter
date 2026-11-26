import asyncio
from dataclasses import replace
from decimal import Decimal
from uuid import UUID

from craft_hunter.flipping_sources import Page, PortalsSource
from craft_hunter.markets import HttpResponse, MarketSnapshot, PortalsAdapter, Quote
from craft_hunter.portals_catalog import Collection, ListingStore, scan_catalog

A, B = (str(UUID(int=i)) for i in (1, 2))


def collection(key, volume):
    return Collection(key, key, Decimal(volume), False)


def ask(key, native, price="5", observed=1000):
    return Quote("portals", key, "ask", Decimal(price), "GRAM", observed, native_id=native)


class Source:
    def __init__(self):
        self.calls = []
        self.pages = {}

    async def collections(self):
        self.calls.append("catalog")
        return "ok", (collection(A, 5), collection(B, 10))

    async def listing_page(self, key, offset):
        self.calls.append((key, offset))
        return self.pages.get((key, offset), Page(MarketSnapshot("portals", "empty"), None, True))


def response(*quotes, next_cursor=None):
    return Page(
        MarketSnapshot("portals", "ok", quotes, rows=len(quotes)),
        next_cursor,
        next_cursor is None,
    )


def test_bounded_catalog_resume_priority_dedup_and_price_changes(tmp_path):
    async def exercise():
        path = tmp_path / "listings.sqlite3"
        source = Source()
        original = ask(B, "first")
        source.pages = {
            (B, None): response(original, next_cursor="20"),
            (B, "20"): response(original, ask(B, "second")),
            (A, None): response(ask(A, "third")),
        }
        with ListingStore(path) as store:
            report = await scan_catalog(source, store, page_budget=1, clock=lambda: 1000)
        assert source.calls == ["catalog", (B, None)]
        assert report["available_collections"] == 2
        assert report["new_listings"] == 1

        with ListingStore(path) as store:
            report = await scan_catalog(source, store, page_budget=2, clock=lambda: 1030)
            assert source.calls[-2:] == [(A, None), (B, "20")]
            assert source.calls.count("catalog") == 1
            assert report["new_listings"] == 2
            assert report["unchanged_listings"] == 1
            assert report["tracked_listings"] == 3
            assert report["fresh_listings"] == 3
            source.pages[(B, None)] = response(
                replace(original, price=Decimal("4"), observed_at=1600)
            )
            report = await scan_catalog(source, store, page_budget=2, clock=lambda: 1600)
            assert report["price_changes"] == 1
            assert report["fresh_listings"] == 1
            assert store.db.execute(
                "SELECT kind, count(*) FROM listing_events GROUP BY kind ORDER BY kind"
            ).fetchall() == [("new", 3), ("price_changed", 1)]

    asyncio.run(exercise())


def test_rate_limit_retains_checkpoint_and_stops_dispatch(tmp_path):
    async def exercise():
        source = Source()
        source.pages[(B, None)] = response(ask(B, "first"), next_cursor="20")
        source.pages[(B, "20")] = Page(
            MarketSnapshot("portals", "unavailable", reason="rate_limited", retry_at=1200),
            None,
            False,
        )
        with ListingStore(tmp_path / "listings.sqlite3") as store:
            await scan_catalog(source, store, page_budget=2, clock=lambda: 1000)
            report = await scan_catalog(source, store, page_budget=3, clock=lambda: 1030)
            assert report["reason"] == "rate_limited"
            assert source.calls[-1] == (B, "20")
            await scan_catalog(source, store, clock=lambda: 1100)
            assert source.calls.count((B, "20")) == 1
            source.pages[(B, "20")] = response(ask(B, "second", observed=1200))
            await scan_catalog(source, store, clock=lambda: 1200)
            assert source.calls.count((B, "20")) == 2

    asyncio.run(exercise())


def test_collection_catalog_and_newest_page_use_official_get():
    queries = []

    def get(url, *, params, headers):
        queries.append((url, params))
        if url.endswith("/collections/preview"):
            return HttpResponse(
                200, {"collections": [{"id": A, "name": "Gift", "day_volume": "12.01"}]}
            )
        return HttpResponse(200, {"results": []})

    source = PortalsSource(PortalsAdapter(get, partner_key="test"))
    assert source.collections() == ("ok", (Collection(A, "Gift", Decimal("12.01"), None),))
    assert source.listing_page(A, "20").terminal
    assert queries[-1][1] == {
        "collection_id": A,
        "limit": "20",
        "status": "listed",
        "sort_by": "listed_at desc",
        "offset": "20",
    }


def test_slow_rotation_cannot_starve_saved_deep_page(tmp_path):
    async def exercise():
        source = Source()
        source.pages[(B, None)] = response(ask(B, "first"), next_cursor="16")
        with ListingStore(tmp_path / "listings.sqlite3") as store:
            await scan_catalog(source, store, page_budget=2, clock=lambda: 1000)
            await scan_catalog(source, store, page_budget=2, clock=lambda: 2000)
            assert source.calls[-2:] == [(B, "16"), (A, None)]

    asyncio.run(exercise())


def test_fee_cache_retains_exact_rate_only_inside_ttl(tmp_path):
    with ListingStore(tmp_path / "listings.sqlite3") as store:
        assert store.cached_fee(1000) is None
        store.save_fee(1000, Decimal("0.020019"))
        assert store.cached_fee(1100) == Decimal("0.020019")
        assert store.cached_fee(999) is None
        assert store.cached_fee(1601) is None


def test_mixed_sampling_uses_a_slot_for_floor_without_advancing_listing_cursor(tmp_path):
    async def exercise():
        class MixedSource(Source):
            async def floor_page(self, key):
                self.calls.append(("floor", key))
                return response(ask(key, "cheap", price="1"))

        source = MixedSource()
        source.pages[(B, None)] = response(ask(B, "list"), next_cursor="16")
        with ListingStore(tmp_path / "listings.sqlite3") as store:
            await scan_catalog(source, store, page_budget=1, cheap_sample=True, clock=lambda: 1000)
            report = await scan_catalog(
                source, store, page_budget=2, cheap_sample=True, clock=lambda: 1030
            )
            assert len(report["calls"]) == 2
            assert report["calls"][0]["side"] == "ask_floor"
            assert source.calls[-2:] == [("floor", B), (A, None)]
            assert store.db.execute(
                "SELECT cursor FROM market_collections WHERE id=?", (B,)
            ).fetchone() == ("16",)

    asyncio.run(exercise())


def test_market_head_reserves_one_slot_and_deduplicates_on_resume(tmp_path):
    async def exercise():
        class WatchSource(Source):
            async def market_head(self):
                self.calls.append("watch")
                return response(ask(B, "watch-lot")).snapshot

        source = WatchSource()
        with ListingStore(tmp_path / "listings.sqlite3") as store:
            first = await scan_catalog(
                source, store, page_budget=4, market_watch=True, clock=lambda: 1000
            )
            assert first["market_head_changes"] == 1
            assert [call["side"] for call in first["calls"]] == [
                "catalog",
                "market_head",
                "ask",
                "ask",
            ]
            within = await scan_catalog(
                source, store, page_budget=4, market_watch=True, clock=lambda: 1030
            )
            assert not within["calls"]
            after = await scan_catalog(
                source, store, page_budget=4, market_watch=True, clock=lambda: 1060
            )
            assert after["market_head_changes"] == 0 and after["unchanged_listings"] == 1

    asyncio.run(exercise())


def test_watch_prioritizes_selected_collections_but_records_all(tmp_path):
    async def exercise():
        class WatchSource(Source):
            async def market_head(self):
                cheaper = replace(ask(B, "cheaper", price="1"), market_floor=Decimal("2"))
                allowed = replace(ask(A, "allowed", price="2"), market_floor=Decimal("2"))
                return response(cheaper, allowed).snapshot

        class Selected:
            checks = []

            @staticmethod
            def filters(quote):
                return quote.collection_id == A

            async def page(self, collection, quotes, commission, *, sample):
                if sample == "market_head":
                    self.checks.append((collection, len(quotes)))
                return ""

            async def backfill(self, store):
                return ""

        screen = Selected()
        with ListingStore(tmp_path / "market.sqlite") as store:
            report = await scan_catalog(
                WatchSource(),
                store,
                page_budget=4,
                market_watch=True,
                screen=screen,
                clock=lambda: 1000,
            )
            assert report["market_head_changes"] == 2
            assert screen.checks == [(A, 1)]

    asyncio.run(exercise())


def test_priority_price_drop_survives_restart_and_leaves_rotation_capacity(tmp_path):
    listing = str(UUID(int=42))
    quote = replace(
        ask(B, listing, price="9", observed=1000),
        self_owned=False,
        unlocked=True,
        single_gift=True,
        fiat_in_progress=False,
    )
    dropped = replace(quote, price=Decimal("8"), observed_at=1010)

    class Fetch(Source):
        async def detail(self, collection, native):
            self.calls.append(("detail", collection, native))
            fresh = replace(dropped, observed_at=1030)
            return response(fresh).snapshot

    class Screen:
        seen = set()
        filters = None
        checked = []

        async def page(self, collection, quotes, commission, *, sample):
            if sample == "ask_priority":
                self.checked.extend(quotes)
            return ""

        async def backfill(self, store):
            return ""

    async def exercise():
        path = tmp_path / "priority.sqlite3"
        source = Fetch()
        with ListingStore(path) as store:
            store.refresh((collection(A, 5), collection(B, 10)), 1000)
            store.record(B, None, response(quote), 1000)
            report = store.record_floor(B, response(dropped), 1010)
            assert report["price_drop"] == 1
        screen = Screen()
        with ListingStore(path) as store:
            report = await scan_catalog(
                source, store, page_budget=2, clock=lambda: 1030, screen=screen, priority_watch=True
            )
            assert source.calls == [("detail", B, listing), (A, None)]
            assert screen.checked == [replace(dropped, observed_at=1030)]
            assert report["priority_checked"] == 1 and report["priority_pending"] == 0
            await scan_catalog(
                source, store, page_budget=2, clock=lambda: 1060, screen=screen, priority_watch=True
            )
            assert source.calls.count(("detail", B, listing)) == 1

    asyncio.run(exercise())


def test_priority_detail_does_not_clear_queue_when_screening_is_rate_limited(tmp_path):
    listing = str(UUID(int=42))
    quote = replace(
        ask(B, listing, price="8", observed=1000),
        self_owned=False,
        unlocked=True,
        single_gift=True,
        fiat_in_progress=False,
        market_floor=Decimal("8"),
        source_at=950,
    )

    class Fetch(Source):
        async def detail(self, collection, native):
            return response(replace(quote, observed_at=1030)).snapshot

    class Screen:
        seen = set()
        filters = None

        async def page(self, collection, quotes, commission, *, sample):
            assert sample == "ask_priority"
            return "rate_limited"

    async def exercise():
        with ListingStore(tmp_path / "priority.sqlite3") as store:
            store.refresh((collection(A, 5), collection(B, 10)), 1000)
            store.record(B, None, response(quote), 1000)
            report = await scan_catalog(
                Fetch(),
                store,
                page_budget=2,
                clock=lambda: 1030,
                screen=Screen(),
                priority_watch=True,
            )
            assert report["reason"] == "rate_limited"
            assert report["priority_pending"] == 1
            assert store.claim_priority(1090, set(), None) is None
            assert store.claim_priority(1120, set(), None)[0] == listing

    asyncio.run(exercise())


def test_fresh_same_model_discount_preserves_active_lease_and_revives_expired_job(tmp_path):
    listing = str(UUID(int=600))
    quote = replace(
        ask(A, listing, observed=1000),
        source_at=995,
        self_owned=False,
        unlocked=True,
        single_gift=True,
        fiat_in_progress=False,
    )
    with ListingStore(tmp_path / "priority.sqlite3") as store:
        store.refresh((collection(A, 5),), 1000)
        store.record(A, None, response(quote), 1000)
        assert store.queue_discount_review(quote, 1000)
        assert store.claim_priority(1000, set(), None).listing == listing
    with ListingStore(tmp_path / "priority.sqlite3") as store:
        assert not store.queue_discount_review(replace(quote, observed_at=1030), 1030)
        assert store.claim_priority(1030, set(), None) is None
        fresh = replace(quote, observed_at=1600, source_at=1599)
        assert store.queue_discount_review(fresh, 1600)
        claim = store.claim_priority(1600, set(), None)
        assert (claim.listing, claim.observed) == (listing, 1600)
