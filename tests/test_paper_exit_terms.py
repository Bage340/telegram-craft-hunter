import asyncio
from dataclasses import replace
from decimal import Decimal
from time import time
from uuid import UUID

from craft_hunter.markets import FeeSchedule, MarketSnapshot, Quote
from craft_hunter.purchase import ExitTerms, PortalsPurchase

COL, ASK, BID = (str(UUID(int=i)) for i in (100, 200, 300))
D = Decimal


def test_offer_terms_cannot_pass_stale_or_changed_bid():
    now = time()
    ask = Quote(
        "portals",
        COL,
        "ask",
        D("10"),
        "GRAM",
        now,
        native_id=ASK,
        self_owned=False,
        unlocked=True,
        single_gift=True,
        fiat_in_progress=False,
    )
    bid = Quote(
        "portals",
        COL,
        "bid",
        D("20"),
        "GRAM",
        now,
        native_id=BID,
        self_owned=False,
        scope="broad",
        expiry_known=True,
        raw_attributes="{}",
    )

    class Source:
        current = bid

        async def zero_commission(self, collection):
            return False

        async def scoped_offers(self, collection, scope, *, limit):
            return MarketSnapshot("portals", "ok", (self.current,))

    source = Source()
    adapter = PortalsPurchase(source)
    terms = ExitTerms.for_bid(ask, bid, D("0.02"))
    fees = FeeSchedule(seller_rate=D("0.02"))
    assert asyncio.run(adapter.check_exit(ask, fees, terms, now=now)).reason == ""
    source.current = replace(bid, depth=0)
    assert (
        asyncio.run(adapter.check_exit(ask, fees, terms, now=now)).reason == "bid_changed_or_stale"
    )
    source.current = replace(bid, price=D("21"))
    assert (
        asyncio.run(adapter.check_exit(ask, fees, terms, now=now)).reason == "bid_changed_or_stale"
    )
    assert (
        asyncio.run(adapter.check_exit(ask, fees, terms, now=now + 31)).reason
        == "bid_changed_or_stale"
    )


def test_resale_rejects_target_above_a_cheaper_visible_competitor():
    now = time()
    ask = Quote(
        "portals",
        COL,
        "ask",
        D("10"),
        "GRAM",
        now,
        native_id=ASK,
        self_owned=False,
        unlocked=True,
        single_gift=True,
        fiat_in_progress=False,
        attributes=(("model", "A"), ("backdrop", "Black"), ("symbol", "B")),
    )
    high = replace(ask, native_id=str(UUID(int=204)), price=D("20"))
    low = replace(ask, native_id=str(UUID(int=205)), price=D("13"), unlocked=None)

    class Source:
        async def zero_commission(self, collection):
            return False

        async def scoped_asks(self, collection, traits):
            assert traits == {"models": "A", "backdrops": "Black", "symbols": "B"}
            return MarketSnapshot("portals", "ok", (ask, high, low))

    sale = ExitTerms.for_resale(ask, D("14"), D(".02"))
    check = asyncio.run(
        PortalsPurchase(Source()).check_exit(ask, FeeSchedule(seller_rate=D(".02")), sale, now=now)
    )
    assert check.reason == "resale_exit_above_competition"
