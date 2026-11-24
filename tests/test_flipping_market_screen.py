import asyncio
from dataclasses import replace
from decimal import Decimal
from time import perf_counter
from types import SimpleNamespace
from uuid import UUID

import pytest

from craft_hunter import flipping_market_screen
from craft_hunter.flipping_market_screen import MarketScreen
from craft_hunter.flipping_sources import Page
from craft_hunter.market_history import SaleStore, _window
from craft_hunter.markets import FeeSchedule, MarketSnapshot, Quote
from craft_hunter.resale_evidence import estimate_resale

COL, ASK, BID = (str(UUID(int=i)) for i in (100, 200, 300))
TRAITS = (("model", "A"), ("backdrop", "Black"), ("symbol", "B"))
NOW = 100_000_000.0


@pytest.fixture(autouse=True)
def fixed_screen_clock(monkeypatch):
    monkeypatch.setattr(
        flipping_market_screen, "time", SimpleNamespace(time=lambda: NOW, perf_counter=perf_counter)
    )


class Source:
    async def history_page(self, collection, cursor):
        return await self.page(collection, "trade", cursor, period="one_month")

    def __init__(self):
        self.calls = []

    async def fees(self, collection):
        self.calls.append("config")
        return MarketSnapshot("portals", "ok", fees=FeeSchedule(seller_rate=Decimal("0.02")))

    async def page(self, collection, side, cursor, *, period):
        self.calls.append((side, cursor, period))
        sale = Quote(
            "portals",
            collection,
            "trade",
            Decimal("20"),
            "GRAM",
            NOW,
            source_at=NOW - 600,
            status="completed",
            attributes=TRAITS,
            native_id=ASK,
            unit_price_verified=True,
            gift_number=6289,
        )
        return Page(MarketSnapshot("portals", "ok", (sale,), rows=20), "20", False)

    async def scoped_offers(self, collection, scope, *, limit):
        self.calls.append(scope)
        bid = Quote(
            "portals",
            collection,
            "bid",
            Decimal("8"),
            "GRAM",
            NOW,
            native_id=BID,
            self_owned=False,
            scope=scope,
            expiry_known=True,
            raw_attributes="{}",
        )
        return MarketSnapshot(
            "portals", "ok" if scope == "broad" else "empty", (bid,) if scope == "broad" else ()
        )


def test_enrich_many_asks_with_one_book_and_checkpoint(tmp_path):
    async def exercise():
        source = Source()
        ask = Quote(
            "portals",
            COL,
            "ask",
            Decimal("10"),
            "GRAM",
            NOW,
            source="contract",
            native_id=ASK,
            self_owned=False,
            unlocked=True,
            single_gift=True,
            fiat_in_progress=False,
            attributes=TRAITS,
            gift_number=6299,
        )
        path = tmp_path / "sales.sqlite3"
        with SaleStore(path) as sales:
            screen = MarketScreen(source, sales)
            await screen.page(COL, (ask, replace(ask, native_id=str(UUID(int=201)))), False)
            summary = screen.summary()
            assert summary["assessed"] == 2
            assert summary["bid"]["valued"] == 2
            assert summary["bid"]["positive"] == 0
            assert summary["history_new"] == 1
        with SaleStore(path) as sales:
            assert sales.cursor("portals", COL) == "20"
            assert sales.windows(ask, now=NOW, sampled=True)[0].count == 1
        assert source.calls == ["config", ("trade", None, "one_month"), "broad", "trait"]

    asyncio.run(exercise())


def test_sales_backfill_is_independent_of_listing_pagination_and_resumes(tmp_path):
    async def exercise():
        path = tmp_path / "sales.sqlite3"
        source = Source()
        with SaleStore(path) as sales:
            await MarketScreen(source, sales)._history(COL)
        with SaleStore(path) as sales:
            await MarketScreen(source, sales)._history(COL)
        assert source.calls == [("trade", None, "one_month"), ("trade", "20", "one_month")]

    asyncio.run(exercise())


def test_terminal_history_cannot_invent_coverage_before_oldest_sale(tmp_path):
    async def exercise():
        class ShortHistory(Source):
            async def page(self, collection, side, cursor, *, period):
                page = await super().page(collection, side, cursor, period=period)
                quote = replace(page.snapshot.quotes[0], source_at=NOW - 8 * 86400)
                return Page(replace(page.snapshot, quotes=(quote,), rows=1), None, True)

        with SaleStore(tmp_path / "sales.sqlite3") as sales:
            await MarketScreen(ShortHistory(), sales)._history(COL)
            oldest, newest = sales.coverage("portals", COL, verified=True)
            assert oldest == NOW - 8 * 86400
            assert newest >= NOW
            assert sales.cursor("portals", COL) is None

    asyncio.run(exercise())


