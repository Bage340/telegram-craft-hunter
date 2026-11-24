import asyncio
import time
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

from craft_hunter import flipping_cards
from craft_hunter.flipping_alerts import OpportunityPublisher
from craft_hunter.flipping_market_screen import MarketScreen
from craft_hunter.flipping_valuation import assess, make_policy
from craft_hunter.market_history import SaleWindow
from craft_hunter.markets import FeeSchedule, MarketSnapshot, Quote
from craft_hunter.portals_listing import PORTALS_SHARE_SOURCE, portals_share_url
from craft_hunter.purchase import Audience, PortalsPurchase, PurchaseCoordinator

COL, LISTING, BID = (str(UUID(int=i)) for i in (701, 702, 703))


def test_positive_fixture_delivers_one_signed_route_and_refuses_changed_bid(tmp_path, monkeypatch):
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

        async def send_photo(self, caption, photo, markup, key):
            self.cards.append((caption, photo, markup))
            return SimpleNamespace(status="sent", message_id=55)

    class Source:
        active = True

        async def detail(self, collection, listing):
            return MarketSnapshot("portals", "ok", (ask,))

        async def fees(self, collection):
            return MarketSnapshot("portals", "ok", fees=FeeSchedule(seller_rate=Decimal("0.02")))

        async def balance(self):
            return SimpleNamespace(
                reason="", currency="GRAM", available=Decimal(30), frozen=Decimal(0)
            )

        async def zero_commission(self, collection):
            return False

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
    assessment = assess(ask, (bid,), Decimal("0.02"), windows, make_policy(), now=now)
    source = Source()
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
            assert len(router.cards) == 1
            assert screen.counts["cards_sent"] == 1
            caption, photo, markup = router.cards[0]
            assert "T1 · заявка" in caption and "мед. 18" in caption
            assert photo == b"image-fixture"
            buy, link = markup["inline_keyboard"][0]
            assert link["url"] == ask.exact_url
            key = buy["callback_data"].split(":")[-1]
            audience = Audience(11, 22, -33, 44, 55)
            preview = await p.preview(key, audience, now=now)
            assert preview.nonce
            source.active = False
            assert await p.confirm(key, preview.nonce, audience, now=now) == "bid_unavailable"
            assert p.ledger() == (0, 0)

    asyncio.run(exercise())
