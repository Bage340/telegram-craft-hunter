import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from telethon import types

from craft_hunter.config import Config


@pytest.fixture
def script(monkeypatch):
    folder = Path(__file__).parents[1] / "scripts"
    monkeypatch.syspath_prepend(str(folder))
    spec = importlib.util.spec_from_file_location(
        "passive_trial", folder / "passive_public_hunt.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("seconds", [True, 119, 601, 1.5])
def test_preflight_before_side_effects(script, monkeypatch, seconds):
    def forbidden(*a, **k):
        pytest.fail("No files or clients before validation")

    monkeypatch.setattr(script, "_fresh_path", forbidden, raising=False)
    with pytest.raises(ValueError):
        asyncio.run(
            script.run(
                Config(vault="protected"),
                channel="PodarokDurovaChat",
                database="unused",
                seconds=seconds,
            )
        )


def test_no_unprotected_or_unverified_source(script):
    for config, channel in [
        (Config(), "PodarokDurovaChat"),
        (Config(vault="protected"), "private"),
    ]:
        with pytest.raises(ValueError):
            asyncio.run(script.run(config, channel=channel, database="unused"))


def test_client_catchup_choice_is_explicit(monkeypatch):
    from craft_hunter import main

    captured = {}
    monkeypatch.setattr(main, "schema_check", lambda: {})
    monkeypatch.setattr(main, "TelegramClient", lambda *a, **k: captured.update(k))
    main.client_for(Config(api_id=1, api_hash="a" * 32, session="data/test"), catch_up=False)
    assert captured["catch_up"] is False
    main.client_for(Config(api_id=1, api_hash="a" * 32, session="data/test"))
    assert captured["catch_up"] is True


@pytest.mark.parametrize("bad_pts", [None, 0, True, 2**31])
def test_bootstrap_uses_native_pts_and_never_guesses(script, monkeypatch, bad_pts):
    async def observer(*a, **k):
        return {"id": 1}

    monkeypatch.setattr(script, "read_observer", observer)
    monkeypatch.setattr(script, "observer_is_current", lambda *a, **k: True)
    chat = types.Channel(
        10,
        "public",
        types.ChatPhotoEmpty(),
        None,
        megagroup=True,
        left=True,
        access_hash=20,
        username="PodarokDurovaChat",
    )
    responses = [
        types.contacts.ResolvedPeer(types.PeerChannel(10), [chat], []),
        types.messages.ChannelMessages(bad_pts, 0, [], [], [], []),
    ]
    calls = []

    async def call(request):
        calls.append(request)
        return responses.pop(0)

    with pytest.raises(ValueError, match="pts"):
        asyncio.run(script._bootstrap(SimpleNamespace(call=call), "PodarokDurovaChat"))
    assert len(calls) == 2


@pytest.mark.parametrize("failure", [OSError, TimeoutError, ValueError])
def test_source_failure_cancels_other_workers_and_removes_handler(
    script, monkeypatch, tmp_path, failure
):
    removed, cancelled = [], []

    async def bootstrap(*a):
        return types.InputChannel(10, 20), 123, 1, 10

    async def fail(*a):
        raise failure("Do not expose this text")

    async def worker(*a):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append(True)

    monkeypatch.setattr(script, "_bootstrap", bootstrap)
    monkeypatch.setattr(script, "_subscribe", fail)
    monkeypatch.setattr(script, "_profiles", worker)
    monkeypatch.setattr(script, "_services", worker)
    monkeypatch.setattr(script, "Monitor", lambda *a: None)
    client = SimpleNamespace(
        add_event_handler=lambda *a: None, remove_event_handler=lambda *a: removed.append(True)
    )
    result = {}
    with pytest.raises(failure):
        asyncio.run(
            script._experiment(
                SimpleNamespace(calls=0),
                None,
                client,
                Config(),
                result,
                tmp_path / "trial.sqlite3",
                "PodarokDurovaChat",
                120,
            )
        )
    assert removed == [True] and cancelled == [True, True]
    assert result["source_counts"] == {} and not result.get("verified_fresh_intervals")


def test_failure_at_deadline_is_not_silently_accepted(script, monkeypatch, tmp_path):
    clock = [0]
    real_sleep = asyncio.sleep

    async def step(_):
        await real_sleep(0)
        clock[0] = 121

    async def bootstrap(*a):
        return types.InputChannel(10, 20), 123, 1, 10

    async def fail(*a):
        raise ValueError("Invalid final public difference")

    async def worker(*a):
        await asyncio.Event().wait()

    monkeypatch.setattr(
        script, "time", SimpleNamespace(monotonic=lambda: clock[0], time=lambda: 1000)
    )
    monkeypatch.setattr(script.asyncio, "sleep", step)
    monkeypatch.setattr(script, "_bootstrap", bootstrap)
    monkeypatch.setattr(script, "_subscribe", fail)
    monkeypatch.setattr(script, "_profiles", worker)
    monkeypatch.setattr(script, "_services", worker)
    monkeypatch.setattr(script, "Monitor", lambda *a: None)
    client = SimpleNamespace(
        add_event_handler=lambda *a: None, remove_event_handler=lambda *a: None
    )
    with pytest.raises(ValueError, match="Invalid final public difference"):
        asyncio.run(
            script._experiment(
                SimpleNamespace(calls=0),
                None,
                client,
                Config(),
                {},
                tmp_path / "trial.sqlite3",
                "PodarokDurovaChat",
                120,
            )
        )


def test_too_long_resyncs_native_state_and_marks_gap_without_using_partial_messages(
    script, monkeypatch
):
    clock, calls = [0.0], []

    async def sleep(seconds):
        clock[0] += seconds

    monkeypatch.setattr(script, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(script.asyncio, "sleep", sleep)
    response = types.updates.ChannelDifferenceTooLong(
        dialog=None, messages=[object()], chats=[], users=[], final=True, timeout=30
    )

    async def call(request):
        calls.append(request)
        if len(calls) == 1:
            return response
        return types.messages.ChannelMessages(130, 0, [], [], [], [])

    def forbidden(*a, **k):
        pytest.fail("Partial TooLong messages must not be replayed as complete updates")

    result = {
        "renewal_completion_lateness_seconds": [],
        "difference_calls": 0,
        "server_timeouts": [],
    }
    asyncio.run(
        script._subscribe(
            SimpleNamespace(call=call),
            types.InputChannel(10, 20),
            123,
            SimpleNamespace(accept=forbidden),
            result,
            30,
        )
    )
    assert len(calls) == 2 and calls[0].limit == 100
    assert type(calls[1]) is script.functions.messages.GetHistoryRequest
    assert calls[1].peer.channel_id == 10 and calls[1].limit == 10
    assert result["coverage_gaps"] == 1 and result["source_coverage_complete"] is False
    assert result["native_pts_resyncs"] == 1


def test_initial_message_checkpoint_is_max_native_id_of_exact_source(script):
    from datetime import UTC, datetime

    messages = [
        types.Message(n, types.PeerChannel(peer), datetime.now(UTC), "")
        for n, peer in [(11, 10), (13, 10), (999, 20)]
    ]
    page = types.messages.ChannelMessages(123, 3, messages, [], [], [])
    assert script._initial_message_id(page, 10) == 13


@pytest.mark.parametrize(
    "messages", [[], [object()], [types.MessageEmpty(1, types.PeerChannel(10))]]
)
def test_initial_checkpoint_never_guessed_from_missing_or_non_native_rows(script, messages):
    with pytest.raises(ValueError, match="checkpoint"):
        script._initial_message_id(
            types.messages.ChannelMessages(123, len(messages), messages, [], [], []), 10
        )
