import asyncio
import importlib.util
from types import SimpleNamespace

import pytest
from telethon import functions, types

from craft_hunter.config import Config
from craft_hunter.storage import Store

COLLECTION = 5775966332847654507


def test_profile_batch_module_exists():
    assert importlib.util.find_spec("craft_hunter.profile_hunt") is not None


@pytest.mark.parametrize(
    "chance,expected",
    [
        (125, True),
        (1000, True),
        (None, False),
        (True, False),
        (0, False),
        (1001, False),
        ("125", False),
    ],
)
def test_native_input_uses_instance_signal_not_collection_allowlist(chance, expected):
    from craft_hunter.profile_hunt import native_craft_input

    gift = raw(1)
    gift.update(gift_id=9000, craft_chance_permille=chance)
    assert native_craft_input(gift) is expected


@pytest.mark.parametrize("chance", [150, None])
def test_new_collection_transition_still_requires_same_direct_native_proof(tmp_path, chance):
    async def scenario(store):
        reader = FakeReader()
        original = raw(1)
        original.update(gift_id=9000, craft_chance_permille=chance)
        reader.rows = [original, raw(2)]
        hunt = hunt_for(store, reader)
        await hunt.cycle(now=0, wall=1000)
        current = raw(1, crafted=True)
        current["gift_id"] = 9000
        reader.rows = [current, raw(2)]
        reader.direct["Example-1"] = current
        await hunt.cycle(now=30, wall=1030)
        (event,) = store.events()
        assert event["kind"] == "confirmed_transition" and event["delivery"] == "disabled"
        proof = store.get_state("transition_evidence:" + event["event_key"])
        assert proof["ordinary_before"]["raw"]["gift_id"] == 9000
        assert proof["direct_verified"]["raw"]["crafted"] is True
        assert len(reader.requests) == 3

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_transition_evidence_preserves_actual_public_source_channel(tmp_path):
    from craft_hunter.profile_hunt import ProfileHunt

    async def scenario(store):
        reader = FakeReader()
        reader.rows = [raw(1)]
        hunt = ProfileHunt(
            store, reader, [types.InputPeerUser(2, 22)], source_channel="tonnel_chat"
        )
        await hunt.cycle(now=0, wall=1000)
        reader.rows = [raw(1, crafted=True)]
        reader.direct["Example-1"] = raw(1, crafted=True)
        await hunt.cycle(now=30, wall=1030)
        (event,) = store.events()
        proof = store.get_state("transition_evidence:" + event["event_key"])
        assert proof["profile_owner_provenance"]["channel_username"] == "tonnel_chat"
        assert event["craft_time"] is None and event["delivery"] == "disabled"

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


@pytest.mark.parametrize("source", [None, "", "@tonnel_chat", "https://t.me/tonnel_chat", 123])
def test_profile_source_channel_rejects_non_username_values(tmp_path, source):
    from craft_hunter.profile_hunt import ProfileHunt

    with Store(tmp_path / "db") as store, pytest.raises(ValueError):
        ProfileHunt(store, FakeReader(), [types.InputPeerUser(2, 22)], source_channel=source)