def test_sell_through_link_requires_ask_seen_before_sale_at_same_price(tmp_path):
    ask = Quote(
        "portals",
        COL,
        "ask",
        Decimal("20"),
        "GRAM",
        NOW,
        attributes=TRAITS,
        native_id=ASK,
        gift_number=6289,
    )
    sale = replace(
        ask, side="trade", status="completed", source_at=NOW - 5, unit_price_verified=True
    )
    with SaleStore(tmp_path / "sales.sqlite3") as sales:
        sales.record("portals", COL, (sale,), cursor=None)
        assert (
            sales.windows(
                ask, now=NOW, sampled=True, listings={ASK: (Decimal("20"), NOW - 60, NOW - 10)}
            )[0].linked_sales
            == 1
        )
        assert (
            sales.windows(
                ask, now=NOW, sampled=True, listings={ASK: (Decimal("20"), NOW - 60, NOW - 3)}
            )[0].linked_sales
            == 0
        )
        assert (
            sales.windows(
                ask, now=NOW, sampled=True, listings={ASK: (Decimal("21"), NOW - 60, NOW - 10)}
            )[0].linked_sales
            == 0
        )


def test_repeat_sales_keep_number_history_without_inflating_independent_support(tmp_path):
    ask = Quote(
        "portals",
        COL,
        "ask",
        Decimal("10"),
        "GRAM",
        NOW,
        attributes=TRAITS,
        native_id=ASK,
        gift_number=6289,
    )
    first = replace(
        ask, side="trade", status="completed", source_at=NOW - 10, unit_price_verified=True
    )
    second = replace(first, source_at=NOW - 5, price=Decimal("12"))
    other = replace(first, native_id=BID, gift_number=4759, source_at=NOW - 3)
    with SaleStore(tmp_path / "sales.sqlite3") as store:
        assert store.record("portals", COL, (first, second, other), cursor=None) == 3
        window = store.windows(ask, now=NOW, sampled=True)[0]
        assert window.count == 3 and window.distinct_exact == 2
        assert window.exact_number_sales == 2 and window.exact_number_median == Decimal("11")


def test_clean_head_recovers_orphaned_history_cursor(tmp_path):
    rows = tuple(
        Quote(
            "portals",
            COL,
            "trade",
            Decimal(5),
            "GRAM",
            NOW,
            source_at=NOW - 100 - n,
            native_id=f"gift-{n}",
            status="completed",
            unit_price_verified=True,
        )
        for n in range(40)
    )

    class FreshHead:
        calls = []

        async def history_page(self, collection, cursor):
            self.calls.append(cursor)
            offset = int(cursor or 0)
            return Page(
                MarketSnapshot("portals", "ok", rows[offset : offset + 20], rows=20),
                str(offset + 16),
                False,
            )

    async def exercise():
        source = FreshHead()
        with SaleStore(tmp_path / "sales.sqlite3") as sales:
            sales.record("portals", COL, (), cursor="32", phase=(NOW - 400, False), chain={})
            screen = MarketScreen(source, sales)
            assert await screen._history(COL) == ""
            assert sales.cursor("portals", COL) == "16"
            assert sales.pending_portals_chains() == [(COL,)]
            assert await screen._history(COL, deep_only=True) == ""
            assert screen.counts["history_joined_pages"] == 1
            assert source.calls == [None, "16"]

    asyncio.run(exercise())


def test_resale_exit_quartile_uses_one_conservative_price_per_distinct_gift(tmp_path):
    ask = Quote(
        "portals",
        COL,
        "ask",
        Decimal("12"),
        "GRAM",
        NOW,
        attributes=TRAITS,
        native_id=ASK,
        gift_number=6289,
    )
    sale = replace(ask, side="trade", status="completed", unit_price_verified=True)
    low = [
        replace(sale, price=Decimal("10"), native_id=f"low-{i}", source_at=NOW - i - 1)
        for i in range(11)
    ]
    repeats = [
        replace(sale, price=Decimal("18"), native_id="same-expensive", source_at=NOW - i - 20)
        for i in range(41)
    ]
    with SaleStore(tmp_path / "sales.sqlite3") as store:
        store.record("portals", COL, (*low, *repeats), cursor=None)
        week = store.windows(ask, now=NOW, sampled=True)[0]
        assert week.count == 52 and week.distinct_exact == 12
        assert week.median == Decimal("18")
        assert week.conservative_exit == Decimal("10")


