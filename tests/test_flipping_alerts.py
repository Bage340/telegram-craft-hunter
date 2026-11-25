import asyncio
import time
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest

from craft_hunter import flipping_cards
from craft_hunter.flipping_alerts import OpportunityPublisher
from craft_hunter.flipping_market_screen import MarketScreen
from craft_hunter.flipping_valuation import assess, make_policy
from craft_hunter.market_comparisons import ComparisonIndex
from craft_hunter.market_history import DAY, SaleWindow
from craft_hunter.markets import FeeSchedule, MarketSnapshot, Quote
from craft_hunter.portals_listing import PORTALS_SHARE_SOURCE, portals_share_url
from craft_hunter.purchase import Audience, PortalsPurchase, PurchaseCoordinator
from craft_hunter.resale_market import Competition

COL, LISTING, BID = (str(UUID(int=i)) for i in (701, 702, 703))


@pytest.mark.parametrize("strategy", ("BID", "TRADE"))
def test_positive_fixture_delivers_one_signed_route_and_rechecks_exit(
    tmp_path, monkeypatch, strategy
):
    class Router:
        owner_user_id, bot_user_id, chat_id = 11, 22, -33

        def __init__(self, store):
            self.store = SimpleNamespace(db=store.db)
            store.db.execute(
                "CREATE TABLE forum_notifications(chat_id, dedupe_key, thread_id, purpose,"
                " status, message_id)"
            )
            self.cards = []

        def flipping_thread(self):
            return 44

        async def send_photo(self, caption, photo, markup, key, *, guard=None):
            assert guard and await asyncio.to_thread(guard)
            self.store.db.execute(
                "INSERT INTO forum_notifications VALUES(?, ?, 44, 'flipping', 'sent', 55)",
                (self.chat_id, key),
            )
            self.cards.append((caption, photo, markup))
            return SimpleNamespace(status="sent", message_id=55)

    class Source:
        active = True
        floor = Decimal("19.123456789012345678901")
        wallet_reads = 0
        wallet_available = Decimal(0)

        async def detail(self, collection, listing):
            return MarketSnapshot("portals", "ok", (ask,))

        async def fees(self, collection):
            return MarketSnapshot("portals", "ok", fees=FeeSchedule(seller_rate=Decimal("0.02")))

        async def balance(self):
            self.wallet_reads += 1
            return SimpleNamespace(
                reason="", currency="GRAM", available=self.wallet_available, frozen=Decimal(0)
            )

        async def zero_commission(self, collection):
            return False

        async def scoped_asks(self, collection, filters):
            competitor = replace(ask, native_id=str(UUID(int=704)), price=self.floor)
            return MarketSnapshot("portals", "ok", (ask, competitor))

        async def scoped_offers(self, collection, scope, *, limit):
            if self.active:
                return MarketSnapshot("portals", "ok", (bid,))
            return MarketSnapshot("portals", "empty")

    now = time.time()
    ask = Quote(
        "portals",
        COL,
        "ask",
        Decimal(10),
        "GRAM",
        now,
        source="contract",
        native_id=LISTING,
        self_owned=False,
        unlocked=True,
        single_gift=True,
        fiat_in_progress=False,
        gift_number=8621,
        attributes=(("model", "A"), ("backdrop", "Black"), ("symbol", "B")),
        exact_url=portals_share_url(LISTING),
        exact_url_source=PORTALS_SHARE_SOURCE,
    )
    bid = Quote(
        "portals",
        COL,
        "bid",
        Decimal(20),
        "GRAM",
        now,
        native_id=BID,
        self_owned=False,
        scope="broad",
        raw_attributes="{}",
        expiry_known=True,
    )
    windows = (SaleWindow(7, "PARTIAL", 10, 10, Decimal(18), Decimal(18), exact=10),)
    source = Source()
    if strategy == "TRADE":
        ask = replace(ask, gift_name="Подарок" * 10, telegram_reference="Gift-8621")
        windows = tuple(
            SaleWindow(
                days,
                "COVERED_REPLAY",
                12,
                12,
                Decimal(22),
                Decimal(21),
                source.floor,
                exact=12,
                distinct_exact=12,
                linked_sales=4,
                median_listed_seconds=3600,
                listed_low_seconds=1200,
                listed_high_seconds=7200,
            )
            for days in (7, 14, 30)
        )
        assessment = assess(
            ask,
            (),
            Decimal("0.02"),
            windows,
            make_policy(),
            now=now,
            competition=Competition(source.floor, 1, now + 20),
        )
    else:
        assessment = assess(ask, (bid,), Decimal("0.02"), windows, make_policy(), now=now)
    monkeypatch.setattr(flipping_cards, "verified_photo", lambda quote: b"image-fixture")

    async def exercise():
        with PurchaseCoordinator(
            tmp_path / "paper.sqlite", {"portals": PortalsPurchase(source)}
        ) as p:
            p.configure_limit("GRAM", Decimal(20), Decimal(40))
            router = Router(p)
            screen = MarketScreen(source, None)
            await OpportunityPublisher(router, p, None).send(screen, assessment)
            await OpportunityPublisher(router, p, None).send(screen, assessment)
            assert len(router.cards) == 1 and source.wallet_reads == 0
            assert screen.counts["cards_sent"] == 1
            caption, photo, markup = router.cards[0]
            assert "14д" not in caption
            if strategy == "TRADE":
                assert "T1 · MARKET FLIP" in caption
                assert "Резерв" in caption and "Q1–Q3" in caption
                assert "7д: 12 продаж · ср. 22 GRAM · мед. 21" in caption
                assert "30д: 12 продаж · ср. 22 GRAM · мед. 21" in caption
            else:
                assert "T1 · INSTANT BID" in caption
                assert "7д (част.): 10 продаж · ср. 18 GRAM · мед. 18" in caption
                assert "30д: нет данных" in caption
            assert photo == b"image-fixture"
            buy, link = markup["inline_keyboard"][0]
            assert link["url"] == ask.exact_url
            key = buy["callback_data"].split(":")[-1]
            audience = Audience(11, 22, -33, 44, 55)
            unavailable = await p.preview(key, audience, now=now)
            assert unavailable.reason == "insufficient_balance" and not unavailable.nonce
            source.wallet_available = Decimal(30)
            preview = await p.preview(key, audience, now=now)
            assert preview.nonce
            if strategy == "TRADE":
                floor = source.floor
                source.floor = Decimal("9")
                assert await p.confirm(key, preview.nonce, audience, now=now) == (
                    "resale_exit_above_competition"
                )
                assert p.ledger() == (0, 0)
                source.floor = floor
                preview = await p.preview(key, audience, now=now)
                assert await p.confirm(key, preview.nonce, audience, now=now) == "PAPER"
                assert p.ledger() == (1, 0)
                assert await p.confirm(key, preview.nonce, audience, now=now) == "rejected"
                assert p.ledger() == (1, 0)
            else:
                source.active = False
                assert await p.confirm(key, preview.nonce, audience, now=now) == "bid_unavailable"
                assert p.ledger() == (0, 0)

    asyncio.run(exercise())


