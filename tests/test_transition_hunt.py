import asyncio
import json
import os
from types import SimpleNamespace

import pytest
from telethon import errors, functions, types

from craft_hunter import transition_hunt
from craft_hunter.config import Config
from craft_hunter.storage import Store
from craft_hunter.transition_hunt import TransitionHunt


def raw(number, *, listed=True, crafted=False, burned=False, identity=None, gift_id=7):
    return {
        "_": "StarGiftUnique",
        "id": identity or 100 + number,
        "gift_id": gift_id,
        "slug": f"Example-{number}",
        "title": "Example",
        "num": number,
        "crafted": crafted,
        "burned": burned,
        "resell_amount": [{"_": "StarsAmount", "amount": 1}] if listed else None,
        "attributes": [
            {
                "_": "StarGiftAttributeModel",
                "name": "M",
                "document": {"id": 10 if crafted else 9},
                "rarity": {},
            }
        ],
    }


class FakeReader:
    def __init__(self):
        self.pages = {7: []}
        self.gifts = {}
        self.requests = []

    async def call(self, request):
        self.requests.append(request)
        if isinstance(request, functions.payments.GetResaleStarGiftsRequest):
            assert request.offset == "" and request.limit == 20 and request.for_craft is True
            assert not request.sort_by_price and not request.sort_by_num
            page = self.pages[request.gift_id]
            if isinstance(page, Exception):
                raise page
            return SimpleNamespace(gifts=page)
        assert isinstance(request, functions.payments.GetUniqueStarGiftRequest)
        value = self.gifts[request.slug]
        if isinstance(value, Exception):
            raise value
        return {"gift": value, "users": [], "chats": []}


