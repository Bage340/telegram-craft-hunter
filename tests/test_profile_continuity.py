import asyncio
import json
import os
from copy import deepcopy

import pytest
from telethon import types
from test_profile_hunt import FakeReader, raw

from craft_hunter import profile_continuity
from craft_hunter.profile_hunt import ProfileHunt
from craft_hunter.storage import Store


def make_hunt(store, reader):
    return ProfileHunt(
        store,
        reader,
        [types.InputPeerUser(2, 9191919191919191)],
        source_channel="PodarokDurovaChat",
    )


def seeded(store):
    reader = FakeReader()
    reader.rows = [raw(1), raw(2, crafted=True)]
    hunt = make_hunt(store, reader)
    asyncio.run(hunt.cycle(now=0, wall=1000))
    return reader, hunt


def test_checkpoint_restores_raw_owned_baseline_and_forces_first_read(tmp_path):
    with Store(tmp_path / "exp.sqlite3") as store:
        reader, hunt = seeded(store)
        payload = profile_continuity.pack(hunt, observer=1)
        restored, stats = profile_continuity.unpack(
            payload, store, reader, observer=1, source_channel="PodarokDurovaChat"
        )
        assert restored.peers[0].access_hash == 9191919191919191
        assert restored.entries[2]["Example-1"].at == 1000
        assert restored.entries[2]["Example-1"].raw["craft_chance_permille"] == 125
        assert not restored.entries[2]["Example-1"].continuity_verified
        assert restored.last_read == {} and stats["restored_observations"] == 2


@pytest.mark.parametrize("change", ["observer", "source_channel", "database", "version"])
def test_checkpoint_identity_bindings_fail_before_mutation(tmp_path, change):
    with Store(tmp_path / "exp.sqlite3") as store:
        reader, hunt = seeded(store)
        payload = profile_continuity.pack(hunt, observer=1)
        payload[change] = "wrong"
        before = store.db.execute("SELECT count(*) FROM snapshots").fetchone()[0]
        with pytest.raises(ValueError):
            profile_continuity.unpack(
                payload, store, reader, observer=1, source_channel="PodarokDurovaChat"
            )
        assert store.db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == before


def test_stale_checkpoint_rows_discarded_instead_of_inventing_before(tmp_path):
    with Store(tmp_path / "exp.sqlite3") as store:
        reader, hunt = seeded(store)
        payload = profile_continuity.pack(hunt, observer=1)
        store.db.execute("DELETE FROM snapshots WHERE slug='Example-1'")
        restored, stats = profile_continuity.unpack(
            payload, store, reader, observer=1, source_channel="PodarokDurovaChat"
        )
        assert "Example-1" not in restored.entries[2]
        assert stats["discarded_observations"] == 1


def test_first_restored_crafted_is_real_transition_but_not_fresh(tmp_path):
    async def scenario(store):
        reader, hunt = seeded_async(store)
        await hunt.cycle(now=0, wall=1000)
        payload = profile_continuity.pack(hunt, observer=1)
        restored, _ = profile_continuity.unpack(
            payload, store, reader, observer=1, source_channel="PodarokDurovaChat"
        )
        reader.rows = [raw(1, crafted=True)]
        reader.direct["Example-1"] = raw(1, crafted=True)
        await restored.cycle(now=10, wall=1010)
        assert restored.counts["verified_transitions"] == 1
        assert restored.counts["verified_fresh_intervals"] == 0
        assert restored.counts["verified_restart_gap_intervals"] == 1
        event = next(e for e in store.events() if e["kind"] == "confirmed_transition")
        proof = store.get_state("transition_evidence:" + event["event_key"])
        assert proof["freshness_status"] == "RESTART_GAP_UNKNOWN"
        assert event["delivery"] == "disabled"

    with Store(tmp_path / "exp.sqlite3") as store:
        asyncio.run(scenario(store))


def seeded_async(store):
    reader = FakeReader()
    reader.rows = [raw(1)]
    return reader, make_hunt(store, reader)


def test_new_ordinary_read_rearms_freshness_after_resume(tmp_path):
    async def scenario(store):
        reader, hunt = seeded_async(store)
        await hunt.cycle(now=0, wall=1000)
        payload = profile_continuity.pack(hunt, observer=1)
        restored, _ = profile_continuity.unpack(
            payload, store, reader, observer=1, source_channel="PodarokDurovaChat"
        )
        await restored.cycle(now=10, wall=1010)
        assert restored.entries[2]["Example-1"].continuity_verified
        reader.rows = [raw(1, crafted=True)]
        reader.direct["Example-1"] = raw(1, crafted=True)
        await restored.cycle(now=40, wall=1040)
        assert restored.counts["verified_fresh_intervals"] == 1
        await restored.cycle(now=70, wall=1070)
        assert len(store.events()) == 1

    with Store(tmp_path / "exp.sqlite3") as store:
        asyncio.run(scenario(store))


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_real_dpapi_sqlite_checkpoint_does_not_store_peer_hash_plaintext(tmp_path):
    with Store(tmp_path / "exp.sqlite3") as store:
        reader, hunt = seeded(store)
        profile_continuity.save(store, hunt, observer=1)
        encoded = store.get_state(profile_continuity.KEY)
        assert "9191919191919191" not in json.dumps(encoded)
        restored, _ = profile_continuity.load(
            store, reader, observer=1, source_channel="PodarokDurovaChat"
        )
        assert restored.peers[0].access_hash == 9191919191919191


def test_clock_guard_rejects_jump_before_returning_api_response():
    wall, mono = [1000.0], [0.0]

    async def call(_):
        wall[0] += 20
        mono[0] += 1
        return "must_not_be_processed"

    guard = profile_continuity.ClockGuard(wall=lambda: wall[0], mono=lambda: mono[0])
    with pytest.raises(profile_continuity.ClockChanged):
        asyncio.run(guard.call(type("Reader", (), {"call": staticmethod(call)})(), object()))


@pytest.mark.parametrize(
    "case",
    ["bool_hash", "zero_hash", "wrong_owner", "duplicate", "too_many", "future", "bool_time"],
)
def test_malformed_checkpoint_never_mutates_database(tmp_path, case):
    with Store(tmp_path / "exp.sqlite3") as store:
        reader, hunt = seeded(store)
        payload = profile_continuity.pack(hunt, observer=1)
        peer = payload["peers"][0]
        if case == "bool_hash":
            peer["access_hash"] = True
        elif case == "zero_hash":
            peer["access_hash"] = 0
        elif case == "wrong_owner":
            peer["observations"][0]["raw"]["owner_id"]["user_id"] = 3
        elif case == "duplicate":
            peer["observations"].append(deepcopy(peer["observations"][0]))
        elif case == "too_many":
            peer["observations"] *= 26
        elif case == "future":
            payload["saved_at"] = float("inf")
        elif case == "bool_time":
            peer["observations"][0]["observed_at"] = True
        before = [tuple(row) for row in store.db.execute("SELECT * FROM snapshots ORDER BY slug")]
        with pytest.raises(ValueError):
            profile_continuity.unpack(
                payload, store, reader, observer=1, source_channel="PodarokDurovaChat"
            )
        assert [
            tuple(row) for row in store.db.execute("SELECT * FROM snapshots ORDER BY slug")
        ] == before


def test_plaintext_or_corrupt_checkpoint_has_no_fallback(tmp_path):
    with Store(tmp_path / "exp.sqlite3") as store:
        store.set_state(profile_continuity.KEY, '{"peers":[]}')
        with pytest.raises(ValueError):
            profile_continuity.load(
                store, FakeReader(), observer=1, source_channel="PodarokDurovaChat"
            )