def test_summary_separates_supported_inputs_from_ordinary_other_collections(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        other = raw(4)
        other["gift_id"] = 9000
        other["craft_chance_permille"] = None
        reader.rows = [raw(1), raw(2, crafted=True), raw(3, burned=True), other]
        hunt = hunt_for(store, reader)
        await hunt.cycle(now=0, wall=1000)
        assert hunt.summary()["supported_ordinary_inputs"] == 1

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_run_does_not_poll_profiles_without_supported_inputs(tmp_path, monkeypatch):
    from craft_hunter import profile_hunt, transition_hunt

    folder = tmp_path / "secure-discovery"
    path = folder / "no-inputs.sqlite3"
    config = Config(vault=str(tmp_path / "vault"), database=str(tmp_path / "main.sqlite3"))
    guard = transition_hunt.experiment_path
    monkeypatch.setattr(transition_hunt, "experiment_path", lambda c, p: guard(c, p, root=folder))
    monkeypatch.setattr(profile_hunt, "restrict_directory", lambda p: p.mkdir(exist_ok=True))

    class Client:
        disconnected = False

        async def connect(self):
            pass

        async def disconnect(self):
            self.disconnected = True

        async def __call__(self, request):
            assert type(request) is functions.payments.GetSavedStarGiftsRequest
            gift = raw(1)
            gift["gift_id"] = 9000
            gift["craft_chance_permille"] = None
            return SimpleNamespace(gifts=[{"gift": gift}], count=1, next_offset=None)

    async def bootstrap(reader):
        return [types.InputPeerUser(2, 22)], {"eligible_authors": 1}

    async def forbid_idle_poll(seconds):
        pytest.fail("Unsupported ordinary gifts must not start an idle polling loop")

    client = Client()
    monkeypatch.setattr(profile_hunt, "client_for", lambda c: client)
    monkeypatch.setattr(profile_hunt, "_bootstrap", bootstrap)
    monkeypatch.setattr(profile_hunt.asyncio, "sleep", forbid_idle_poll)
    result = asyncio.run(profile_hunt.run(config, seconds=30, database=str(path)))
    assert result["status"] == "no_supported_inputs"
    assert result["supported_ordinary_inputs"] == 0
    assert result["explicit_rpc_count"] == 1
    assert client.disconnected and result["database_check"] == "ok"


def raw(number, *, crafted=False, burned=False, identity=None, owner=2):
    return {
        "_": "StarGiftUnique",
        "id": identity or 100 + number,
        "gift_id": COLLECTION,
        "slug": f"Example-{number}",
        "title": "Example",
        "num": number,
        "crafted": crafted,
        "craft_chance_permille": 125,
        "burned": burned,
        "owner_id": {"_": "PeerUser", "user_id": owner} if owner else None,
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
        self.rows = []
        self.direct = {}
        self.requests = []
        self.users = []

    async def call(self, request):
        self.requests.append(request)
        if type(request) is functions.payments.GetSavedStarGiftsRequest:
            assert request.offset == "" and request.limit == 50
            assert request.exclude_unlimited and request.exclude_hosted
            if isinstance(self.rows, Exception):
                raise self.rows
            return SimpleNamespace(
                gifts=[{"gift": row} for row in self.rows], count=494, next_offset="more"
            )
        assert type(request) is functions.payments.GetUniqueStarGiftRequest
        value = self.direct[request.slug]
        if isinstance(value, Exception):
            raise value
        return {"gift": value, "users": self.users, "chats": []}


def hunt_for(store, reader):
    from craft_hunter.profile_hunt import ProfileHunt

    return ProfileHunt(store, reader, [types.InputPeerUser(2, 22)])


def test_multiple_gifts_one_profile_request_and_historical_is_never_fresh(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        reader.rows = [raw(1), raw(2), raw(3, crafted=True), raw(4, owner=9), raw(5, owner=None)]
        hunt = hunt_for(store, reader)
        await hunt.cycle(now=0, wall=1000)
        await hunt.cycle(now=29, wall=1029)
        assert len(reader.requests) == 1
        assert len(hunt.entries[2]) == 3
        assert hunt.counts["initial_ordinary"] == 2
        assert hunt.counts["observed_profile_rows"] == 5
        assert hunt.summary()["profiles"][0]["incomplete"] is True
        assert [event["kind"] for event in store.events()] == ["historical_crafted"]
        assert hunt.counts["verified_transitions"] == 0

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_profile_transition_requires_direct_matching_state_and_saves_raw_proof(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        reader.rows = [raw(1), raw(2)]
        hunt = hunt_for(store, reader)
        await hunt.cycle(now=0, wall=1000)
        reader.rows = [raw(1, crafted=True), raw(2)]
        reader.direct["Example-1"] = raw(1, crafted=True, owner=None)
        await hunt.cycle(now=30, wall=1030)
        (event,) = store.events()
        assert event["kind"] == "confirmed_transition"
        assert event["window_start"] == 1000 and event["window_end"] == 1030
        assert event["verified_at"] == 1030 and event["craft_time"] is None
        assert event["delivery"] == "disabled"
        proof = store.get_state("transition_evidence:" + event["event_key"])
        assert proof["ordinary_before"]["raw"]["crafted"] is False
        assert proof["profile_first_crafted"]["raw"]["crafted"] is True
        assert proof["direct_verified"]["raw"]["owner_id"] is None
        assert proof["direct_owner_status"] == "OWNER_UNKNOWN"
        assert proof["profile_owner_provenance"]["actor_id"] == 2
        assert len(reader.requests) == 3
        await hunt.cycle(now=60, wall=1060)
        assert len(reader.requests) == 4 and len(store.events()) == 1
        assert hunt.counts["verified_fresh_intervals"] == 1

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


@pytest.mark.parametrize(
    "change",
    [
        {"crafted": True, "burned": True},
        {"crafted": True, "identity": 999},
        {"crafted": True, "owner": None},
        {"crafted": True, "owner": 9},
    ],
)
def test_false_profile_transitions_never_verified(tmp_path, change):
    async def scenario(store):
        reader = FakeReader()
        reader.rows = [raw(1)]
        hunt = hunt_for(store, reader)
        await hunt.cycle(now=0, wall=1000)
        reader.rows = [raw(1, **change)]
        await hunt.cycle(now=30, wall=1030)
        assert hunt.counts["verified_transitions"] == 0
        assert not any(e["kind"] == "confirmed_transition" for e in store.events())
        assert len(reader.requests) == 2

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


@pytest.mark.parametrize(
    "direct",
    [
        ConnectionError("private"),
        raw(1, crafted=True, identity=999),
        raw(1),
        raw(1, crafted=True, burned=True),
    ],
)
def test_failed_direct_keeps_ordinary_for_next_profile_retry(tmp_path, direct):
    async def scenario(store):
        reader = FakeReader()
        reader.rows = [raw(1)]
        hunt = hunt_for(store, reader)
        await hunt.cycle(now=0, wall=1000)
        reader.rows = [raw(1, crafted=True)]
        reader.direct["Example-1"] = direct
        await hunt.cycle(now=30, wall=1030)
        assert store.events() == []
        assert not hunt.entries[2]["Example-1"].gift.crafted
        await hunt.cycle(now=59, wall=1059)
        assert len(reader.requests) == 3
        reader.direct["Example-1"] = raw(1, crafted=True)
        await hunt.cycle(now=60, wall=1060)
        (event,) = store.events()
        assert event["window_end"] == 1030 and event["verified_at"] == 1060
        assert "private" not in str(hunt.summary())

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_profile_interval_is_after_completion_even_on_failure(tmp_path, monkeypatch):
    ticks = [0]
    monkeypatch.setattr("craft_hunter.profile_hunt.time.monotonic", lambda: ticks[0])
    monkeypatch.setattr("craft_hunter.profile_hunt.time.time", lambda: 1000 + ticks[0])

    class SlowReader(FakeReader):
        async def call(self, request):
            ticks[0] += 10
            return await super().call(request)

    async def scenario(store):
        reader = SlowReader()
        reader.rows = ConnectionError("private")
        hunt = hunt_for(store, reader)
        await hunt.cycle()
        ticks[0] = 30
        await hunt.cycle()
        assert len(reader.requests) == 1
        ticks[0] = 40
        reader.rows = [raw(1)]
        await hunt.cycle()
        assert len(reader.requests) == 2
        assert hunt.counts["initial_ordinary"] == 1
        reader.rows = []
        ticks[0] = 80
        await hunt.cycle()
        assert not hunt.entries[2]
        assert hunt.counts["disappearances_unknown"] == 1 and store.events() == []

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_existing_database_rejected_before_acl_or_client(tmp_path, monkeypatch):
    from craft_hunter import profile_hunt, transition_hunt

    folder = tmp_path / "secure-discovery"
    folder.mkdir()
    path = folder / "old.sqlite3"
    with Store(path) as store:
        store.db.execute(f"pragma application_id={profile_hunt.SCOUT_APP_ID}")
    original = path.read_bytes()
    config = Config(vault=str(tmp_path / "vault"), database=str(tmp_path / "main.sqlite3"))
    guard = transition_hunt.experiment_path
    monkeypatch.setattr(transition_hunt, "experiment_path", lambda c, p: guard(c, p, root=folder))

    def forbidden(*args):
        pytest.fail("existing database must not reach ACL/client")

    monkeypatch.setattr(profile_hunt, "restrict_directory", forbidden)
    monkeypatch.setattr(profile_hunt, "client_for", forbidden)
    with pytest.raises(ValueError, match="new experiment"):
        asyncio.run(profile_hunt.run(config, database=str(path)))
    assert path.read_bytes() == original


def test_native_document_metadata_is_serializable_in_saved_proof(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        reader.rows = [raw(1)]
        reader.rows[0]["attributes"][0]["document"]["file_reference"] = b"opaque"
        hunt = hunt_for(store, reader)
        await hunt.cycle(now=0, wall=1000)
        reader.rows = [raw(1, crafted=True)]
        reader.rows[0]["attributes"][0]["document"]["file_reference"] = b"opaque"
        reader.direct["Example-1"] = raw(1, crafted=True)
        await hunt.cycle(now=30, wall=1030)
        (event,) = store.events()
        proof = store.get_state("transition_evidence:" + event["event_key"])
        assert proof["ordinary_before"]["raw"]["attributes"][0]["document"]["id"] == 9

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


@pytest.mark.parametrize(
    "owner,users,expected",
    [
        ({"_": "PeerChannel", "channel_id": 9}, [], "COMMUNITY"),
        ({"_": "PeerUser", "user_id": 9}, [{"_": "User", "id": 9, "bot": True}], "BOT"),
        (
            {"_": "PeerUser", "user_id": 9},
            [{"_": "User", "id": 9, "access_hash": 19, "username": "testuser"}],
            "CONTACT_UNKNOWN",
        ),
    ],
)
def test_direct_owner_status_uses_existing_policy(tmp_path, owner, users, expected):
    async def scenario(store):
        reader = FakeReader()
        reader.rows = [raw(1)]
        hunt = hunt_for(store, reader)
        await hunt.cycle(now=0, wall=1000)
        reader.rows = [raw(1, crafted=True)]
        reader.direct["Example-1"] = raw(1, crafted=True)
        reader.direct["Example-1"]["owner_id"] = owner
        reader.users = users
        await hunt.cycle(now=30, wall=1030)
        assert hunt.owner_statuses[expected] == 1

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_two_profiles_state_is_bounded_to_latest_hundred(tmp_path):
    from craft_hunter.profile_hunt import ProfileHunt

    async def scenario(store):
        class Reader(FakeReader):
            async def call(self, request):
                self.rows = [
                    raw(n, owner=request.peer.user_id) for n in range(self.start, self.start + 50)
                ]
                self.start += 50
                return await super().call(request)

        reader = Reader()
        reader.start = 1
        hunt = ProfileHunt(store, reader, [types.InputPeerUser(2, 22), types.InputPeerUser(3, 33)])
        for tick in range(4):
            await hunt.cycle(now=tick * 30, wall=1000 + tick * 30)
            assert store.db.execute("select count(*) from snapshots").fetchone()[0] == 100
            assert hunt.summary()["unique_instances"] == 100
        assert len(reader.requests) == 8 and not store.events()

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_gift_moved_between_authors_cannot_bypass_direct_verification(tmp_path):
    from craft_hunter.profile_hunt import ProfileHunt

    async def scenario(store):
        class Reader(FakeReader):
            pages = {2: [], 3: [raw(1, owner=3)]}

            async def call(self, request):
                self.rows = self.pages[request.peer.user_id]
                return await super().call(request)

        reader = Reader()
        hunt = ProfileHunt(store, reader, [types.InputPeerUser(2, 22), types.InputPeerUser(3, 33)])
        await hunt.cycle(now=0, wall=1000)
        reader.pages = {2: [raw(1, crafted=True, owner=2)], 3: []}
        await hunt.cycle(now=30, wall=1030)
        assert not any(e["kind"] == "confirmed_transition" for e in store.events())
        assert hunt.counts["verified_transitions"] == 0

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


@pytest.mark.parametrize("stop", ["budget", "connect_timeout"])
def test_run_stops_with_budget_and_disconnects_preserving_gate_separation(
    tmp_path, monkeypatch, stop
):
    import json

    from craft_hunter import profile_hunt, transition_hunt

    folder = tmp_path / "secure-discovery"
    path = folder / "new.sqlite3"
    config = Config(vault=str(tmp_path / "vault"), database=str(tmp_path / "main.sqlite3"))
    guard = transition_hunt.experiment_path
    monkeypatch.setattr(transition_hunt, "experiment_path", lambda c, p: guard(c, p, root=folder))
    actions = []

    def restrict(root):
        actions.append("restrict")
        assert not path.exists()
        root.mkdir()

    monkeypatch.setattr(profile_hunt, "restrict_directory", restrict)

    class Client:
        disconnected = False

        async def connect(self):
            actions.append("connect")
            if stop == "connect_timeout":
                raise TimeoutError

        async def disconnect(self):
            self.disconnected = True

        async def __call__(self, request):
            return []

    client = Client()
    monkeypatch.setattr(profile_hunt, "client_for", lambda c: client)
    actual_reader = profile_hunt.Reader
    ticks = [0]

    async def advance(seconds):
        ticks[0] += seconds

    def reader(rpc, store, **kwargs):
        assert kwargs["budget"] == 80 and kwargs["interval"] >= 2
        assert kwargs["max_attempts"] == 1
        return actual_reader(rpc, store, clock=lambda: ticks[0], sleep=advance, **kwargs)

    monkeypatch.setattr(profile_hunt, "Reader", reader)

    async def bootstrap(reader):
        for _ in range(81):
            await reader.call(functions.users.GetUsersRequest([types.InputUserSelf()]))

    monkeypatch.setattr(profile_hunt, "_bootstrap", bootstrap)
    result = asyncio.run(profile_hunt.run(config, seconds=30, database=str(path)))
    assert result["status"] == ("budget_exhausted" if stop == "budget" else "deadline")
    assert result["explicit_rpc_count"] == (80 if stop == "budget" else 0)
    assert client.disconnected and actions == ["restrict", "connect"]
    assert json.loads(path.with_suffix(".heartbeat.json").read_text()) == result
    with Store(config.database) as gates:
        assert gates.events() == []
        assert gates.db.execute("select count(*) from snapshots").fetchone()[0] == 0
        assert (
            gates.db.execute("select count(*) from requests").fetchone()[0]
            == result["explicit_rpc_count"]
        )
