"""Contract regressions for v1.5 read-only flipping."""

from dataclasses import replace
from decimal import Decimal as D

import pytest

from craft_hunter import flipping_cards, market_history, purchase
from craft_hunter.browser_market import _preflight
from craft_hunter.market_read import validate_read_url
from craft_hunter.markets import HttpResponse, PortalsAdapter, Quote

NOW = 1_800_000_000
COLLECTION = "6d216503-7294-4204-aece-ac11534640a4"


def test_documented_wallet_and_detail_are_narrow_gets():
    base = "https://portal-market.com/partners/"
    assert validate_read_url(base + "users/wallets/") == "/partners/users/wallets/"
    with pytest.raises(ValueError):
        validate_read_url("https://portal-market.com/api/users/wallets/")
    with pytest.raises(ValueError):
        validate_read_url(base + "users/private/")
    assert "ids=" in _preflight(base + "nfts/search", {"ids": COLLECTION}, {})[0]


def test_portals_429_reset_is_relative():
    def get(*args, **kwargs):
        return HttpResponse(429, None, {"X-RateLimit-Reset": "50"})

    result = PortalsAdapter(get, partner_key="fixture").fetch(COLLECTION, "ask", now=NOW)
    assert result.retry_at == NOW + 50


def test_sale_identity_replay_and_incomplete_windows(tmp_path):
    quote = Quote(
        "tonnel",
        "Myth Mask",
        "trade",
        D("12.1"),
        "TON",
        NOW,
        NOW - 20,
        status="completed",
        native_id="9",
        event_id="sale-1",
        unit_price_verified=True,
        attributes=(("model", "Uni Dream"), ("backdrop", "Green"), ("symbol", "Bird")),
    )
    later = replace(quote, event_id="sale-2", source_at=NOW - 10, price=D("13.3"))
    ask = replace(quote, side="ask")
    with market_history.SaleStore(tmp_path / "sales.sqlite3") as store:
        assert store.record("tonnel", "*", (quote, later), cursor="sale-2") == 2
        assert store.record("tonnel", "*", (quote,), cursor="sale-2") == 0
        assert store.cursor("tonnel", "*") == "sale-2"
        store.cover("tonnel", "*", NOW - 7 * 86400, NOW)
        seven, fourteen, thirty = store.windows(ask, now=NOW)
        assert (seven.count, seven.mean, seven.median) == (2, D("12.7"), D("12.7"))
        assert fourteen.count is None and thirty.count is None


def test_unknown_bundle_and_future_sale_are_not_comparables(tmp_path):
    quote = Quote(
        "portals",
        COLLECTION,
        "trade",
        D("11"),
        "GRAM",
        NOW,
        NOW + 20,
        status="completed",
        native_id=COLLECTION,
        event_id="future",
        unit_price_verified=True,
        attributes=(("model", "Uni Dream"), ("backdrop", "Green"), ("symbol", "Bird")),
    )
    bundle = replace(quote, source_at=NOW - 5, event_id="bundle", unit_price_verified=False)
    with market_history.SaleStore(tmp_path / "sales.sqlite3") as store:
        store.cover("portals", COLLECTION, NOW - 7 * 86400, NOW)
        assert store.record("portals", COLLECTION, (quote, bundle), cursor=None) == 2
        assert store.windows(quote, now=NOW)[0].count == 0
        assert store.windows(quote, now=NOW + 60)[0].observed == 1


def test_cashflow_profit_and_payback_charge_exit_cost_once():
    result = purchase.cashflow(D("10"), D("14"), D("0.4"), D("0.6"), D("0.5"))
    assert (result.buy_all_in, result.sell_net, result.profit) == (D("10.4"), D("13.4"), D("2.5"))
    assert result.roi == D("2.5") / D("10.4") * 100
    assert result.payback == 100 + result.roi
    assert purchase.cashflow(D("10"), D("14"), None, D("0"), D("0")) is None


def test_card_has_two_buttons_and_degraded_link():
    ask = Quote("portals", COLLECTION, "ask", D("9.27"), "GRAM", NOW, native_id=COLLECTION)
    caption, markup = flipping_cards.card(ask, (), "randomkey", demo=True)
    assert "ДЕМО / НЕ РЕАЛЬНЫЙ ЛОТ" in caption
    assert len(caption.encode("utf-16-le")) <= 2048
    buy, open_market = markup["inline_keyboard"][0]
    assert buy["style"] == "success"
    assert buy["callback_data"] == "paper:buy:randomkey"
    assert "лот" not in open_market["text"].casefold()


def test_wrong_gift_thumbnail_rejected():
    ask = Quote(
        "portals",
        COLLECTION,
        "ask",
        D("9"),
        "GRAM",
        NOW,
        telegram_reference="MythMask-42",
        photo_url="https://nft.fragment.com/gift/mythmask-43.large.jpg",
    )
    with pytest.raises(ValueError):
        flipping_cards.photo_url(ask)


def test_purchase_intent_rejects_wrong_message_replays_and_separates_demo_ledger(tmp_path):
    import asyncio

    async def exercise():
        db = tmp_path / "purchase.sqlite3"
        audience = purchase.Audience(11, 22, -33, 44, 55)
        with purchase.PurchaseCoordinator(db) as coordinator:
            key = coordinator.create(
                "portals",
                COLLECTION,
                COLLECTION,
                "GRAM",
                D("9"),
                D("10"),
                audience,
                expires_at=NOW + 60,
                demo=True,
            )
            assert await coordinator.preview(key, replace(audience, message=56), now=NOW) is None
            preview = await coordinator.preview(key, audience, now=NOW)
            assert preview.nonce and preview.required == D("9")
            assert await coordinator.confirm(key, preview.nonce, audience, now=NOW) == "PAPER_DEMO"
            assert await coordinator.confirm(key, preview.nonce, audience, now=NOW) == "rejected"
            assert coordinator.ledger() == (0, 1)
        with purchase.PurchaseCoordinator(db) as restarted:
            assert await restarted.confirm(key, preview.nonce, audience, now=NOW) == "rejected"

    asyncio.run(exercise())


