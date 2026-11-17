import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

from test_engine import raw, snap

from craft_hunter.config import Config
from craft_hunter.engine import Engine
from craft_hunter.runtime import Monitor
from craft_hunter.storage import Store


class FakeReader:
    def __init__(self, gift):
        self.gift = gift

    async def call(self, _):
        return {"gift": self.gift, "users": [{"id": 42, "username": "owner"}]}


def test_attribute_background_work_does_not_take_half_of_scan_budget(tmp_path, monkeypatch):
    import craft_hunter.runtime as runtime

    now = [0.0]
    calls = {"scan": 0, "attributes": 0}

    async def sleep(_):
        return

    class TimedMonitor(Monitor):
        async def catalog(self):
            return

        async def scan_one(self):
            calls["scan"] += 1
            now[0] += 2

        async def attributes_one(self):
            calls["attributes"] += 1

    monkeypatch.setattr(runtime.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(runtime.asyncio, "sleep", sleep)
    with Store(tmp_path / "db") as db:
        asyncio.run(TimedMonitor(Config(), db, None).run(10))
    assert calls["scan"] == 5
    assert calls["attributes"] == 1


def update(gift, craft=True, message_id=5):
    return SimpleNamespace(
        message=SimpleNamespace(
            id=message_id,
            peer_id={"_": "PeerUser", "user_id": 42},
            date=datetime.now(UTC),
            action=SimpleNamespace(craft=craft, gift=gift),
        )
    )


def test_service_candidate_is_verified_with_fresh_rpc(tmp_path):
    async def scenario():
        with Store(tmp_path / "db") as db:
            monitor = Monitor(Config(), db, FakeReader(raw(crafted=True)))
            monitor.stage_update(update(raw(crafted=True)))
            assert db.pending_events() == []
            await monitor.verify_candidate(db.candidates()[0])
            assert len(db.pending_events()) == 1
            assert db.pending_events()[0]["craft_time"] is None

    asyncio.run(scenario())


def test_update_with_stale_attributes_or_no_craft_cannot_confirm(tmp_path):
    async def scenario():
        with Store(tmp_path / "db") as db:
            monitor = Monitor(Config(), db, FakeReader(raw(crafted=True, model="different")))
            monitor.stage_update(update(raw(crafted=True), craft=False))
            assert db.candidates() == []
            monitor.stage_update(update(raw(crafted=True)))
            await monitor.verify_candidate(db.candidates()[0])
            assert db.pending_events() == []

    asyncio.run(scenario())


def test_candidate_must_keep_exact_instance_id(tmp_path):
    async def scenario():
        with Store(tmp_path / "db") as db:
            changed = raw(crafted=True) | {"id": 999}
            monitor = Monitor(Config(), db, FakeReader(changed))
            monitor.stage_update(update(raw(crafted=True)))
            await monitor.verify_candidate(db.candidates()[0])
            assert db.pending_events() == []

    asyncio.run(scenario())


def test_scan_then_same_service_event_never_double_notifies(tmp_path):
    with Store(tmp_path / "db") as db:
        engine = Engine(db)
        engine.observe(snap(), "scan", 1)
        engine.observe(snap(crafted=True), "scan", 2)
        assert engine.observe(snap(crafted=True), "update", 3, action_key="user:42:4") is None
        assert len(db.pending_events()) == 1


def test_owner_is_refreshed_before_notification(tmp_path):
    async def scenario():
        sent = []

        async def notify(gift, event):
            sent.append(gift.owner)
            return "sent", None

        with Store(tmp_path / "db") as db:
            engine = Engine(db)
            engine.observe(snap(), "scan", 1)
            engine.observe(snap(crafted=True), "scan", 2)
            monitor = Monitor(
                replace(Config(), notify=True),
                db,
                FakeReader(raw(crafted=True, owner=False)),
                sender=notify,
            )
            await monitor.deliver(db.pending_events()[0])
            assert sent[0]["status"] == "hidden"
            event = db.events()[0]
            assert event["delivery"] == "sent"
            payload = json.loads(event["payload"])
            assert payload["owner_changed"] is True
            assert payload["owner_at_detection"]["id"] == 42

    asyncio.run(scenario())


def test_changed_gift_is_not_sent_with_stale_info(tmp_path):
    async def scenario():
        async def notify(*_):
            raise AssertionError("must not send")

        with Store(tmp_path / "db") as db:
            engine = Engine(db)
            engine.observe(snap(), "scan", 1)
            engine.observe(snap(crafted=True), "scan", 2)
            monitor = Monitor(
                replace(Config(), notify=True),
                db,
                FakeReader(raw(crafted=True, burned=True)),
                sender=notify,
            )
            await monitor.deliver(db.pending_events()[0])
            assert db.events()[0]["delivery"] == "stale"

    asyncio.run(scenario())


def test_uncertain_send_never_replayed(tmp_path):
    async def scenario():
        async def notify(*_):
            return "uncertain", "network_timeout"

        with Store(tmp_path / "db") as db:
            engine = Engine(db)
            engine.observe(snap(), "scan", 1)
            engine.observe(snap(crafted=True), "scan", 2)
            monitor = Monitor(
                replace(Config(), notify=True), db, FakeReader(raw(crafted=True)), sender=notify
            )
            await monitor.deliver(db.pending_events()[0])
            assert db.events()[0]["delivery"] == "uncertain"
            assert db.pending_events() == []

    asyncio.run(scenario())


def test_cancelled_send_is_immediately_uncertain(tmp_path):
    async def scenario():
        async def notify(*_):
            raise asyncio.CancelledError

        with Store(tmp_path / "db") as db:
            engine = Engine(db)
            engine.observe(snap(), "scan", 1)
            engine.observe(snap(crafted=True), "scan", 2)
            monitor = Monitor(
                replace(Config(), notify=True), db, FakeReader(raw(crafted=True)), sender=notify
            )
            try:
                await monitor.deliver(db.pending_events()[0])
            except asyncio.CancelledError:
                pass
            assert db.events()[0]["delivery"] == "uncertain"

    asyncio.run(scenario())


def test_concurrent_delivery_is_atomically_claimed(tmp_path):
    async def scenario():
        sent = []

        async def notify(*_):
            await asyncio.sleep(0)
            sent.append(1)
            return "sent", None

        with Store(tmp_path / "db") as first, Store(tmp_path / "db") as second:
            engine = Engine(first)
            engine.observe(snap(), "scan", 1)
            event = engine.observe(snap(crafted=True), "scan", 2)
            config = replace(Config(), notify=True)
            a = Monitor(config, first, FakeReader(raw(crafted=True)), sender=notify)
            b = Monitor(config, second, FakeReader(raw(crafted=True)), sender=notify)
            await asyncio.gather(a.deliver(event), b.deliver(event))
            assert len(sent) == 1

    asyncio.run(scenario())


def test_opening_report_store_does_not_recover_active_send(tmp_path):
    path = tmp_path / "db"
    with Store(path) as db:
        engine = Engine(db)
        engine.observe(snap(), "scan", 1)
        event = engine.observe(snap(crafted=True), "scan", 2)
        db.delivery(event["event_key"], "sending")
        with Store(path) as reader:
            assert reader.events()[0]["delivery"] == "sending"


def test_cancel_before_bot_send_returns_event_to_pending(tmp_path):
    async def scenario():
        class CancelReader:
            async def call(self, _):
                raise asyncio.CancelledError

        with Store(tmp_path / "db") as db:
            engine = Engine(db)
            engine.observe(snap(), "scan", 1)
            event = engine.observe(snap(crafted=True), "scan", 2)
            monitor = Monitor(replace(Config(), notify=True), db, CancelReader())
            try:
                await monitor.deliver(event)
            except asyncio.CancelledError:
                pass
            assert db.events()[0]["delivery"] == "pending"

    asyncio.run(scenario())


def test_peer_pagination_cycle_resets_without_emitting_craft(tmp_path):
    async def scenario():
        class PageReader:
            def __init__(self):
                self.offsets = []

            async def call(self, request):
                self.offsets.append(request.offset)
                following = {"": "A", "A": "B", "B": "A"}[request.offset]
                return SimpleNamespace(gifts=[], users=[], chats=[], next_offset=following)

        with Store(tmp_path / "db") as db:
            reader = PageReader()
            monitor = Monitor(Config(), db, reader)
            for _ in range(4):
                await monitor.peer_page("me")
            assert reader.offsets == ["", "A", "B", ""]
            assert db.events() == []

    asyncio.run(scenario())


def test_catalog_change_is_never_an_individual_craft(tmp_path):
    async def scenario():
        class CatalogReader:
            async def call(self, _):
                return SimpleNamespace(
                    gifts=[SimpleNamespace(id=77, title="New Gift", upgrade_variants=25)], hash=5
                )

        with Store(tmp_path / "db") as db:
            await Monitor(Config(), db, CatalogReader()).catalog()
            assert db.get_state("catalog")["77"]["upgrade_variants"] == 25
            assert db.get_state("attribute_queue") == ["77"]
            assert db.events() == []

    asyncio.run(scenario())
