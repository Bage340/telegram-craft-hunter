import asyncio
from copy import deepcopy
from decimal import Decimal

import pytest

from craft_hunter.bot_control import ControlError, ControlPanel
from craft_hunter.dedicated_bot import BotIdentity
from craft_hunter.forum import ForumRouter
from craft_hunter.market_history import DAY, SaleStore
from craft_hunter.markets import Quote
from craft_hunter.storage import Store

OWNER, BOT, CHAT = 11, 22, -1001234567890
IDENTITY = BotIdentity("Craft_Hunter_bot", "22:" + "a" * 24, OWNER, CHAT)


class FakeTransport:
    def __init__(self):
        self.calls = []
        self.verified = False
        self.failure = None
        self.updates = []

    async def verify_identity(self):
        self.verified = True
        return BOT

    async def call(self, method, parameters):
        assert self.verified
        self.calls.append((method, deepcopy(parameters)))
        if self.failure:
            raise self.failure
        if method == "getUpdates":
            return {"ok": True, "result": self.updates}
        if method == "answerCallbackQuery":
            return {"ok": True, "result": True}
        return {
            "ok": True,
            "result": {
                "message_id": parameters.get("message_id", 700),
                "chat": {"id": parameters["chat_id"]},
                **(
                    {"message_thread_id": parameters["message_thread_id"]}
                    if "message_thread_id" in parameters
                    else {}
                ),
            },
        }


def command(update_id=1, text="/settings", *, chat=OWNER, user=OWNER, thread=None):
    message = {
        "message_id": 10,
        "from": {"id": user},
        "text": text,
        "chat": {"id": chat, "type": "private" if chat > 0 else "supergroup"},
    }
    if thread is not None:
        message["message_thread_id"] = thread
    return {"update_id": update_id, "message": message}


def test_connect_requires_exact_owner_command_and_is_never_replayed(tmp_path):
    calls = []

    async def bind(chat):
        calls.append(chat)

    with Store(tmp_path / "db") as db:
        panel = ControlPanel(db, FakeTransport(), IDENTITY, group_connector=bind)
        assert (
            asyncio.run(
                panel.process_update(command(text="/connect@Craft_Hunter_bot", chat=CHAT, user=99))
            )
            == "ignored"
        )
        forwarded = command(text="/connect@Craft_Hunter_bot", chat=CHAT)
        forwarded["message"]["forward_origin"] = {}
        assert asyncio.run(panel.process_update(forwarded)) == "ignored"
        good = command(text="/connect@Craft_Hunter_bot", chat=CHAT)
        assert asyncio.run(panel.process_update(good)) == "connected"
        assert asyncio.run(panel.process_update(good)) == "duplicate"
        assert calls == [CHAT]


def test_bare_connect_is_also_valid_only_for_verified_owner(tmp_path):
    calls = []

    async def bind(chat):
        calls.append(chat)

    with Store(tmp_path / "db") as db:
        panel = ControlPanel(db, FakeTransport(), IDENTITY, group_connector=bind)
        assert asyncio.run(panel.process_update(command(text="/connect", chat=CHAT))) == "connected"
        assert calls == [CHAT]


def test_basic_group_returns_actionable_failure_instead_of_silent_ignore(tmp_path):
    async def bind(chat):
        raise ValueError("private_forum_required")

    api = FakeTransport()
    update = command(text="/connect@Craft_Hunter_bot", chat=CHAT)
    update["message"]["chat"]["type"] = "group"
    with Store(tmp_path / "db") as db:
        panel = ControlPanel(db, api, IDENTITY, group_connector=bind)
        assert asyncio.run(panel.process_update(update)) == "connection_unavailable"
        assert api.calls[-1][0] == "sendMessage"
        assert api.calls[-1][1]["chat_id"] == OWNER


def callback(update_id=2, data="control:poll:1:60", *, user=OWNER, chat=OWNER, thread=None):
    message = command(chat=chat, thread=thread)["message"]
    message["from"] = {"id": BOT}
    message["message_id"] = 700
    return {
        "update_id": update_id,
        "callback_query": {
            "id": f"callback-{update_id}",
            "from": {"id": user},
            "data": data,
            "message": message,
        },
    }


