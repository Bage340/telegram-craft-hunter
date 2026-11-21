"""Research CLI must preserve the shared gate and stop an empty cohort."""

import asyncio
import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from telethon import functions, types

from craft_hunter.config import Config
from craft_hunter.storage import Store


def test_public_script_requires_protected_session_before_any_side_effect(tmp_path, monkeypatch):
    script = Path(__file__).parents[1] / "scripts/public_profile_hunt.py"
    spec = importlib.util.spec_from_file_location("public_profile_preflight", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def forbidden(*args, **kwargs):
        pytest.fail("No paths, ACL or client work before protected-session validation")

    monkeypatch.setattr(module, "_fresh_path", forbidden)
    monkeypatch.setattr(module, "restrict_directory", forbidden)
    monkeypatch.setattr(module, "client_for", forbidden)
    config = Config(vault="", database=str(tmp_path / "main.sqlite3"))
    with pytest.raises(ValueError, match="protected session"):
        asyncio.run(module.run(config, channel="tonnel_chat", database="unused.sqlite3"))


@pytest.mark.parametrize("seconds", [0, -1, 3601, True, 1.5])
def test_public_script_rejects_unbounded_duration_before_side_effects(
    tmp_path, monkeypatch, seconds
):
    script = Path(__file__).parents[1] / "scripts/public_profile_hunt.py"
    spec = importlib.util.spec_from_file_location("duration_preflight", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def forbidden(*args, **kwargs):
        pytest.fail("Invalid duration must not reach paths or Telegram")

    monkeypatch.setattr(module, "_fresh_path", forbidden)
    config = Config(vault=str(tmp_path / "vault"), database=str(tmp_path / "main.sqlite3"))
    with pytest.raises(ValueError, match="30.*3600"):
        asyncio.run(
            module.run(config, channel="tonnel_chat", database="unused.sqlite3", seconds=seconds)
        )


@pytest.mark.parametrize(
    "has_input,seconds,intent,query,channel",
    [
        (False, 600, False, None, "tonnel_chat_ru"),
        (True, 600, False, None, "tonnel_chat_ru"),
        (True, 3600, False, None, "tonnel_chat_ru"),
        (False, 600, True, None, "tonnel_chat_ru"),
        (True, 600, True, None, "tonnel_chat_ru"),
        (True, 600, True, "mask", "tonnel_chat_ru"),
        (True, 600, True, None, "PodarokDurovaChat"),
    ],
)
def test_public_source_script_preserves_main_and_source(
    tmp_path, monkeypatch, has_input, seconds, intent, query, channel
):
    from craft_hunter import transition_hunt

    script = Path(__file__).parents[1] / "scripts/public_profile_hunt.py"
    spec = importlib.util.spec_from_file_location("public_profile_script", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    folder = tmp_path / "secure-discovery"
    path = folder / "public.sqlite3"
    config = Config(vault=str(tmp_path / "vault"), database=str(tmp_path / "main.sqlite3"))
    guard = transition_hunt.experiment_path
    monkeypatch.setattr(transition_hunt, "experiment_path", lambda c, p: guard(c, p, root=folder))
    monkeypatch.setattr(module, "restrict_directory", lambda p: p.mkdir(exist_ok=True))
    ticks, calls = [0], []

    class Client:
        disconnected = False

        async def connect(self):
            pass

        async def disconnect(self):
            self.disconnected = True

        async def __call__(self, request):
            calls.append(type(request).__name__)
            if type(request) is functions.users.GetUsersRequest:
                return [types.User(1, is_self=True)]
            if type(request) is functions.contacts.ResolveUsernameRequest:
                assert request.username == channel
                return SimpleNamespace(
                    peer=types.PeerChannel(10),
                    chats=[
                        types.Channel(
                            10,
                            "Source",
                            types.ChatPhotoEmpty(),
                            datetime.now(UTC),
                            username=channel,
                            access_hash=20,
                            megagroup=True,
                        )
                    ],
                )
            if type(request) in (
                functions.messages.GetHistoryRequest,
                functions.messages.SearchRequest,
            ):
                if intent:
                    assert type(request) is functions.messages.SearchRequest
                    assert request.q == (query or "крафт") and request.min_date > 0
                    assert not hasattr(request, "allow_paid_stars")
                else:
                    assert type(request) is functions.messages.GetHistoryRequest
                assert request.limit == (20 if intent else 50) and request.peer.channel_id == 10
                return SimpleNamespace(
                    messages=[
                        types.Message(
                            1,
                            types.PeerChannel(10),
                            datetime.now(UTC),
                            "public",
                            from_id=types.PeerUser(2),
                        )
                    ],
                    users=[types.User(2, access_hash=22)],
                )
            assert type(request) is functions.payments.GetSavedStarGiftsRequest
            assert request.peer.user_id == 2 and request.limit == 50
            gifts = []
            if has_input:
                gift = types.StarGiftUnique(
                    101,
                    5775966332847654507,
                    "Example",
                    "Example-1",
                    1,
                    [],
                    1,
                    1,
                    owner_id=types.PeerUser(2),
                    craft_chance_permille=125,
                )
                gifts = [types.SavedStarGift(date=datetime.now(UTC), gift=gift)]
            return SimpleNamespace(gifts=gifts, count=len(gifts), next_offset=None)

    async def advance(seconds):
        ticks[0] += seconds

    actual_reader = module.Reader

    def reader(rpc, store, **kwargs):
        assert kwargs["budget"] == (95 if seconds <= 600 else 300)
        assert kwargs["max_attempts"] == 1
        return actual_reader(rpc, store, clock=lambda: ticks[0], sleep=advance, **kwargs)

    client = Client()

    async def watch_deadline(seconds):
        raise TimeoutError

    monkeypatch.setattr(module, "client_for", lambda c: client)
    monkeypatch.setattr(module, "Reader", reader)
    monkeypatch.setattr(module.asyncio, "sleep", watch_deadline)
    result = asyncio.run(
        module.run(
            config,
            channel=channel,
            database=str(path),
            seconds=seconds,
            intent=intent,
            query=query,
        )
    )
    assert result["status"] == ("deadline" if has_input else "no_ordinary_inputs")
    assert result["source_channel"] == channel
    assert result["seconds_requested"] == seconds
    assert result["source_mode"] == ("craft_related_search" if intent else "latest_history")
    assert result["selected_profiles"] == int(has_input) and result["explicit_rpc_count"] == 4
    assert client.disconnected and result["database_check"] == "ok"
    assert calls == [
        "GetUsersRequest",
        "ResolveUsernameRequest",
        "SearchRequest" if intent else "GetHistoryRequest",
        "GetSavedStarGiftsRequest",
    ]
    with Store(config.database) as gates:
        assert gates.events() == []
        assert gates.db.execute("select count(*) from snapshots").fetchone()[0] == 0
    with Store(path) as experiment:
        assert experiment.db.execute("select count(*) from snapshots").fetchone()[0] == int(
            has_input
        )
        assert experiment.events() == []
