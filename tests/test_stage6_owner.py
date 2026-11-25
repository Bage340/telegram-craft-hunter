import asyncio
import time
from dataclasses import replace
from decimal import Decimal

import pytest
from test_bot_control import CHAT, IDENTITY, FakeTransport, command

from craft_hunter.bot_control import ControlPanel
from craft_hunter.flipping_sources import Page
from craft_hunter.flipping_worker import FlippingWorker
from craft_hunter.instance import InstanceLock
from craft_hunter.market_history import DAY, SaleStore
from craft_hunter.markets import FeeSchedule, MarketSnapshot, Quote
from craft_hunter.portals_catalog import Collection, ListingStore
from craft_hunter.portals_listing import PORTALS_LISTINGS
from craft_hunter.purchase import PurchaseCoordinator
from craft_hunter.storage import Store

LISTING = "11111111-2222-4333-8444-555555555555"
UNKNOWN = "22222222-2222-4333-8444-555555555555"


class OwnerToolsProbe:
    def __init__(self):
        self.commands = []

    async def execute(self, request):
        self.commands.append(request)
        return "Проверенный результат"


def test_owner_commands_share_authorization_identity_and_durable_claim(tmp_path):
    tools = OwnerToolsProbe()
    api = FakeTransport()
    with Store(tmp_path / "control.sqlite3") as store:
        panel = ControlPanel(store, api, IDENTITY)
        panel.owner_tools = tools
        forwarded = command(3, "/flip_candidates")
        forwarded["message"]["forward_origin"] = {}
        for update in (
            command(1, "/flip_candidates", user=999),
            command(2, "/flip_candidates", chat=CHAT, thread=100),
            forwarded,
            command(4, "/flip_candidates@OtherBot"),
        ):
            assert asyncio.run(panel.process_update(update)) == "ignored"
        assert not tools.commands
        update = command(5, "/flip_candidates@Craft_Hunter_bot")
        assert asyncio.run(panel.process_update(update)) == "sent"
        assert api.verified and api.calls[0][0] == "sendMessage"
        assert api.calls[0][1]["text"] == "Проверенный результат"
        assert len(tools.commands) == 1
    with Store(tmp_path / "control.sqlite3") as store:
        panel = ControlPanel(store, api, IDENTITY)
        panel.owner_tools = tools
        assert asyncio.run(panel.process_update(update)) == "duplicate"
    assert len(tools.commands) == len(api.calls) == 1


def test_failed_bot_identity_prevents_owner_command_and_replay(tmp_path):
    class Unverified(FakeTransport):
        async def verify_identity(self):
            raise OSError("credential details must stay local")

    tools = OwnerToolsProbe()
    api = Unverified()
    with Store(tmp_path / "control.sqlite3") as store:
        panel = ControlPanel(store, api, IDENTITY)
        panel.owner_tools = tools
        update = command(1, "/flip_watch " + LISTING)
        assert asyncio.run(panel.process_update(update)) == "uncertain"
        assert asyncio.run(panel.process_update(update)) == "duplicate"
    assert not tools.commands and not api.calls


@pytest.fixture
def owner(tmp_path):
    from craft_hunter.flipping_owner_tools import FlippingOwnerTools

    folder = tmp_path / "market"
    folder.mkdir()
    now = time.time()
    quote = Quote(
        "portals",
        "collection",
        "ask",
        Decimal("10"),
        "GRAM",
        observed_at=now - 1,
        source_at=now - 100,
        attributes=(("model", "Model A"), ("backdrop", "Blue"), ("symbol", "Sun")),
        native_id=LISTING,
        gift_number=258,
        gift_name="Gift",
        self_owned=False,
        single_gift=True,
        unlocked=True,
        fiat_in_progress=False,
    )
    with ListingStore(folder / "v15-listings.sqlite3") as listings:
        listings.refresh((Collection("collection", "Gift", None, False),), now)
        listings.record_priority_detail(quote)
    with Store(tmp_path / "control.sqlite3") as store:
        with PurchaseCoordinator(tmp_path / "paper.sqlite3") as purchase:
            worker = FlippingWorker(store, folder, purchase)
            worker.update(worker.settings()[0], "enabled")
            api = FakeTransport()
            tools = FlippingOwnerTools(worker)
            panel = ControlPanel(store, api, IDENTITY, owner_tools=tools, flipping=worker)
            yield panel, worker, api, quote