def test_private_panel_buttons_and_settings_without_approved_group(tmp_path):
    api = FakeTransport()
    identity = BotIdentity("Craft_Hunter_bot", "22:" + "a" * 24, OWNER)
    with Store(tmp_path / "db") as store:
        panel = ControlPanel(store, api, identity)
        assert asyncio.run(panel.process_update(command())) == "sent"
        method, payload = api.calls[-1]
        assert method == "sendMessage" and payload["chat_id"] == OWNER
        buttons = [b for row in payload["reply_markup"]["inline_keyboard"] for b in row]
        assert {b["callback_data"] for b in buttons} == {
            "control:poll:1:30",
            "control:poll:1:60",
            "control:poll:1:120",
            "control:status:1",
        }
        assert asyncio.run(panel.process_update(callback())) == "sent"
        assert panel.settings().poll_interval_seconds == 60
        assert store.get_state("poll_interval_seconds") == 60
        assert any(method == "editMessageText" for method, _ in api.calls)


@pytest.mark.parametrize(
    "update",
    [
        command(user=99),
        command(chat=99),
        command(chat=CHAT, thread=44),
        callback(user=99),
        callback(chat=CHAT, thread=44),
        command(text="/buy"),
        command(text="/settings@Other_bot"),
        {"update_id": 1, "message": {**command()["message"], "forward_origin": {}}},
        {"update_id": 1, "message": {**command()["message"], "from": {"id": True}}},
    ],
)
def test_outsiders_wrong_threads_forwards_and_unsupported_commands_have_no_side_effects(
    tmp_path, update
):
    api = FakeTransport()
    with Store(tmp_path / "db") as store:
        panel = ControlPanel(store, api, IDENTITY)
        before = store.db.total_changes
        assert asyncio.run(panel.process_update(update)) == "ignored"
        assert store.db.total_changes == before
    assert api.calls == [] and not api.verified


def test_only_owner_in_ready_control_thread_may_change_group_settings(tmp_path):
    api = FakeTransport()
    with Store(tmp_path / "db") as store:
        ForumRouter(store, api, approved_chat_id=CHAT, owner_user_id=OWNER, bot_user_id=BOT)
        with store.db:
            store.db.execute(
                "INSERT INTO forum_topics VALUES(?,103,'control',0,'ready',NULL)", (CHAT,)
            )
        panel = ControlPanel(store, api, IDENTITY)
        assert asyncio.run(panel.process_update(command(chat=CHAT, thread=103))) == "sent"
        assert api.calls[-1][1]["message_thread_id"] == 103
        assert (
            asyncio.run(panel.process_update(callback(2, user=99, chat=CHAT, thread=103)))
            == "ignored"
        )
        assert panel.settings().version == 1
        assert asyncio.run(panel.process_update(callback(3, chat=CHAT, thread=103))) == "sent"
        assert panel.settings().poll_interval_seconds == 60


def test_duplicate_and_stale_callbacks_cannot_reapply_settings_after_restart(tmp_path):
    api, path = FakeTransport(), tmp_path / "db"
    with Store(path) as store:
        panel = ControlPanel(store, api, IDENTITY)
        assert asyncio.run(panel.process_update(callback())) == "sent"
    calls = len(api.calls)
    with Store(path) as store:
        panel = ControlPanel(store, api, IDENTITY)
        assert asyncio.run(panel.process_update(callback())) == "duplicate"
        assert len(api.calls) == calls
        assert asyncio.run(panel.process_update(callback(3))) == "stale"
        assert panel.settings().version == 2
        assert store.db.execute("SELECT count(*) FROM forum_settings").fetchone()[0] == 2


@pytest.mark.parametrize("seconds", [29, 0, True, "60", float("nan"), float("inf")])
def test_interval_minimum_is_validated_before_settings_write(tmp_path, seconds):
    with Store(tmp_path / "db") as store:
        panel = ControlPanel(store, FakeTransport(), IDENTITY)
        with pytest.raises(ControlError, match="poll_interval"):
            panel.set_poll_interval(seconds, expected_version=1)
        assert panel.settings().version == 1


def test_ambiguous_send_is_not_replayed_on_restart_or_new_start(tmp_path):
    api, path = FakeTransport(), tmp_path / "db"
    api.failure = TimeoutError("secret-token")
    with Store(path) as store:
        result = asyncio.run(ControlPanel(store, api, IDENTITY).process_update(command()))
        assert result == "uncertain"
    api.failure = None
    with Store(path) as store:
        panel = ControlPanel(store, api, IDENTITY)
        assert asyncio.run(panel.process_update(command())) == "duplicate"
        assert asyncio.run(panel.process_update(command(2, "/start"))) == "uncertain"
    assert len(api.calls) == 1


