import asyncio
from dataclasses import replace
from decimal import Decimal
from time import time
from uuid import UUID

from craft_hunter.flipping_market_screen import MarketScreen
from craft_hunter.flipping_sources import Page
from craft_hunter.market_history import SaleStore
from craft_hunter.markets import FeeSchedule, MarketSnapshot, Quote

COL, ASK, BID = (str(UUID(int=i)) for i in (100, 200, 300))
TRAITS = (("model", "A"), ("backdrop", "Black"), ("symbol", "B"))
NOW = time()


class Source:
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
