"""Fresh public activity must never turn post time into craft proof."""

import asyncio
import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from telethon import functions, types

from craft_hunter.config import Config


@pytest.fixture
def script(monkeypatch):
    folder = Path(__file__).parents[1] / "scripts"
    monkeypatch.syspath_prepend(str(folder))
    spec = importlib.util.spec_from_file_location(
        "activity_trial", folder / "activity_profile_hunt.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def message(number, *, age=0, peer=10, actor=2):
    return types.Message(
        number,
        types.PeerChannel(peer),
        datetime.fromtimestamp(1000 - age, UTC),
        "craft",
        from_id=types.PeerUser(actor),
    )


def test_only_new_recent_actual_source_messages_pass(script):
    page = SimpleNamespace(
        messages=[
            message(1),
            message(2, age=121),
            message(3, age=-6),
            message(4, peer=11),
            message(5, age=120),
        ],
        users=[types.User(2, access_hash=22)],
    )
    calls = []

    async def call(request):
        calls.append(request)
        return page

    wrapped = script.FreshActivityReader(SimpleNamespace(call=call), now=lambda: 1000)
    request = functions.messages.GetHistoryRequest(
        types.InputPeerChannel(10, 20), 0, None, 0, 50, 0, 0, 0
    )
    first = asyncio.run(wrapped.call(request))
    assert [m.id for m in first.messages] == [1, 5]
    assert len(page.messages) == 5 and first.users is page.users
    assert asyncio.run(wrapped.call(request)).messages == []
    assert wrapped.counts["new_recent_messages"] == 2
    assert wrapped.counts["replayed_messages"] == 2 and len(calls) == 2


@pytest.mark.parametrize(
    "bad", [types.MessageEmpty(7, types.PeerChannel(10)), message(True), message(8), message(9)]
)
def test_malformed_public_message_cannot_seed(script, bad):
    if type(bad) is types.Message and bad.id == 8:
        bad.date = datetime(2026, 1, 1)
    if type(bad) is types.Message and bad.id == 9:
        bad.date = datetime(2026, 1, 1, tzinfo=UTC) - timedelta(days=365 * 50)

    async def call(request):
        return SimpleNamespace(messages=[bad], users=[])

    wrapped = script.FreshActivityReader(SimpleNamespace(call=call), now=lambda: 1000)
    request = functions.messages.GetHistoryRequest(
        types.InputPeerChannel(10, 20), 0, None, 0, 50, 0, 0, 0
    )
    assert asyncio.run(wrapped.call(request)).messages == []


def test_filter_does_not_alter_native_gift_proof(script):
    expected = object()

    async def call(request):
        return expected

    wrapped = script.FreshActivityReader(SimpleNamespace(call=call))
    assert (
        asyncio.run(wrapped.call(functions.payments.GetUniqueStarGiftRequest("Example-1")))
        is expected
    )


@pytest.mark.parametrize("seconds", [True, 1, 119, 901, 1.5])
def test_activity_duration_checked_before_files_or_client(script, monkeypatch, seconds):
    def forbidden(*a, **k):
        pytest.fail("No side effects before validation")

    monkeypatch.setattr(script, "_fresh_path", forbidden)
    config = Config(vault="protected")
    with pytest.raises(ValueError):
        asyncio.run(
            script.run(
                config, channel="PodarokDurovaChat", database="unused.sqlite3", seconds=seconds
            )
        )


def test_activity_requires_protected_session_before_side_effects(script, monkeypatch):
    def forbidden(*a, **k):
        pytest.fail("No side effects before vault")

    monkeypatch.setattr(script, "_fresh_path", forbidden)
    with pytest.raises(ValueError):
        asyncio.run(script.run(Config(), channel="PodarokDurovaChat", database="unused.sqlite3"))


@pytest.mark.parametrize("same_gift", [False, True])
def test_rolling_runner_uses_one_client_and_never_reprobes_seen_author(
    script, tmp_path, monkeypatch, same_gift
):
    from craft_hunter import transition_hunt
    from craft_hunter.storage import Store

    folder = tmp_path / "secure-discovery"
    folder.mkdir()
    config = Config(vault=str(tmp_path / "vault"), database=str(tmp_path / "main.sqlite3"))
    guard = transition_hunt.experiment_path
    monkeypatch.setattr(transition_hunt, "experiment_path", lambda c, p: guard(c, p, root=folder))
    monkeypatch.setattr(script, "restrict_directory", lambda p: None)
    ticks = [0.0]
    rounds = [0]
    profile_reads = []
    watches = []
    source_starts = []

    class Client:
        connects = 0
        disconnects = 0

        async def connect(self):
            self.connects += 1

        async def disconnect(self):
            self.disconnects += 1

        async def __call__(self, request):
            if type(request) is functions.users.GetUsersRequest:
                return [types.User(1, is_self=True)]
            if type(request) is functions.contacts.ResolveUsernameRequest:
                return SimpleNamespace(
                    peer=types.PeerChannel(10),
                    chats=[
                        types.Channel(
                            10,
                            "Public",
                            types.ChatPhotoEmpty(),
                            datetime.now(UTC),
                            username="PodarokDurovaChat",
                            access_hash=20,
                            megagroup=True,
                        )
                    ],
                )
            if type(request) is functions.messages.GetHistoryRequest:
                source_starts.append(ticks[0])
                rounds[0] += 1
                actor = [2, 2, 3, 4][min(rounds[0] - 1, 3)]
                return SimpleNamespace(
                    messages=[
                        types.Message(
                            rounds[0],
                            types.PeerChannel(10),
                            datetime.now(UTC),
                            "craft",
                            from_id=types.PeerUser(actor),
                        )
                    ],
                    users=[types.User(actor, access_hash=22)],
                )
            assert type(request) is functions.payments.GetSavedStarGiftsRequest
            actor = request.peer.user_id
            profile_reads.append(actor)
            gift = types.StarGiftUnique(
                100 if same_gift else 100 + actor,
                9000,
                "Example",
                "Example-2" if same_gift else f"Example-{actor}",
                actor,
                [],
                1,
                1,
                owner_id=types.PeerUser(actor),
                craft_chance_permille=125,
                crafted=actor == 3,
            )
            return SimpleNamespace(
                gifts=[types.SavedStarGift(datetime.now(UTC), gift)], count=1, next_offset=None
            )

    async def advance(seconds):
        ticks[0] += seconds

    async def watch(hunt, path, snapshot, result, *, seconds):
        watches.append(hunt.summary())
        assert seconds <= 90
        ticks[0] += seconds
        raise TimeoutError

    actual_reader = script.Reader

    def reader(client, store, **kwargs):
        assert kwargs["budget"] == 150 and kwargs["max_attempts"] == 1
        return actual_reader(client, store, clock=lambda: ticks[0], sleep=advance, **kwargs)

    client = Client()
    monkeypatch.setattr(script, "client_for", lambda c: client)
    monkeypatch.setattr(script, "Reader", reader)
    monkeypatch.setattr(
        script,
        "time",
        SimpleNamespace(monotonic=lambda: ticks[0], time=lambda: datetime.now(UTC).timestamp()),
    )
    monkeypatch.setattr(script.asyncio, "sleep", advance)
    monkeypatch.setattr(script, "_watch", watch)
    path = folder / "trial.sqlite3"
    result = asyncio.run(
        script.run(config, channel="PodarokDurovaChat", database=str(path), seconds=600)
    )
    assert result["status"] == "deadline" and result["authors_sampled"] == 3
    assert profile_reads == [2, 3, 4] and len(watches) == 2
    assert all(b - a >= 60 for a, b in zip(source_starts, source_starts[1:], strict=False))
    assert client.connects == client.disconnects == 1
    assert result["cohorts_started"] == 2 and result["notifications_sent"] == 0
    assert result["distinct_baseline_inputs"] == (1 if same_gift else 2)
    assert result["cohort_deadlines"] == 2
    assert result["verified_fresh_intervals"] == 0 and result["database_check"] == "ok"
    assert result["craft_time"] is None and result["global_recall"] is None
    with Store(config.database) as main:
        assert (
            main.events() == []
            and main.db.execute("select count(*) from snapshots").fetchone()[0] == 0
        )
    with Store(path) as experiment:
        assert experiment.pending_events() == []


@pytest.mark.parametrize("phase", ["selection", "watch"])
def test_interrupted_round_keeps_completed_metrics(script, tmp_path, monkeypatch, phase):
    from craft_hunter.storage import Store
    from craft_hunter.transport import BudgetExhausted

    result = {
        "source_rounds": 0,
        "authors_sampled": 0,
        "cohorts_started": 0,
        "selected_inputs_total": 0,
        "verified_transitions": 0,
        "verified_fresh_intervals": 0,
        "disappearances_unknown": 0,
        "failures": {},
        "rounds": [],
    }

    async def source(reader, channel, info):
        info["eligible_actual_authors"] = 2
        return [types.InputPeerUser(2, 22), types.InputPeerUser(3, 33)]

    async def select(reader, peers, info):
        info["profiles_sampled"].append({"owned_unique": 1})
        if phase == "selection":
            raise BudgetExhausted
        info.update(selected_profiles=1, selected_initial_inputs=1)
        return [(1, peers[0])], {2: (object(), 0, 0)}

    class Hunt:
        counts = {
            "verified_transitions": 1,
            "verified_fresh_intervals": 1,
            "disappearances_unknown": 0,
        }
        failures = {}

        def __init__(self, *a, **k):
            self.last_read = {}
            self.entries = {}

        def _page(self, *a):
            return {}

        async def _process(self, *a):
            pass

        def summary(self):
            return {"counts": self.counts}

    async def watch(*a, **k):
        raise BudgetExhausted

    monkeypatch.setattr(script, "_source", source)
    monkeypatch.setattr(script, "_select", select)
    monkeypatch.setattr(script, "ProfileHunt", Hunt)
    monkeypatch.setattr(script, "_watch", watch)
    with Store(tmp_path / "experiment.sqlite3") as store, pytest.raises(BudgetExhausted):
        asyncio.run(
            script._rolling(
                object(),
                store,
                tmp_path / "trial.sqlite3",
                result,
                lambda: result,
                channel="PodarokDurovaChat",
                seconds=600,
            )
        )
    assert result["authors_sampled"] == 1
    if phase == "watch":
        assert result["verified_fresh_intervals"] == 1


def test_network_timeout_is_not_a_successful_deadline(script, tmp_path, monkeypatch):
    from craft_hunter import transition_hunt

    folder = tmp_path / "secure-discovery"
    folder.mkdir()
    guard = transition_hunt.experiment_path
    monkeypatch.setattr(transition_hunt, "experiment_path", lambda c, p: guard(c, p, root=folder))
    monkeypatch.setattr(script, "restrict_directory", lambda p: None)

    class Client:
        disconnected = False

        async def connect(self):
            raise TimeoutError

        async def disconnect(self):
            self.disconnected = True

    client = Client()
    monkeypatch.setattr(script, "client_for", lambda c: client)
    result = asyncio.run(
        script.run(
            Config(vault=str(tmp_path / "vault"), database=str(tmp_path / "main.sqlite3")),
            channel="PodarokDurovaChat",
            database=str(folder / "timeout.sqlite3"),
        )
    )
    assert result["status"] == "timed_out" and result["error_type"] == "TimeoutError"
    assert result["source_rounds"] == 0 and result["explicit_rpc_count"] == 0
    assert client.disconnected and result["database_check"] == "ok"