def test_initial_start_reuses_acknowledged_selftest_message(tmp_path):
    api = FakeTransport()
    with Store(tmp_path / "db") as store:
        store.set_state(
            "dedicated_self_test:22", {"status": "sent", "message_id": 400, "chat_id": OWNER}
        )
        panel = ControlPanel(store, api, IDENTITY)
        assert asyncio.run(panel.process_update(command(text="/start"))) == "sent"
        assert api.calls[-1][0] == "editMessageText"
        assert api.calls[-1][1]["message_id"] == 400


def test_run_persists_offsets_and_waits_at_least_configured_interval(tmp_path, monkeypatch):
    import craft_hunter.bot_control as module

    now = [0.0]
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(module.asyncio, "sleep", sleep)
    api, path = FakeTransport(), tmp_path / "db"
    api.updates = [command(7)]
    with Store(path) as store:
        panel = ControlPanel(store, api, IDENTITY)
        asyncio.run(panel.run(seconds=61, poll=30))
        assert store.get_state("dedicated_control_offset:22") == 8
        assert store.get_state("control_listener_health")["status"] == "listening"
    reads = [p for name, p in api.calls if name == "getUpdates"]
    assert [r["offset"] for r in reads] == [0, 8, 8]
    assert sleeps == [30, 30, 1]
    now[0] = 0
    with Store(path) as store:
        asyncio.run(ControlPanel(store, api, IDENTITY).run(seconds=1, poll=30))
    assert [p for name, p in api.calls if name == "getUpdates"][-1]["offset"] == 8


@pytest.mark.parametrize("seconds,poll", [(1, 29), (0, 30), (float("inf"), 30)])
def test_run_rejects_unbounded_duration_and_short_poll_without_network(tmp_path, seconds, poll):
    api = FakeTransport()
    with Store(tmp_path / "db") as store:
        panel = ControlPanel(store, api, IDENTITY)
        with pytest.raises(ControlError):
            asyncio.run(panel.run(seconds=seconds, poll=poll))
    assert api.calls == [] and not api.verified


def test_long_poll_handles_events_without_sleeping_for_gift_poll_interval(tmp_path, monkeypatch):
    import craft_hunter.bot_control as module

    now, waits = [0.0], []

    async def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(module.asyncio, "sleep", sleep)

    class Events(FakeTransport):
        async def call(self, method, parameters):
            if method == "getUpdates":
                self.calls.append((method, deepcopy(parameters)))
                if not parameters["offset"]:
                    now[0] += 1
                    return {"ok": True, "result": [command(7)]}
                now[0] += parameters["timeout"]
                return {"ok": True, "result": []}
            return await super().call(method, parameters)

    api = Events()
    with Store(tmp_path / "db") as db:
        panel = ControlPanel(db, api, IDENTITY)
        panel.set_poll_interval(120, expected_version=1)
        asyncio.run(panel.run(61, poll=30, long_poll=True))
        assert db.get_state(panel.offset_key) == 8
    reads = [p for m, p in api.calls if m == "getUpdates"]
    assert [p["timeout"] for p in reads] == [30, 30, 30]
    assert [p["offset"] for p in reads] == [0, 8, 8]
    assert not any(s >= 30 for s in waits)


def test_flipping_panel_validates_owner_filters_tiers_and_emergency_stop(tmp_path):
    from craft_hunter.flipping_worker import FlippingWorker
    from craft_hunter.purchase import PurchaseCoordinator

    api = FakeTransport()
    with Store(tmp_path / "db") as store, PurchaseCoordinator(tmp_path / "paper") as paper:
        worker = FlippingWorker(store, tmp_path / "market", paper)
        panel = ControlPanel(store, api, IDENTITY, purchase=paper, flipping=worker)
        assert (
            asyncio.run(panel.process_update(command(text="/flip_profit 8", user=99))) == "ignored"
        )
        assert (
            asyncio.run(
                panel.process_update(command(text="/flip_collections Myth Mask | Swiss Watch"))
            )
            == "sent"
        )
        assert worker.settings()[1]["collections"] == ["myth mask", "swiss watch"]
        assert asyncio.run(panel.process_update(callback(2, "control:flip:2:roi=10"))) == "sent"
        assert asyncio.run(panel.process_update(callback(3, "control:flip:3:t3"))) == "sent"
        assert asyncio.run(panel.process_update(callback(4, "control:flip:4:stop"))) == "sent"
        assert worker.settings()[1]["roi"] == "10"
        assert worker.settings()[1]["tiers"] == ["T1", "T2", "T3"]
        assert paper.stopped and not worker.settings()[1]["enabled"]
        assert asyncio.run(panel.process_update(callback(5, "control:flip:4:resume"))) == "stale"
        assert paper.stopped