def send(panel, api, text, update_id=1):
    assert asyncio.run(panel.process_update(command(update_id, text))) == "sent"
    return api.calls[-1][1]["text"]


@pytest.mark.parametrize(
    "target",
    [
        "https://example.test/?listing=" + LISTING,
        PORTALS_LISTINGS + LISTING + "&other=1",
        PORTALS_LISTINGS + LISTING + "#fragment",
        PORTALS_LISTINGS + LISTING + " more",
    ],
)
def test_only_exact_share_url_and_known_uuid_can_reach_the_source(owner, monkeypatch, target):
    panel, _, api, _ = owner

    def unexpected(*args, **kwargs):
        pytest.fail("the market source must not be opened")

    monkeypatch.setattr("craft_hunter.flipping_owner_tools.sources", unexpected)
    assert "UUID" in send(panel, api, "/flip_recheck " + target)
    assert "каталоге" in send(panel, api, "/flip_recheck " + UNKNOWN, update_id=2)


@pytest.mark.parametrize("reason", ["stopped", "disabled", "locked", "cooldown"])
def test_recheck_respects_scanner_and_market_gates(owner, monkeypatch, reason):
    panel, worker, api, _ = owner

    def unexpected(*args, **kwargs):
        pytest.fail("the market source must not be opened")

    monkeypatch.setattr("craft_hunter.flipping_owner_tools.sources", unexpected)
    if reason == "locked":
        with InstanceLock(worker.folder / "v15-scanner.lock"):
            assert "занят" in send(panel, api, "/flip_recheck " + LISTING)
        return
    if reason == "cooldown":
        with ListingStore(worker.folder / "v15-listings.sqlite3") as listings:
            listings.pause(time.time() + 300)
        assert "повторную" in send(panel, api, "/flip_recheck " + LISTING)
        return
    if reason == "stopped":
        worker.purchase.emergency_stop(True)
    else:
        worker.update(worker.settings()[0], "portals")
    assert "пауз" in send(panel, api, "/flip_recheck " + LISTING)


class PortalsProbe:
    def __init__(self, fresh):
        self.fresh = fresh
        self.calls = []

    async def detail(self, collection, listing):
        self.calls.append((collection, listing))
        return MarketSnapshot("portals", "ok", (self.fresh,), rows=1)

    async def fees(self, collection):
        self.calls.append(("fees", collection))
        return MarketSnapshot("portals", "ok", fees=FeeSchedule(seller_rate=Decimal("0.02")))

    async def history_page(self, collection, cursor):
        self.calls.append(("history", collection))
        return Page(MarketSnapshot("portals", "empty"), None, True)

    async def scoped_offers(self, collection, scope, *, limit):
        self.calls.append((scope, collection))
        return MarketSnapshot("portals", "empty")

    async def close(self):
        self.calls.append(("closed",))