def test_resale_partial_support_requires_distinct_sale_days_and_price_linked_timings():
    day = 86400
    now = 100 * day
    exact = [(now - 4 * day, Decimal("12"), True, "NATIVE", str(n), None, False) for n in range(14)]
    repeats = [(now - n * day, Decimal("13"), True, "NATIVE", "0", 10, False) for n in range(1, 4)]
    cheap = [
        (now - n * day, Decimal("5"), True, "NATIVE", f"cheap-{n}", 10, False) for n in range(1, 5)
    ]
    week = _window(7, now, 30, None, exact + repeats, sampled=True)
    assert week.sale_days == 1 and week.newest_exact_at == now - 4 * day
    later = [
        (now - n * day, Decimal("12"), True, "NATIVE", f"later-{n}", None, False)
        for n in range(1, 4)
    ]
    week = _window(7, now, 30, None, exact + later + cheap, sampled=True)
    valuation = estimate_resale((week,), Decimal("6"), Decimal("0.02"), now=now)
    assert valuation.price == Decimal("12")
    assert valuation.linked_sales == 0 and not valuation.can_check_competition


def test_unanchored_head_never_refreshes_legacy_deep_coverage(tmp_path):
    ask = Quote("portals", COL, "ask", Decimal(7), "GRAM", NOW, native_id=ASK)
    rows = tuple(
        replace(
            ask,
            native_id=f"fresh-{i}",
            side="trade",
            source_at=NOW - (i + 1) * 90,
            status="completed",
            unit_price_verified=True,
        )
        for i in range(20)
    )

    class FreshHead:
        async def history_page(self, collection, cursor):
            assert cursor is None
            return Page(MarketSnapshot("portals", "ok", rows, rows=20), "16", False)

    async def exercise():
        with SaleStore(tmp_path / "sales.sqlite3") as sales:
            oldest, stale = NOW - 30 * 86400, NOW - 600
            sales.cover("portals", COL, oldest, NOW)
            sales.cover_history_chain("portals", COL, oldest, stale)
            sales.record(
                "portals",
                COL,
                (),
                cursor="32",
                phase=(stale, False),
                chain={
                    "head_at": stale,
                    "oldest": oldest,
                    "tail": ["old"] * 4,
                    "next_cursor": "32",
                },
            )
            await MarketScreen(FreshHead(), sales)._history(COL)
            assert sales.coverage("portals", COL) == (oldest, NOW)
            assert sales.coverage("portals", COL, verified=True)[0] > NOW - 3600
            assert sales.verified_sample("portals", now=NOW)["covered_collections"]["7"] == 0
            assert len(sales.portals_chain(COL)["head_keys"]) == 4
            assert sales.cursor("portals", COL) == "16"

    asyncio.run(exercise())