@pytest.mark.parametrize(("older_currency", "monthly_mean"), [("GRAM", "0.3 GRAM"), ("TON", "н/д")])
def test_flipping_panel_uses_verified_sales_with_comparable_currencies(
    tmp_path, older_currency, monthly_mean
):
    from craft_hunter.flipping_worker import FlippingWorker
    from craft_hunter.purchase import PurchaseCoordinator

    now = 50 * DAY
    fixtures = (
        ("first", now - DAY, "0.1", "GRAM", True),
        ("second", now - 7 * DAY, "0.2", "GRAM", True),
        ("third", now - 30 * DAY, "0.6", older_currency, True),
        ("unverified", now - DAY, "100", "GRAM", False),
        ("too-old", now - 30 * DAY - 1, "100", "GRAM", True),
        ("future", now + 1, "100", "GRAM", True),
    )
    sales = tuple(
        Quote(
            "portals",
            "collection",
            "trade",
            Decimal(amount),
            currency,
            now,
            native_id=gift,
            source_at=stamp,
            status="completed",
            unit_price_verified=verified,
        )
        for gift, stamp, amount, currency, verified in fixtures
    )
    with SaleStore(tmp_path / "sales") as history:
        assert history.record("portals", "collection", sales, cursor=None) == 6
        history.cover_history_chain("portals", "collection", now - 30 * DAY, now)
        corpus = history.verified_sample("portals", now=now)

    assert corpus["observed_windows"]["14"]["sales"] == 2
    assert corpus["observed_windows"]["7"]["average_price"] == "0.15"
    if older_currency == "GRAM":
        assert corpus["observed_windows"]["30"]["average_price"] == "0.3"
    else:
        assert corpus["observed_windows"]["30"]["average_price"] is None
    with Store(tmp_path / "db") as store, PurchaseCoordinator(tmp_path / "paper") as paper:
        worker = FlippingWorker(store, tmp_path / "market", paper)
        store.set_state("flipping_last_scan", _flipping_sales_report(corpus))
        content, _ = worker.panel()

    assert "Продажи за 7 дн. 2 · ср. 0.15 GRAM · полный охват 1" in content
    assert f"Продажи за 30 дн. 3 · ср. {monthly_mean} · полный охват 1" in content
    assert "14 дн." not in content and "7/14/30" not in content


def _flipping_sales_report(corpus):
    return {
        "markets": {
            "portals": {
                "available_collections": 1,
                "checked_collections": 1,
                "tracked_listings": 3,
                "fresh_listings": 2,
                "sales_corpus": corpus,
            }
        }
    }


@pytest.mark.parametrize("observed", [None, {"7": {"sales": 3}, "14": {"sales": 4}}])
def test_flipping_panel_renders_legacy_sales_without_fabricating_averages(tmp_path, observed):
    from craft_hunter.flipping_worker import FlippingWorker
    from craft_hunter.purchase import PurchaseCoordinator

    corpus = {"verified_sales_30d": 5, "covered_collections": {"7": 1, "14": 0, "30": 0}}
    if observed is not None:
        corpus["observed_windows"] = observed
    with Store(tmp_path / "db") as store, PurchaseCoordinator(tmp_path / "paper") as paper:
        worker = FlippingWorker(store, tmp_path / "market", paper)
        store.set_state("flipping_last_scan", _flipping_sales_report(corpus))
        content, _ = worker.panel()

    weekly_count = 3 if observed else "н/д"
    assert f"Продажи за 7 дн. {weekly_count} · ср. н/д · полный охват 1" in content
    assert "Продажи за 30 дн. 5 · ср. н/д · полный охват 0" in content
    assert "14 дн." not in content and "7/14/30" not in content