@pytest.mark.parametrize("mismatch", [None, "native_id", "collection_id"])
def test_recheck_reuses_screen_only_for_verified_detail_and_updates_watch(
    owner, monkeypatch, mismatch
):
    panel, worker, api, quote = owner
    worker.update(worker.settings()[0], "enabled")
    fresh = replace(quote, observed_at=time.time(), price=Decimal("7.50"))
    if mismatch:
        fresh = replace(fresh, **{mismatch: UNKNOWN})
    market = PortalsProbe(fresh)
    monkeypatch.setattr(
        "craft_hunter.flipping_owner_tools.sources", lambda *_a, **_k: {"portals": market}
    )
    text = send(panel, api, "/flip_recheck " + PORTALS_LISTINGS + LISTING)
    assert [method for method, _ in api.calls] == ["sendMessage"]
    assert market.calls[0] == ("collection", LISTING) and market.calls[-1] == ("closed",)
    with ListingStore(worker.folder / "v15-listings.sqlite3") as listings:
        if mismatch:
            assert "подтверд" in text
            assert len(market.calls) == 2
            assert listings.known_quote(LISTING).price == Decimal("10")
            return
        assert "7.5 GRAM" in text and "PAPER" in text
        assert market.calls[1:-1] == [
            ("fees", "collection"),
            ("history", "collection"),
            ("broad", "collection"),
            ("trait", "collection"),
        ]
        assert listings.known_quote(LISTING).price == Decimal("7.50")
        assert listings.exact_presence(LISTING)[0] == "observed"
    assert worker.purchase.ledger() == (0, 0)
    assert "7.5 GRAM" in send(panel, api, "/flip_watch " + LISTING, update_id=2)
    assert "7.5 GRAM" in send(panel, api, "/flip_watch", update_id=3)
    assert "удалён" in send(panel, api, "/flip_unwatch " + LISTING, update_id=4)
    assert "пуст" in send(panel, api, "/flip_watch", update_id=5)


@pytest.mark.parametrize("rows", [0, 1])
def test_empty_detail_only_updates_presence_for_verified_empty_raw_result(owner, monkeypatch, rows):
    panel, worker, api, quote = owner

    class EmptyPortals(PortalsProbe):
        async def detail(self, collection, listing):
            self.calls.append((collection, listing))
            return MarketSnapshot("portals", "empty", rows=rows)

    market = EmptyPortals(quote)
    monkeypatch.setattr(
        "craft_hunter.flipping_owner_tools.sources", lambda *_a, **_k: {"portals": market}
    )
    send(panel, api, "/flip_watch " + LISTING)
    response = send(panel, api, "/flip_recheck " + LISTING, update_id=2)
    with ListingStore(worker.folder / "v15-listings.sqlite3") as listings:
        presence = listings.exact_presence(LISTING)
        assert listings.known_quote(LISTING).price == quote.price
    assert market.calls == [("collection", LISTING), ("closed",)]
    watch = send(panel, api, "/flip_watch", update_id=3)
    if rows:
        assert presence is None
        assert "не подтвердил актуальные данные" in response
        assert "точный поиск не нашёл" not in watch
    else:
        assert presence[0] == "not_listed"
        assert "Продажа не подтверждена" in response
        assert "точный поиск не нашёл" in watch
    assert worker.purchase.ledger() == (0, 0)


def test_deferred_recheck_allows_other_controls_and_stops_after_inflight_read(owner, monkeypatch):
    panel, worker, api, quote = owner

    async def exercise():
        entered, release = asyncio.Event(), asyncio.Event()

        class LatentPortals(PortalsProbe):
            async def detail(self, collection, listing):
                self.calls.append((collection, listing))
                entered.set()
                await release.wait()
                return MarketSnapshot("portals", "ok", (self.fresh,), rows=1)

        fresh = replace(quote, observed_at=time.time(), price=Decimal("1"))
        market = LatentPortals(fresh)
        monkeypatch.setattr(
            "craft_hunter.flipping_owner_tools.sources", lambda *_a, **_k: {"portals": market}
        )
        recheck = command(1, "/flip_recheck " + LISTING)
        assert await panel.process_update(recheck, defer_recheck=True) == "started"
        try:
            await asyncio.wait_for(entered.wait(), timeout=2)
            assert await panel.process_update(recheck, defer_recheck=True) == "duplicate"
            assert await panel.process_update(command(2, "/flip_recheck " + LISTING)) == "sent"
            assert "уже выполняется" in api.calls[-1][1]["text"]
            assert await panel.process_update(command(3, "/flip_ledger")) == "sent"
            assert "Журнал PAPER" in api.calls[-1][1]["text"]
            worker.update(worker.settings()[0], "stop")
            release.set()
            assert await asyncio.wait_for(panel._owner_recheck, timeout=2) == "sent"
            assert "остановлена" in api.calls[-1][1]["text"]
        finally:
            await panel.close()
        assert market.calls == [("collection", LISTING), ("closed",)]
        with ListingStore(worker.folder / "v15-listings.sqlite3") as listings:
            assert listings.known_quote(LISTING).price == quote.price
            assert listings.exact_presence(LISTING) is None

    asyncio.run(exercise())