def test_focused_history_adds_matching_sales_without_changing_replay_cursor(tmp_path):
    from craft_hunter.flipping_sources import PortalsSource
    from craft_hunter.markets import HttpResponse, PortalsAdapter
    from craft_hunter.portals_catalog import ListingStore

    ask = Quote(
        "portals",
        COL,
        "ask",
        Decimal(7),
        "GRAM",
        NOW,
        source_at=NOW - 15,
        native_id=ASK,
        attributes=TRAITS,
        gift_number=4376,
        market_floor=Decimal(7),
        status="active",
        unlocked=True,
        self_owned=False,
        single_gift=True,
        fiat_in_progress=False,
    )
    matching = replace(
        ask,
        side="trade",
        status="completed",
        unit_price_verified=True,
        source_at=NOW - 300,
        native_id=BID,
        event_id="exact-1",
    )
    irrelevant = replace(matching, event_id="other", attributes=(("model", "B"),))
    calls = []

    async def scoped_history(collection, traits):
        calls.append((collection, traits))
        return MarketSnapshot("portals", "ok", (matching, irrelevant), rows=2)

    async def exercise():
        source = SimpleNamespace(scoped_history=scoped_history)
        with (
            SaleStore(tmp_path / "sales.sqlite3") as sales,
            ListingStore(tmp_path / "listings.sqlite3") as listings,
        ):
            sales.record("portals", COL, (), cursor="32")
            screen = MarketScreen(source, sales, listing_store=listings)
            screen._prioritize_history(ask, ())
            assert await screen._focused_history() == ""
            assert sales.cursor("portals", COL) == "32"
            assert sales.coverage("portals", COL, verified=True) is None
            assert screen.summary()["focused_history_new"] == 1
            assert sales.verified_sample("portals", now=NOW)["verified_sales_30d"] == 1
            second = MarketScreen(source, sales, listing_store=listings)
            second._prioritize_history(ask, ())
            assert await second._focused_history() == ""
            assert len(calls) == 1
            sales.cover_history_chain("portals", COL, NOW - 86400, NOW)
            sales.record("portals", COL, (matching,), cursor=None, focused=True)
            assert sales.coverage("portals", COL, verified=True) is not None
            later_discovered = replace(matching, event_id="missing", source_at=NOW - 500)
            assert sales.record("portals", COL, (later_discovered,), cursor=None, focused=True) == 1
            assert sales.coverage("portals", COL, verified=True) is None
            assert sales.cursor("portals", COL) is None
            assert sales.verified_sample("portals", now=NOW)["verified_sales_30d"] == 2
            traits = calls[0][1]
            assert sales.reserve_focused_read(COL, traits, NOW + 181) is False
            assert sales.reserve_focused_read(COL, {**traits, "symbols": "C"}, NOW + 181)

    asyncio.run(exercise())

    def get(url, *, params, headers):
        assert url.endswith("/market/actions/")
        assert params["action_types"] == "buy" and params["filter_by_models"] == "A"
        assert params["filter_by_backdrops"] == "Black" and params["filter_by_symbols"] == "B"
        return HttpResponse(200, {"actions": []})

    adapter = PortalsAdapter(get, partner_key="fixture")
    assert (
        PortalsSource(adapter)
        .scoped_history(COL, {"models": "A", "backdrops": "Black", "symbols": "B"})
        .status
        == "empty"
    )


def test_focused_history_continuation_needs_a_four_event_overlap():
    def quotes(start, stop):
        return tuple(
            Quote(
                "portals",
                COL,
                "trade",
                Decimal(7),
                "GRAM",
                NOW,
                source_at=NOW - 30 * n,
                native_id=str(UUID(int=n + 1)),
                status="completed",
                event_id=f"event-{n}",
                unit_price_verified=True,
            )
            for n in range(start, stop)
        )

    start = quotes(0, 20)
    page = MarketSnapshot("portals", "ok", start, rows=20)
    offset, tail, status = MarketScreen._focused_seam(page, start, 0, (), NOW)
    assert offset == 16 and status == "continue"
    follow = quotes(16, 28)
    page = MarketSnapshot("portals", "ok", follow, rows=12)
    assert MarketScreen._focused_seam(page, follow, offset, tail, NOW) == (0, (), "terminal")
    gap = quotes(20, 32)
    page = MarketSnapshot("portals", "ok", gap, rows=12)
    assert MarketScreen._focused_seam(page, gap, offset, tail, NOW) == (0, (), "overlap_lost")


def test_coverage_refresh_uses_independent_slot_before_certificate_expires(tmp_path):
    calls = []
    older = NOW - 8 * 86400
    sale = Quote(
        "portals",
        COL,
        "trade",
        Decimal(5),
        "GRAM",
        NOW,
        source_at=older,
        status="completed",
        native_id=ASK,
        event_id="sale-at-head",
        unit_price_verified=True,
    )

    async def history_page(collection, cursor):
        calls.append((collection, cursor))
        return Page(MarketSnapshot("portals", "ok", (sale,), rows=1), None, True)

    async def exercise():
        with SaleStore(tmp_path / "sales.sqlite3") as sales:
            sales.record(
                "portals",
                COL,
                (),
                cursor=None,
                phase=(NOW - 200, True),
                chain={
                    "tail": ["sale-at-head"],
                    "oldest": older,
                    "head_at": NOW - 200,
                    "next_cursor": None,
                    "head_keys": ["sale-at-head"],
                },
            )
            sales.cover_history_chain("portals", COL, older, NOW - 200)
            screen = MarketScreen(SimpleNamespace(history_page=history_page), sales)
            listings = SimpleNamespace(active_collection=lambda _: True)
            await screen.backfill(listings)
            assert calls == [(COL, None)]
            assert sales.coverage("portals", COL, verified=True) == (older, NOW)
            assert sales.cursor("portals", COL) is None
            assert screen.counts["coverage_refresh_proven"] == 1
            await MarketScreen(SimpleNamespace(history_page=history_page), sales).backfill(listings)
            assert len(calls) == 1

    asyncio.run(exercise())