def test_watchlist_toggle_is_owner_only_and_diagnostic(tmp_path):
    from craft_hunter.flipping_worker import FlippingWorker
    from craft_hunter.purchase import PurchaseCoordinator

    api = FakeTransport()
    with Store(tmp_path / "db") as store, PurchaseCoordinator(tmp_path / "paper") as paper:
        worker = FlippingWorker(store, tmp_path / "market", paper)
        panel = ControlPanel(store, api, IDENTITY, purchase=paper, flipping=worker)
        assert worker.settings()[1]["watchlist"] is False
        report = {
            "markets": {
                "portals": {
                    "available_collections": 1,
                    "checked_collections": 1,
                    "tracked_listings": 3,
                    "fresh_listings": 2,
                    "valuation": {
                        "comparison_levels": {"A": 2, "B": 7},
                        "watchlist": {
                            "candidates": 1,
                            "by_level": {"B": 1},
                            "recent": [
                                {"gift": "Myth Mask #30", "level": "B", "reason": "LOW_SAMPLE"}
                            ],
                        },
                    },
                }
            },
        }
        store.set_state("flipping_last_scan", report)
        content, _ = worker.panel()
        assert "WATCHLIST" in content and "Myth Mask #30" not in content
        assert asyncio.run(
            panel.process_update(callback(2, "control:flip:1:watchlist", user=99))
        ) == ("ignored")
        assert worker.settings()[1]["watchlist"] is False
        assert asyncio.run(panel.process_update(callback(3, "control:flip:1:watchlist"))) == "sent"
        assert worker.settings()[1]["watchlist"] is True
        assert asyncio.run(panel.process_update(callback(4, "control:flip:1:watchlist"))) == "stale"
        content, buttons = worker.panel()
        assert "INSTANT BID" in content and "MARKET FLIP" in content
        assert "A 2" in content and "B 7" in content
        assert "WATCHLIST" in content and "Myth Mask #30" in content and "LOW_SAMPLE" in content
        assert not any("paper:" in b.get("callback_data", "") for row in buttons for b in row)
        assert paper.ledger() == (0, 0)


def test_successful_market_cycle_is_retained_after_source_failure(tmp_path, monkeypatch):
    from craft_hunter import flipping_worker as module
    from craft_hunter.purchase import PurchaseCoordinator

    statuses = iter(
        (
            {"status": "READ_ONLY", "reason": "", "calls": [{"side": "ask", "status": "ok"}]},
            {"status": "unavailable", "reason": "rate_limited"},
        )
    )
    watchlist_modes = []

    async def scan(folder, **settings):
        assert settings["keep_scanning"]()
        watchlist_modes.append(settings["watchlist_enabled"])
        return {"portals": next(statuses)}

    monkeypatch.setattr(module, "run", scan)
    with Store(tmp_path / "db") as store, PurchaseCoordinator(tmp_path / "paper") as paper:
        worker = module.FlippingWorker(store, tmp_path / "market", paper)
        assert worker.update(1, "enabled")
        asyncio.run(worker.cycle(("portals",)))
        last_success = store.get_state("flipping_last_success")
        assert last_success > 0
        assert store.get_state("flipping_health")["status"] == "PAPER_ACTIVE"
        assert worker.update(2, "watchlist")
        asyncio.run(worker.cycle(("portals",)))
        assert watchlist_modes == [False, True]
        assert store.get_state("flipping_last_success") == last_success
        assert store.get_state("flipping_health")["status"] == "PAPER_WAITING_DATA"
        assert "Последний цикл с чтением" in worker.panel()[0]


def test_deleted_panel_can_be_replaced_in_the_same_private_destination(tmp_path):
    class DeletedPanel(FakeTransport):
        async def call(self, method, parameters):
            if method == "editMessageText":
                assert self.verified
                self.calls.append((method, deepcopy(parameters)))
                return {"ok": False, "error_code": 400, "category": "edit_target_missing"}
            return await super().call(method, parameters)

    api = DeletedPanel()
    with Store(tmp_path / "db") as store:
        key = f"dedicated_control_panel:{BOT}:{OWNER}:0"
        store.set_state(key, {"status": "sent", "message_id": 400})
        panel = ControlPanel(store, api, IDENTITY)
        assert asyncio.run(panel.process_update(command())) == "sent"
        assert [method for method, _ in api.calls] == ["editMessageText", "sendMessage"]
        assert api.calls[1][1]["chat_id"] == OWNER
        assert "message_id" not in api.calls[1][1]
        assert store.get_state(key) == {"status": "sent", "message_id": 700}
        assert asyncio.run(panel.process_update(command())) == "duplicate"