def test_model_reports_independent_sales_and_sampled_current_and_past_asks(owner):
    panel, worker, api, quote = owner
    now = time.time()
    with ListingStore(worker.folder / "v15-listings.sqlite3") as listings:
        for number in (12, 13, 14, 15):
            peer = replace(quote, native_id=f"{number:08d}-2222-4333-8444-555555555555")
            earlier = replace(
                peer, observed_at=now - 7200, source_at=now - 7500, price=Decimal(number + 20)
            )
            listings.record_priority_detail(earlier)
        listings.record_model_floors(listings.model_asks(quote.collection_id, now - 7200))
        for number in (12, 13, 14, 15):
            listings.record_priority_detail(
                replace(
                    quote,
                    native_id=f"{number:08d}-2222-4333-8444-555555555555",
                    price=Decimal(number),
                )
            )
    with SaleStore(worker.folder / "v15-sales.sqlite3") as sales:
        for index, days in enumerate((1, 3, 14), start=1):
            completed = replace(
                quote,
                side="trade",
                status="completed",
                unit_price_verified=True,
                native_id=f"{index:08d}-1111-4333-8444-555555555555",
                price=Decimal(index * 10),
                source_at=now - days * DAY,
            )
            sales.record("portals", quote.collection_id, (completed,), cursor=None)
    text = send(panel, api, "/flip_model " + LISTING)
    assert "Gift / Model A" in text
    assert (
        "7 дн. · выборка 2 продаж / 2 подарков · средняя 15 GRAM · медиана по подаркам 15 GRAM"
        in text
    )
    assert (
        "30 дн. · выборка 3 продаж / 3 подарков · средняя 20 GRAM · медиана по подаркам 20 GRAM"
        in text
    )
    assert "Свежие цены лотов · 4 · минимум 12 GRAM · медиана 13.5 GRAM" in text
    assert "Прошлый минимум выборки · 32 GRAM · 4 лотов" in text


def test_candidates_read_latest_local_decisions_and_separate_watchlist(owner):
    panel, worker, api, _ = owner
    now = time.time()
    with SaleStore(worker.folder / "v15-sales.sqlite3") as sales:
        sales.record_market_decisions(
            [
                (
                    "portals",
                    LISTING,
                    "INSTANT BID",
                    now - 2,
                    '{"tier":"T2","net":"1.25","roi":"12.5","downside_net":"0.25"}',
                ),
                ("portals", LISTING, "INSTANT BID", now - 10, '{"tier":"T3","net":"1","roi":"10"}'),
                ("portals", LISTING, "WATCHLIST", now - 15, '{"entry":"2.3","reference":"4"}'),
                (
                    "portals",
                    UNKNOWN,
                    "MARKET FLIP",
                    now - DAY - 60,
                    '{"tier":"T1","net":"5","roi":"50"}',
                ),
            ]
        )
    text = send(panel, api, "/flip_candidates")
    assert text.count("INSTANT BID") == 1
    assert "ROI 12.5%" in text and "нижняя оценка нетто 0.25 GRAM" in text
    assert ("\nWATCHLIST\nWATCHLIST · " + LISTING) in text
    assert "2.3 GRAM" in text and "4 GRAM" in text
    assert UNKNOWN not in text