def test_cancelled_send_is_never_dispatched_and_can_be_retried(tmp_path, monkeypatch):
    import threading

    from craft_hunter.dedicated_bot import BotIdentity, DedicatedBotTransport
    from craft_hunter.forum import ForumRouter
    from craft_hunter.storage import Store

    cancellation = threading.Event()
    requests = []

    def request(method, parameters):
        requests.append(method)
        return {
            "ok": True,
            "result": {
                "message_id": 52,
                "chat": {"id": -33},
                "message_thread_id": 44,
                "photo": [{}],
            },
        }

    async def exercise():
        with Store(tmp_path / "forum") as store:
            transport = DedicatedBotTransport(
                BotIdentity("Craft_Hunter_bot", "22:" + "x" * 35, 11, -33), store
            )
            transport.verified = True
            monkeypatch.setattr(transport, "_request", request)
            router = ForumRouter(
                store, transport, approved_chat_id=-33, owner_user_id=11, bot_user_id=22
            )
            with store.db:
                store.db.execute(
                    "INSERT INTO forum_topics VALUES(-33,44,'flipping',0,'ready',NULL)"
                )

            async def stop_at_destination():
                cancellation.set()

            monkeypatch.setattr(router, "verify_destination", stop_at_destination)

            def guard():
                return not cancellation.is_set()

            outcome = await router.send_photo("test", b"photo", {}, "paper-key", guard=guard)
            assert outcome.status == "paused" and not requests
            assert store.db.execute("SELECT count(*) FROM forum_notifications").fetchone()[0] == 0

            async def do_nothing():
                return None

            monkeypatch.setattr(router, "verify_destination", do_nothing)
            original = transport._guarded_request

            def stop_before_request(method, parameters, check):
                cancellation.set()
                return original(method, parameters, check)

            cancellation.clear()
            monkeypatch.setattr(transport, "_guarded_request", stop_before_request)
            outcome = await router.send_photo("test", b"photo", {}, "paper-key", guard=guard)
            assert outcome.status == "paused" and not requests
            assert store.db.execute("SELECT count(*) FROM forum_notifications").fetchone()[0] == 0

            cancellation.clear()
            transport.last_request_at = 0
            monkeypatch.setattr(transport, "_guarded_request", original)
            outcome = await router.send_photo("test", b"photo", {}, "paper-key", guard=guard)
            assert outcome.status == "sent" and requests == ["sendPhoto"]

    asyncio.run(exercise())