@pytest.mark.parametrize("source_delay", (1, 3))
def test_head_certificate_accepts_sales_during_paced_read_but_not_future_sales(
    tmp_path, monkeypatch, source_delay
):
    ticks = [NOW]
    monkeypatch.setattr(
        flipping_market_screen,
        "time",
        SimpleNamespace(time=lambda: ticks[0], perf_counter=perf_counter),
    )

    async def history_page(collection, cursor):
        ticks[0] = NOW + 2
        rows = (
            Quote(
                "portals",
                COL,
                "trade",
                Decimal(5),
                "GRAM",
                NOW,
                source_at=NOW + source_delay,
                status="completed",
                native_id=BID,
                unit_price_verified=True,
            ),
            Quote(
                "portals",
                COL,
                "trade",
                Decimal(5),
                "GRAM",
                NOW,
                source_at=NOW - 8 * 86400,
                status="completed",
                native_id=ASK,
                unit_price_verified=True,
            ),
        )
        return Page(MarketSnapshot("portals", "ok", rows, rows=2), None, True)

    async def exercise():
        with SaleStore(tmp_path / "sales.sqlite3") as sales:
            await MarketScreen(SimpleNamespace(history_page=history_page), sales)._history(COL)
            expected = (NOW - 8 * 86400, NOW) if source_delay <= 2 else None
            assert sales.coverage("portals", COL, verified=True) == expected

    asyncio.run(exercise())


def test_exhausted_exact_scope_collects_nearby_traits_without_certifying_history(tmp_path):
    from craft_hunter.market_comparisons import ComparisonIndex

    ask = Quote(
        "portals",
        COL,
        "ask",
        Decimal(5),
        "GRAM",
        NOW,
        source_at=NOW - 15,
        native_id=ASK,
        single_gift=True,
        self_owned=False,
        unlocked=True,
        fiat_in_progress=False,
        market_floor=Decimal(5),
        attributes=TRAITS,
        gift_number=6259,
    )
    close = replace(
        ask,
        native_id=BID,
        side="trade",
        status="completed",
        source_at=NOW - 120,
        attributes=(("model", "A"), ("backdrop", "Black"), ("symbol", "other")),
        unit_price_verified=True,
    )
    unrelated = replace(
        close,
        native_id=ASK,
        attributes=(("model", "A"), ("backdrop", "White")),
    )

    async def history(collection, filters):
        assert collection == COL
        assert filters == {"models": "A", "backdrops": "Black"}
        return MarketSnapshot("portals", "ok", (close, unrelated), rows=2)

    async def exercise():
        with SaleStore(tmp_path / "sales.sqlite3") as sales:
            sales.record_focused_progress(
                COL,
                {"models": "A", "backdrops": "Black", "symbols": "B"},
                offset=0,
                tail=(),
                added=0,
                status="terminal",
            )
            screen = MarketScreen(SimpleNamespace(scoped_history=history), sales)
            screen.listing_store = object()
            screen._prioritize_history(ask, (), ComparisonIndex((), now=NOW).profile(ask))
            await screen._focused_history()
            assert sales.coverage("portals", COL, verified=True) is None
            assert len(sales.comparables(ask, now=NOW)) == 1
            assert screen.focused_records[0]["level"] == "B"

    asyncio.run(exercise())


def test_coverage_maintenance_leaves_next_slot_for_deep_scan(tmp_path):
    with SaleStore(tmp_path / "sales.sqlite3") as sales:
        sales.record(
            "portals", COL, (), cursor="16", chain={"head_keys": ["a"]}, phase=(NOW - 250, False)
        )
        sales.cover_history_chain("portals", COL, NOW - 8 * 86400, NOW - 250)
        sales.record_head_refresh_attempt("another-collection", NOW - 20)
        assert sales.due_coverage_refresh(NOW, has_backfill=True) == ()
        assert sales.due_coverage_refresh(NOW, has_backfill=False) == [(COL,)]
        sales.record_backfill_attempt(COL, NOW - 10)
        assert sales.due_coverage_refresh(NOW, has_backfill=True) == [(COL,)]