@pytest.mark.parametrize("field", ("owner", "bot", "chat", "thread", "message"))
def test_every_telegram_binding_is_checked(tmp_path, field):
    import asyncio

    async def exercise():
        audience = purchase.Audience(11, 22, -33, 44, 55)
        with purchase.PurchaseCoordinator(tmp_path / "paper.db") as coordinator:
            key = coordinator.create(
                "portals",
                COLLECTION,
                COLLECTION,
                "GRAM",
                D("9"),
                D("10"),
                audience,
                expires_at=NOW + 61,
                demo=True,
            )
            different = replace(audience, **{field: getattr(audience, field) + 1})
            assert await coordinator.preview(key, different, now=NOW) is None
            assert not coordinator.bound(key, different)
            preview = await coordinator.preview(key, audience, now=NOW)
            assert await coordinator.confirm(key, preview.nonce, different, now=NOW) == "rejected"
            coordinator.emergency_stop(True)
            coordinator.emergency_stop(False)
            assert await coordinator.confirm(key, preview.nonce, audience, now=NOW) == "rejected"
            assert await coordinator.preview(key, audience, now=NOW + 62) is None
            assert coordinator.ledger() == (0, 0)

    asyncio.run(exercise())


def test_concurrent_confirm_and_daily_limit_are_atomic(tmp_path):
    import asyncio

    class ReadOnlyVenue:
        async def preflight(self, intent, *, now):
            await asyncio.sleep(0)
            return purchase.Preflight(D("9"), D("90"), D("0"))

    async def exercise():
        path = tmp_path / "paper.db"
        audience = purchase.Audience(11, 22, -33, 44, 55)
        venue = {"portals": ReadOnlyVenue()}
        with purchase.PurchaseCoordinator(path, venue) as first:
            with purchase.PurchaseCoordinator(path, venue) as second:
                first.configure_limit("GRAM", D("10"), D("12"))
                key = first.create(
                    "portals",
                    COLLECTION,
                    COLLECTION,
                    "GRAM",
                    D("9"),
                    D("10"),
                    audience,
                    expires_at=NOW + 60,
                )
                preview = await first.preview(key, audience, now=NOW)
                outcomes = await asyncio.gather(
                    first.confirm(key, preview.nonce, audience, now=NOW),
                    second.confirm(key, preview.nonce, audience, now=NOW),
                )
                assert sorted(outcomes) == ["PAPER", "rejected"]
                second_card = replace(audience, message=56)
                key2 = first.create(
                    "portals",
                    COLLECTION,
                    "new",
                    "GRAM",
                    D("9"),
                    D("10"),
                    second_card,
                    expires_at=NOW + 60,
                )
                assert (await first.preview(key2, second_card, now=NOW)).reason == "paper_limit"
                assert second.ledger() == (1, 0)

    asyncio.run(exercise())


def test_portals_gate_waits_after_dispatch_and_survives_restart(tmp_path):
    from craft_hunter.flipping_sources import PortalsPacedGet

    clock = [NOW]
    dispatch = []

    def get(url, *, params, headers):
        dispatch.append(clock[0])
        clock[0] += 6
        return (
            HttpResponse(200, {})
            if len(dispatch) == 1
            else HttpResponse(
                429,
                None,
                {"x-ratelimit-reset": "90"},
            )
        )

    path = tmp_path / "gate.db"

    def safe_read():
        paced = PortalsPacedGet(
            get, path, clock=lambda: clock[0], sleep=lambda d: clock.__setitem__(0, clock[0] + d)
        )
        return paced("unused_by_fixture", params={}, headers={})

    assert safe_read().status == 200
    assert safe_read().status == 429
    assert dispatch == [NOW, NOW + 7.5]
    clock[0] += 35
    assert safe_read().status == 429
    assert len(dispatch) == 2


def test_tonnel_coverage_resumes_after_page_budget_and_403_stays_blocked(tmp_path):
    import asyncio

    from craft_hunter.flipping_scan import collect_tonnel
    from craft_hunter.flipping_sources import Page
    from craft_hunter.markets import MarketSnapshot

    sale = Quote(
        "tonnel",
        "Myth Mask",
        "trade",
        D("1"),
        "TON",
        NOW,
        NOW - 100,
        status="completed",
        native_id="gift",
        event_id="a",
        unit_price_verified=True,
    )

    class Source:
        async def page(self, scope, side, cursor):
            if cursor is None:
                return Page(MarketSnapshot("tonnel", "ok", (sale,), rows=1), "a", False)
            if cursor == "a" and not self.sent:
                self.sent = True
                return Page(MarketSnapshot("tonnel", "empty"), None, True)
            return Page(
                MarketSnapshot("tonnel", "unavailable", reason="access_blocked"), None, False
            )

        sent = False

    path = tmp_path / "replay.db"
    source = Source()
    with market_history.SaleStore(path) as store:
        assert asyncio.run(collect_tonnel(source, store, 1))["ingested"] == 1
        assert store.coverage("tonnel", "*") is None
    with market_history.SaleStore(path) as store:
        assert asyncio.run(collect_tonnel(source, store, 1))["terminal"]
        assert store.coverage("tonnel", "*")[0] <= NOW - 100
        assert asyncio.run(collect_tonnel(source, store, 1))["reason"] == "access_blocked"
    with market_history.SaleStore(path) as store:
        assert asyncio.run(collect_tonnel(None, store, 1))["dispatch"] == "gated"