def test_trait_labels_follow_meaning_and_preserve_reported_rarity():
    ask = Quote(
        "portals",
        COL,
        "ask",
        Decimal(10),
        "GRAM",
        100.0,
        attributes=(("symbol", "Bat"), ("model", "Mask"), ("backdrop", "Black")),
        raw_attributes=(
            '[{"type":"symbol","value":"Bat","rarity_per_mille":0.4},'
            '{"type":"model","value":"Mask","rarity_per_mille":2},'
            '{"type":"backdrop","value":"Black","rarity_per_mille":1}]'
        ),
    )
    text, _ = flipping_cards.card(ask, (), "key", now=100)
    assert "Mask (0.2%) / Black (0.1%) / Bat (0.04%)" in text


def test_trade_caption_labels_exact_comparisons_and_honors_utf16_budget():
    from craft_hunter.flipping_alerts import CardValuation
    from craft_hunter.purchase import ExitTerms, cashflow
    from craft_hunter.resale_evidence import ResaleEvidence

    price = Decimal("10.123456789012345678")
    exit_price = Decimal("17.123456789012345678")
    fee = Decimal("0.342469135780246913")
    reserve = Decimal("0.732469135780246913")
    ask = Quote(
        "portals",
        COL,
        "ask",
        price,
        "GRAM",
        100.0,
        native_id=LISTING,
        gift_name="🟢" * 60,
        gift_number=9722,
        attributes=(("model", "🟢" * 30), ("backdrop", "🟢" * 30), ("symbol", "🟢" * 30)),
        exact_url=portals_share_url(LISTING),
        exact_url_source=PORTALS_SHARE_SOURCE,
    )
    comparisons = tuple(
        SimpleNamespace(
            level=level,
            days=days,
            sales=37,
            gifts=13,
            mean=exit_price,
            median=exit_price,
            conservative=exit_price,
            median_low=price,
            median_high=exit_price,
        )
        for level in ("A", "B")
        for days in (7, 14, 30)
    )
    flow = cashflow(price, exit_price, Decimal(0), fee, reserve)
    valuation = CardValuation(
        ExitTerms.for_resale(ask, exit_price, Decimal("0.02"), reserve=reserve),
        fee,
        "T2",
        ("N-A", "MONOCHROME"),
        forecast=ResaleEvidence(
            "ROBUST_SAMPLE",
            sample=13,
            linked_sales=5,
            median_seconds=67,
            low_seconds=54,
            high_seconds=84,
            risk_reserve=reserve,
        ),
        confidence="Сильная частичная выборка",
        competition_count=11,
    )
    text, markup = flipping_cards.card(
        ask,
        (),
        "key",
        now=100,
        economics=flow,
        valuation=valuation,
        comparisons=comparisons,
    )
    assert len(text.encode("utf-16-le")) <= 2048
    assert "MARKET FLIP" in text and "A · точные" in text
    assert "7д · 37 продаж / 13 нез." in text
    assert "30д · 37 продаж / 13 нез." in text
    assert "14д" not in text
    assert "комиссия" in text and "Резерв" in text and "ROI" in text and "UTC" in text
    assert "B ·" not in text
    assert markup["inline_keyboard"][0][1]["url"] == ask.exact_url


def test_exact_card_averages_sales_while_valuation_keeps_independent_gift_prices():
    now = 50 * DAY
    traits = {"model": "A", "backdrop": "Black", "symbol": "B"}
    ask = Quote(
        "portals",
        COL,
        "ask",
        Decimal(10),
        "GRAM",
        now,
        gift_number=8621,
        attributes=tuple(traits.items()),
    )
    rows = (
        (now - DAY, Decimal(4), traits, "NATIVE_ID", 8731, "first-gift"),
        (now - 4 * DAY, Decimal(10), traits, "NATIVE_ID", 8731, "first-gift"),
        (now - 18 * DAY, Decimal(22), traits, "NATIVE_ID", 8327, "second-gift"),
    )
    comparisons = ComparisonIndex(rows, now=now).profile(ask)

    caption, _ = flipping_cards.card(ask, (), "key", now=now, comparisons=comparisons)

    assert "7д · 2 продаж / 1 нез. · ср. 7 GRAM · мед. 4" in caption
    assert "30д · 3 продаж / 2 нез. · ср. 12 GRAM · мед. 13" in caption
    assert "14д" not in caption
    exact = {row.days: row for row in comparisons if row.level == "A"}
    assert (exact[7].mean, exact[14].sales, exact[30].mean) == (Decimal(4), 2, Decimal(13))
