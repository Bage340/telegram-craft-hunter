import asyncio
import time
from datetime import UTC, datetime

import pytest
from telethon import types

from craft_hunter.dedicated_bot import (
    BotIdentity,
    DedicatedBotTransport,
    extract_creation_token,
    validate_destination,
)
from craft_hunter.storage import Store


def test_private_botfather_sender_may_be_omitted_but_outgoing_is_rejected():
    from craft_hunter.bot_setup import creation_message

    incoming = types.Message(
        id=1, peer_id=types.PeerUser(93372553), date=datetime.now(UTC), message="fixture", out=False
    )
    assert creation_message(incoming) is True
    incoming.out = True
    assert creation_message(incoming) is False
    incoming.out = False
    incoming.from_id = types.PeerUser(123)
    assert creation_message(incoming) is False
    incoming.from_id = None
    incoming.peer_id = types.PeerUser(123)
    assert creation_message(incoming) is False


def test_dedicated_token_vault_is_encrypted_and_never_overwrites(tmp_path):
    from craft_hunter.bot_setup import load_identity, save_identity

    token = "12345:" + "x" * 30
    p = tmp_path / "secure-bot" / "bot.dpapi"
    b = BotIdentity("Craft_Hunter_bot", token, 77)
    save_identity(p, b)
    assert token.encode() not in p.read_bytes()
    assert load_identity(p) == b
    with pytest.raises(ValueError):
        save_identity(p, b)


def test_only_exact_new_bot_creation_message_can_supply_token():
    token = "12345:" + "x" * 30
    msg = {"text": "Done: t.me/Craft_Hunter_bot\n" + token, "at": time.time()}
    assert extract_creation_token([msg], "Craft_Hunter_bot", since=time.time() - 60) == token
    with pytest.raises(ValueError):
        extract_creation_token([msg], "Different_bot", since=0)
    with pytest.raises(ValueError):
        extract_creation_token([msg, msg], "Craft_Hunter_bot", since=0)
    with pytest.raises(ValueError):
        extract_creation_token([msg], "Craft_Hunter_bot", since=time.time() + 10)


def test_bot_token_not_exposed_and_destinations_are_pinned():
    b = BotIdentity("Craft_Hunter_bot", "12345:" + "x" * 30, 77)
    assert "x" * 30 not in repr(b)
    assert validate_destination(b, "sendMessage", {"chat_id": 77}) is None
    with pytest.raises(ValueError):
        validate_destination(b, "sendMessage", {"chat_id": 88})
    with pytest.raises(ValueError):
        validate_destination(b, "sendMessage", {"chat_id": True})


def test_project_identity_and_canonical_botfather_link_are_mandatory():
    token = "12345:" + "x" * 30
    with pytest.raises(ValueError):
        BotIdentity("Different_bot", token, 77)
    with pytest.raises(ValueError):
        extract_creation_token(
            [{"text": "https://evil-t.me/Craft_Hunter_bot " + token, "at": 100}],
            "Craft_Hunter_bot",
            since=0,
        )


def test_reverification_revokes_old_authority_and_malformed_429_pauses(tmp_path):
    async def scenario():
        with Store(tmp_path / "db") as db:
            t = DedicatedBotTransport(BotIdentity("Craft_Hunter_bot", "12345:" + "x" * 30, 77), db)
            t.verified = True
            t._request = lambda *args: {
                "ok": True,
                "result": {"id": 12345, "is_bot": True, "username": "wrong"},
            }
            with pytest.raises(ValueError):
                await t.verify_identity()
            assert t.verified is False
            t._request = lambda *args: {"error_code": 429, "parameters": None}
            await t.call("getMe", {})
            assert db.get_state(t.gate) > time.time() + 3500

    asyncio.run(scenario())


def test_long_poll_http_timeout_exceeds_server_hold(tmp_path, monkeypatch):
    import io

    captured = []

    class Opener:
        def open(self, request, *, timeout):
            captured.append(timeout)
            return io.BytesIO(b'{"ok":true,"result":[]}')

    monkeypatch.setattr("urllib.request.build_opener", lambda *args: Opener())
    with Store(tmp_path / "db") as db:
        t = DedicatedBotTransport(BotIdentity("Craft_Hunter_bot", "12345:" + "x" * 30, 77), db)
        t._request("getUpdates", {"timeout": 30})
    assert captured == [45]


def test_guard_is_rechecked_inside_worker_before_http_dispatch(tmp_path, monkeypatch):
    import craft_hunter.dedicated_bot as native

    current, dispatched, guard_times = [29.5], [], []

    async def queued_worker(function, *args):
        current[0] += 1
        return function(*args)

    async def no_sleep(_):
        return

    def guard():
        guard_times.append(current[0])
        return current[0] <= 30

    monkeypatch.setattr(native.asyncio, "to_thread", queued_worker)
    monkeypatch.setattr(native.asyncio, "sleep", no_sleep)
    with Store(tmp_path / "db") as store:
        transport = DedicatedBotTransport(
            BotIdentity("Craft_Hunter_bot", "22:" + "x" * 30, 11), store
        )
        transport.verified = True
        transport._request = lambda *args: dispatched.append(args)
        with pytest.raises(ValueError, match="dispatch_guard_rejected"):
            asyncio.run(transport.call_guarded("sendMessage", {"chat_id": 11}, guard))
    assert guard_times == [29.5, 30.5]
    assert dispatched == []


def test_long_getupdates_does_not_block_guarded_delivery(tmp_path, monkeypatch):
    import threading

    from craft_hunter.dedicated_bot import BotIdentity, DedicatedBotTransport
    from craft_hunter.storage import Store

    started, finish = threading.Event(), threading.Event()
    calls = []

    def request(method, parameters):
        calls.append(method)
        if method == "getUpdates":
            started.set()
            assert finish.wait(4)
        return {"ok": True, "result": []}

    async def run():
        with Store(tmp_path / "db") as store:
            transport = DedicatedBotTransport(
                BotIdentity("Craft_Hunter_bot", "22:" + "x" * 30, 11), store
            )
            transport.verified = True
            monkeypatch.setattr(transport, "_request", request)
            listening = asyncio.create_task(transport.call("getUpdates", {"timeout": 30}))
            try:
                assert await asyncio.to_thread(started.wait, 1)
                await asyncio.wait_for(
                    transport.call_guarded("sendMessage", {"chat_id": 11}, lambda: True),
                    timeout=2.5,
                )
                assert not listening.done()
                assert calls == ["getUpdates", "sendMessage"]
            finally:
                finish.set()
                await listening

    asyncio.run(run())


@pytest.mark.parametrize(
    "description,expected",
    [
        ("Bad Request: message to edit not found", "edit_target_missing"),
        ("Bad Request: message is not modified", None),
        ("Bad Request: chat not found", None),
    ],
)
def test_transport_exposes_only_sanitized_missing_edit_target(
    tmp_path, monkeypatch, description, expected
):
    import io
    import json
    from urllib.error import HTTPError

    class Opener:
        def open(self, request, *, timeout):
            body = json.dumps({"ok": False, "error_code": 400, "description": description}).encode()
            raise HTTPError(request.full_url, 400, "invalid", None, io.BytesIO(body))

    monkeypatch.setattr("urllib.request.build_opener", lambda *_args: Opener())
    with Store(tmp_path / "db") as db:
        t = DedicatedBotTransport(BotIdentity("Craft_Hunter_bot", "12345:" + "x" * 30, 77), db)
        response = t._request("editMessageText", {"chat_id": 77, "message_id": 42})
    assert response.get("category") == expected
    assert "description" not in response
