from dataclasses import replace
from decimal import Decimal

from craft_hunter import market_history
from craft_hunter.flipping_market_screen import MarketScreen
from craft_hunter.market_history import SaleStore
from craft_hunter.markets import Quote
from craft_hunter.portals_catalog import Collection, ListingStore

NOW = 100_000_000.0
COL = "collection"
ASK = "b44c5b8c-430c-4cd8-9be0-ae8d58618478"
OTHER = "41551592-e0b9-4f4c-80a3-9ec7966900a9"
TRAITS = (("model", "A"), ("backdrop", "Black"), ("symbol", "B"))


def test_watchlist_waits_for_new_relevant_receipt_and_survives_restart(tmp_path, monkeypatch):
    ask = Quote(
        "portals",
        COL,
        "ask",
        Decimal(7),
        "GRAM",
        NOW,
        native_id=ASK,
        attributes=TRAITS,
        status="active",
        self_owned=False,
        unlocked=True,
        single_gift=True,
        fiat_in_progress=False,
    )
    sale = replace(
        ask,
        side="trade",
        status="completed",
        source_at=NOW - 90,
        observed_at=NOW + 3,
        native_id=OTHER,
        unit_price_verified=True,
        event_id="new",
    )
    sales_path, listing_path = tmp_path / "sales.sqlite3", tmp_path / "listings.sqlite3"
    with SaleStore(sales_path) as sales, ListingStore(listing_path) as listings:
        listings.refresh((Collection(COL, "Test", None, False),), NOW)
        listings.record_priority_detail(ask)
        monkeypatch.setattr(market_history, "time", lambda: NOW - 1)
        sales.record("portals", COL, (replace(sale, event_id="known"),), cursor=None)
        sales.retain_watch_review(ask, NOW, watching=True)
        monkeypatch.setattr(market_history, "time", lambda: NOW + 3)
        sales.record(
            "portals",
            COL,
            (
                replace(sale, event_id="unrelated", attributes=(("model", "Different"),)),
                replace(sale, event_id="ambiguous", unit_price_verified=False),
                replace(sale, event_id="known", observed_at=NOW - 1),
                replace(sale, event_id="self", native_id=ASK),
            ),
            cursor=None,
        )
        MarketScreen(
            None, sales, listing_store=listings, watchlist_enabled=True
        ).queue_watch_reviews(NOW + 4)
        assert listings.claim_priority(NOW + 4, set(), None) is None
        # The trade was first received ambiguously; verification happens after watching starts.
        sales.record("portals", COL, (replace(sale, event_id="ambiguous"),), cursor=None)

    with SaleStore(sales_path) as sales, ListingStore(listing_path) as listings:
        MarketScreen(None, sales, listing_store=listings).queue_watch_reviews(NOW + 5)
        assert listings.claim_priority(NOW + 5, set(), None) is None
        screen = MarketScreen(None, sales, listing_store=listings, watchlist_enabled=True)
        screen.queue_watch_reviews(NOW + 6)
        assert listings.claim_priority(NOW + 6, set(), None) is None
        assert listings.pending_priorities(NOW + 6) == 0
        assert listings.pending_priorities(NOW + 6, allow_watchlist=True) == 1
        claim = listings.claim_priority(NOW + 6, set(), None, allow_watchlist=True)
        assert claim.listing == ASK
        assert claim.event_at is None
        listings.finish_priority(ASK, NOW + 6)
        screen.queue_watch_reviews(NOW + 9)
        assert listings.claim_priority(NOW + 9, set(), None, allow_watchlist=True) is None

        sales.retain_watch_review(ask, NOW + 10, watching=False)
        monkeypatch.setattr(market_history, "time", lambda: NOW + 11)
        sales.record(
            "portals", COL, (replace(sale, event_id="later", observed_at=NOW + 11),), cursor=None
        )
        screen.queue_watch_reviews(NOW + 12)
        assert listings.claim_priority(NOW + 12, set(), None, allow_watchlist=True) is None
