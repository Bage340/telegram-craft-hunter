import asyncio
import http.client
import io
import time
import urllib.error
from dataclasses import replace

from craft_hunter.config import Config
from craft_hunter.notifications import BotNotifier
from craft_hunter.storage import Store


def test_malformed_429_keeps_conservative_cooldown(tmp_path, monkeypatch):
    def fail(*_, **__):
        raise urllib.error.HTTPError("unused", 429, "limit", {}, io.BytesIO(b"invalid"))

    monkeypatch.setattr("urllib.request.urlopen", fail)
    with Store(tmp_path / "db") as db:
        before = time.time()
        assert asyncio.run(BotNotifier(Config(), db).send_text("test"))[0] == "pending"
        assert db.get_state("bot_until") >= before + 3600


def test_truncated_429_is_handled_without_replay(tmp_path, monkeypatch):
    class Truncated(io.BytesIO):
        def read(self, *_):
            raise http.client.IncompleteRead(b"")

    def fail(*_, **__):
        raise urllib.error.HTTPError("unused", 429, "limit", {}, Truncated())

    monkeypatch.setattr("urllib.request.urlopen", fail)
    with Store(tmp_path / "db") as db:
        assert asyncio.run(BotNotifier(Config(), db).send_text("test"))[0] == "pending"


def test_bot_network_ambiguity_is_not_retried_or_logged(tmp_path, monkeypatch, capsys):
    def fail(*_, **__):
        raise urllib.error.URLError("private-token-would-be-here")

    monkeypatch.setattr("urllib.request.urlopen", fail)
    with Store(tmp_path / "db") as db:
        notifier = BotNotifier(Config(), db)
        assert notifier._send("test") == ("uncertain", "send_not_acknowledged")
        assert "private-token" not in capsys.readouterr().out


def test_bot_429_persists_cooldown(tmp_path, monkeypatch):
    def fail(*_, **__):
        raise urllib.error.HTTPError(
            "unused", 429, "limit", {}, io.BytesIO(b'{"parameters":{"retry_after":7}}')
        )

    monkeypatch.setattr("urllib.request.urlopen", fail)
    with Store(tmp_path / "db") as db:
        notifier = BotNotifier(replace(Config(), bot_chat_id="1"), db)
        gift = type(
            "Gift",
            (),
            {
                "slug": "Synthetic-1",
                "id": "1",
                "title": "Test",
                "owner": {"status": "hidden"},
                "attributes": [],
            },
        )()
        status, error = asyncio.run(notifier(gift, {"detected_at": 1, "kind": "test"}))
        assert (status, error) == ("pending", "rate_limited")
        assert db.get_state("bot_until") > 0