def test_disappearance_is_not_unlisted_and_relisting_stops_watch(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        hunt = TransitionHunt(Config(), store, reader, [7])
        reader.pages[7] = [raw(1)]
        await hunt.cycle(now=0, wall=1000)
        reader.pages[7] = []
        reader.gifts["Example-1"] = raw(1)
        await hunt.cycle(now=60, wall=1060)
        assert not hunt.watches
        assert hunt.counts["departure_checks"] == 1
        reader.pages[7] = [raw(2)]
        await hunt.cycle(now=120, wall=1120)
        reader.pages[7] = []
        reader.gifts["Example-2"] = raw(2, listed=False)
        await hunt.cycle(now=180, wall=1180)
        assert set(hunt.watches) == {"Example-2"}
        reader.gifts["Example-2"] = raw(2)
        await hunt.cycle(now=210, wall=1210)
        assert not hunt.watches
        assert store.events() == []

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


@pytest.mark.parametrize("change", [{"burned": True}, {"crafted": True, "identity": 999}])
def test_burn_and_new_instance_are_never_fresh(tmp_path, change):
    async def scenario(store):
        reader = FakeReader()
        hunt = TransitionHunt(Config(), store, reader, [7])
        reader.pages[7] = [raw(1)]
        await hunt.cycle(now=0, wall=1000)
        reader.pages[7] = []
        reader.gifts["Example-1"] = raw(1, listed=False, **change)
        await hunt.cycle(now=60, wall=1060)
        assert not hunt.watches
        assert all(e["kind"] == "historical_crafted" for e in store.events())
        assert hunt.counts["verified_transitions"] == 0

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_transition_requires_independent_same_fingerprint_reread(tmp_path, monkeypatch):
    decisions = []

    async def contact(reader, owner, **kwargs):
        decisions.append(owner)
        return {"status": "OWNER_UNKNOWN"}

    monkeypatch.setattr("craft_hunter.transition_hunt.evaluate_contact_owner", contact)

    async def scenario(store):
        reader = FakeReader()
        hunt = TransitionHunt(Config(), store, reader, [7])
        reader.pages[7] = [raw(1)]
        await hunt.cycle(now=0, wall=1000)
        reader.pages[7] = []
        reader.gifts["Example-1"] = raw(1, listed=False)
        await hunt.cycle(now=60, wall=1060)
        reader.gifts["Example-1"] = raw(1, listed=False, crafted=True)
        await hunt.cycle(now=90, wall=1090)
        assert store.events() == [] and not decisions
        await hunt.cycle(now=119, wall=1119)
        assert store.events() == []
        await hunt.cycle(now=120, wall=1120)
        (event,) = store.events()
        assert event["kind"] == "confirmed_transition"
        assert event["source"] == "native_resale_departure"
        assert event["craft_time"] is None and event["delivery"] == "disabled"
        assert event["window_start"] == 1060 and event["window_end"] == 1090
        assert event["verified_at"] == 1120 and len(decisions) == 1
        proof = store.get_state("transition_evidence:" + event["event_key"])
        assert proof["ordinary_before"]["gift"]["crafted"] is False
        assert proof["ordinary_before"]["observed_at"] == 1060
        assert proof["first_crafted"]["observed_at"] == 1090
        assert proof["second_crafted"]["observed_at"] == 1120
        assert proof["ordinary_before"]["gift"]["id"] == "101"
        assert (
            proof["first_crafted"]["gift"]["fingerprint"]
            == proof["second_crafted"]["gift"]["fingerprint"]
        )

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_caps_source_interval_lookup_interval_departures_and_watch_ttl(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        hunt = TransitionHunt(Config(), store, reader, [7])
        reader.pages[7] = [raw(n) for n in range(1, 21)]
        reader.gifts = {f"Example-{n}": raw(n, listed=False) for n in range(1, 21)}
        await hunt.cycle(now=0, wall=1000)
        await hunt.cycle(now=59, wall=1059)
        assert len(reader.requests) == 1
        reader.pages[7] = []
        await hunt.cycle(now=60, wall=1060)
        assert hunt.counts["departure_checks"] == 4 and len(hunt.watches) == 4
        await hunt.cycle(now=61, wall=1061)
        assert len(hunt.watches) == 6
        before = len(reader.requests)
        await hunt.cycle(now=89, wall=1089)
        assert len(reader.requests) == before
        await hunt.cycle(now=962, wall=1962)
        assert not hunt.watches

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_malformed_page_does_not_create_departures_and_network_recovers(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        hunt = TransitionHunt(Config(), store, reader, [7])
        reader.pages[7] = [raw(1)]
        await hunt.cycle(now=0, wall=1000)
        reader.pages[7] = [raw(2, gift_id=8)]
        await hunt.cycle(now=60, wall=1060)
        assert not hunt.departures and not hunt.watches
        reader.pages[7] = ConnectionError("private detail")
        await hunt.cycle(now=120, wall=1120)
        reader.pages[7] = []
        reader.gifts["Example-1"] = raw(1, listed=False)
        await hunt.cycle(now=180, wall=1180)
        assert set(hunt.watches) == {"Example-1"}
        assert "private detail" not in str(hunt.summary())

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_distinct_lookup_limit_is_sixty_and_source_snapshots_pruned(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        hunt = TransitionHunt(Config(), store, reader, [7])
        for group in range(5):
            numbers = range(group * 20 + 1, group * 20 + 21)
            reader.pages[7] = [raw(n) for n in numbers]
            reader.gifts.update({f"Example-{n}": raw(n, burned=True) for n in numbers})
            await hunt.cycle(now=group * 120, wall=1000 + group * 120)
            reader.pages[7] = []
            for tick in range(5):
                await hunt.cycle(
                    now=group * 120 + 60 + tick * 2, wall=1060 + group * 120 + tick * 2
                )
        assert len(hunt.checked) == 60
        assert hunt.counts["departure_checks"] == 60
        assert store.db.execute("SELECT count(*) FROM snapshots").fetchone()[0] <= 60

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_crafted_relisting_stops_focus_without_unverified_event(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        hunt = TransitionHunt(Config(), store, reader, [7])
        reader.pages[7] = [raw(1)]
        await hunt.cycle(now=0, wall=1000)
        reader.pages[7] = []
        reader.gifts["Example-1"] = raw(1, listed=False)
        await hunt.cycle(now=60, wall=1060)
        reader.gifts["Example-1"] = raw(1, crafted=True)
        await hunt.cycle(now=90, wall=1090)
        assert not hunt.watches and not hunt.pending
        assert store.events() == []

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_source_and_slug_intervals_start_after_slow_response(tmp_path, monkeypatch):
    ticks = [0]
    monkeypatch.setattr("craft_hunter.transition_hunt.time.monotonic", lambda: ticks[0])
    monkeypatch.setattr("craft_hunter.transition_hunt.time.time", lambda: 1000 + ticks[0])

    class SlowReader(FakeReader):
        async def call(self, request):
            ticks[0] += 10
            return await super().call(request)

    async def scenario(store):
        reader = SlowReader()
        hunt = TransitionHunt(Config(), store, reader, [7])
        reader.pages[7] = [raw(1)]
        await hunt.cycle()
        ticks[0] = 60
        await hunt.cycle()
        assert len(reader.requests) == 1
        ticks[0] = 70
        reader.pages[7] = []
        reader.gifts["Example-1"] = raw(1, listed=False)
        await hunt.cycle()
        assert len(reader.requests) == 3
        ticks[0] = 110
        await hunt.cycle()
        assert len(reader.requests) == 3
        ticks[0] = 120
        await hunt.cycle()
        assert len(reader.requests) == 4

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_run_flood_stop_disconnects_and_keeps_main_store_as_gate_only(tmp_path, monkeypatch):
    folder = tmp_path / "secure-discovery"
    path = folder / "new.sqlite3"
    config = Config(vault=str(tmp_path / "vault"), database=str(tmp_path / "main.sqlite3"))
    guard = transition_hunt.experiment_path
    actions = []
    monkeypatch.setattr(
        transition_hunt, "experiment_path", lambda config, db: guard(config, db, root=folder)
    )

    def restrict(root):
        actions.append("restrict")
        root.mkdir()

    monkeypatch.setattr(transition_hunt, "restrict_directory", restrict)

    class Client:
        disconnected = False

        def add_event_handler(self, *args):
            actions.append("handler")

        def remove_event_handler(self, *args):
            actions.append("remove")

        async def connect(self):
            actions.append("connect")

        async def disconnect(self):
            self.disconnected = True

        async def __call__(self, request):
            if isinstance(request, functions.users.GetUsersRequest):
                assert type(request.id[0]) is types.InputUserSelf
                return [types.User(id=1, is_self=True)]
            raise errors.FloodWaitError(request=request, capture=7)

    client = Client()
    monkeypatch.setattr(transition_hunt, "client_for", lambda config: client)
    actual_reader = transition_hunt.Reader
    ticks = [0]

    async def advance(seconds):
        ticks[0] += seconds

    def reader(rpc, store, **kwargs):
        assert kwargs["budget"] == 240 and kwargs["interval"] >= 2
        return actual_reader(rpc, store, clock=lambda: ticks[0], sleep=advance, **kwargs)

    monkeypatch.setattr(transition_hunt, "Reader", reader)
    result = asyncio.run(transition_hunt.run(config, gift_ids=[7], seconds=30, database=str(path)))
    assert result["status"] == "flood_wait" and result["explicit_rpc_count"] == 2
    assert client.disconnected and actions == ["restrict", "handler", "connect", "remove"]
    assert json.loads(path.with_suffix(".heartbeat.json").read_text()) == result
    with Store(config.database) as gates:
        assert gates.events() == []
        assert gates.db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 0
        assert gates.db.execute("SELECT count(*) FROM requests").fetchone()[0] == 2
        assert gates.get_state("flood_until") > 0


def test_existing_experiment_is_rejected_before_acl_or_client(tmp_path, monkeypatch):
    folder = tmp_path / "secure-discovery"
    folder.mkdir()
    path = folder / "old.sqlite3"
    with Store(path) as store:
        store.db.execute(f"PRAGMA application_id={transition_hunt.SCOUT_APP_ID}")
        store.set_state("sentinel", "preserved")
    original_bytes = path.read_bytes()
    config = Config(vault=str(tmp_path / "vault"), database=str(tmp_path / "main.sqlite3"))
    guard = transition_hunt.experiment_path
    monkeypatch.setattr(
        transition_hunt, "experiment_path", lambda config, db: guard(config, db, root=folder)
    )

    def forbidden(*args):
        pytest.fail("existing experiment must fail before mutation/client construction")

    monkeypatch.setattr(transition_hunt, "restrict_directory", forbidden)
    monkeypatch.setattr(transition_hunt, "client_for", forbidden)
    with pytest.raises(ValueError, match="new experiment"):
        asyncio.run(transition_hunt.run(config, gift_ids=[7], database=str(path)))
    assert path.read_bytes() == original_bytes
    with Store(path) as store:
        assert store.get_state("sentinel") == "preserved"


def test_atomic_summary_does_not_overwrite_hardlinked_file(tmp_path):
    original = tmp_path / "original.json"
    original.write_text("private original")
    path = tmp_path / "heartbeat.json"
    os.link(original, path)
    transition_hunt._write_json(path, {"counts": {"cycles": 1}})
    assert original.read_text() == "private original"
    assert json.loads(path.read_text()) == {"counts": {"cycles": 1}}


def test_additional_seed_source_retains_its_provenance(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        hunt = TransitionHunt(Config(), store, reader, [7], source="public_actor_profile_seed")
        reader.pages[7] = [raw(1)]
        await hunt.cycle(now=0, wall=1000)
        reader.pages[7] = []
        reader.gifts["Example-1"] = raw(1, listed=False)
        await hunt.cycle(now=60, wall=1060)
        reader.gifts["Example-1"] = raw(1, listed=False, crafted=True)
        await hunt.cycle(now=90, wall=1090)
        await hunt.cycle(now=120, wall=1120)
        assert store.events()[0]["source"] == "public_actor_profile_seed"

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))
