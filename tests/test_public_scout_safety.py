import asyncio
import sqlite3

import pytest

from craft_hunter.config import Config
from craft_hunter.public_scout import experiment_path


def test_experiment_path_cannot_target_control_or_general_directory(tmp_path):
    allowed = tmp_path / "app" / "data" / "secure-discovery"
    allowed.mkdir(parents=True)
    config = Config(
        database=str(tmp_path / "main.sqlite3"), control_database=str(tmp_path / "bot.sqlite3")
    )
    for path in (config.database, config.control_database, tmp_path / "desktop" / "test.sqlite3"):
        with pytest.raises(ValueError):
            experiment_path(config, path, root=allowed)
    assert experiment_path(config, allowed / "new.sqlite3", root=allowed) == allowed / "new.sqlite3"


def test_existing_unmarked_or_hardlinked_database_is_rejected_before_open_for_writes(tmp_path):
    allowed = tmp_path / "discovery"
    allowed.mkdir()
    protected = tmp_path / "main.sqlite3"
    with sqlite3.connect(protected) as db:
        db.execute("create table must_preserve(value)")
    alias = allowed / "alias.sqlite3"
    alias.hardlink_to(protected)
    config = Config(database=str(protected))
    with pytest.raises(ValueError):
        experiment_path(config, alias, root=allowed)
    unrelated = allowed / "unrelated.sqlite3"
    with sqlite3.connect(unrelated) as db:
        db.execute("create table user_data(value)")
    before = unrelated.read_bytes()
    with pytest.raises(ValueError):
        experiment_path(config, unrelated, root=allowed)
    assert unrelated.read_bytes() == before


def test_reference_and_service_verifications_share_one_inspection_cap(tmp_path, monkeypatch):
    from telethon import types

    import craft_hunter.public_scout as scout
    from craft_hunter.public_posts import store_references

    calls, cycle_waits = [], []

    class Client:
        def add_event_handler(self, *_):
            pass

        def remove_event_handler(self, *_):
            pass

        async def connect(self):
            pass

        async def disconnect(self):
            pass

        async def __call__(self, _):
            return [types.User(9, is_self=True)]

    class Monitor:
        def __init__(self, *args):
            pass

        def stage_update(self, _):
            pass

        async def verify_candidate(self, _):
            calls.append("service")

    async def query(reader, store, tag, *, source):
        store_references(
            store,
            [
                {
                    "source_kind": "public_post",
                    "peer_type": "channel",
                    "peer_id": 11,
                    "object_id": 7,
                    "slug": "Example-1",
                    "quoted": False,
                    "published_at": 100,
                    "observed_at": 200,
                    "username": "public_source",
                    "source_url": "https://t.me/public_source/7",
                    "offset_utf16": 0,
                    "length_utf16": 20,
                }
            ],
        )
        return {"status": "ok", "refs": [], "publishers": []}

    async def inspect(*_):
        calls.append("reference")
        return {"slug": "Example-1", "crafted": False, "burned": False, "observed_at": 0}

    async def sleep(delay):
        cycle_waits.append(delay)

    monkeypatch.setattr(scout, "project_root", lambda: tmp_path)
    monkeypatch.setattr(scout, "restrict_directory", lambda p: p.mkdir(parents=True, exist_ok=True))
    monkeypatch.setattr(scout, "client_for", lambda _: Client())
    monkeypatch.setattr(scout, "Monitor", Monitor)
    monkeypatch.setattr(scout, "search_once", query)
    monkeypatch.setattr(scout, "inspect_reference", inspect)
    monkeypatch.setattr(scout.Store, "candidates", lambda _: [{"key": "one"}, {"key": "two"}])
    monkeypatch.setattr(scout.asyncio, "sleep", sleep)
    config = Config(database=str(tmp_path / "main.sqlite3"), vault=str(tmp_path / "account.dpapi"))
    result = asyncio.run(
        scout.run(
            config,
            hashtags=["craft"],
            cycles=5,
            source="posts",
            database=tmp_path / "data/secure-discovery/scout.sqlite3",
            profiles=0,
            inspections=3,
        )
    )
    assert calls == ["reference", "service", "service"]
    assert result["direct_gift_reads"] == 3 and result["candidate_verifications"] == 2
    assert cycle_waits == [30] * 4
