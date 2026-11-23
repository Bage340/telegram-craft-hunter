import asyncio
import json

import pytest
from telethon import errors, functions
from test_profile_hunt import FakeReader, hunt_for, raw

from craft_hunter import profile_continuity
from craft_hunter.storage import Store
from craft_hunter.transport import BudgetExhausted


def test_probe_cycle_cap_is_shared_across_both_profiles(tmp_path):
    from telethon import types

    from craft_hunter.profile_hunt import ProfileHunt

    async def scenario(store):
        reader = FakeReader()
        hunt = ProfileHunt(store, reader, [types.InputPeerUser(2, 22), types.InputPeerUser(3, 33)])
        hunt.probe_missing = True
        for actor in (2, 3):
            gifts = [raw(actor * 10 + i, owner=actor) for i in range(3)]
            for gift in gifts:
                reader.direct[gift["slug"]] = gift
            await hunt._process(
                actor,
                hunt._page(
                    type(
                        "Page",
                        (),
                        dict(gifts=[{"gift": g} for g in gifts], count=3, next_offset=None),
                    )(),
                    actor,
                    1000,
                ),
            )
        reader.rows = []
        await hunt.cycle(now=30, wall=1030)
        assert hunt.counts["missing_probe_attempts"] == 2

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_second_direct_mismatch_never_confirms_first_crafted(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        reader.rows = [raw(1)]
        hunt = hunt_for(store, reader)
        hunt.probe_missing = True
        await hunt.cycle(now=0, wall=1000)
        reader.rows = []
        original = reader.call
        count = 0

        async def call(request):
            nonlocal count
            if type(request) is functions.payments.GetUniqueStarGiftRequest:
                count += 1
                return {"gift": raw(1, crafted=count == 1), "users": [], "chats": []}
            return await original(request)

        reader.call = call
        await hunt.cycle(now=30, wall=1030)
        assert count == 2 and not store.events() and hunt.counts["verified_transitions"] == 0

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_missing_proof_does_not_relabel_earlier_failed_profile_candidate(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        reader.rows = [raw(1)]
        hunt = hunt_for(store, reader)
        hunt.probe_missing = True
        await hunt.cycle(now=0, wall=1000)
        reader.rows = [raw(1, crafted=True)]
        reader.direct["Example-1"] = OSError("temporary")
        await hunt.cycle(now=30, wall=1030)
        assert hunt.pending[(2, "Example-1")].at == 1030
        reader.rows = []
        reader.direct["Example-1"] = raw(1, crafted=True)
        await hunt.cycle(now=60, wall=1060)
        (event,) = store.events()
        proof = store.get_state("transition_evidence:" + event["event_key"])
        assert proof["direct_first_crafted"]["observed_at"] == 1060

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_absent_input_confirmed_by_two_direct_reads_without_fake_profile_proof(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        reader.rows = [raw(1)]
        hunt = hunt_for(store, reader)
        hunt.probe_missing = True
        await hunt.cycle(now=0, wall=1000)
        reader.rows = []
        reader.direct["Example-1"] = raw(1, crafted=True, owner=None)
        await hunt.cycle(now=30, wall=1030)
        (event,) = store.events()
        assert event["kind"] == "confirmed_transition" and event["delivery"] == "disabled"
        assert event["craft_time"] is None and event["window_start"] == 1000
        proof = store.get_state("transition_evidence:" + event["event_key"])
        assert proof["first_crafted_source"] == "direct_disappearance_probe"
        assert "profile_first_crafted" not in proof and "direct_first_crafted" in proof
        assert proof["direct_owner_matches_profile"] is None and not proof["contact_checked"]
        assert hunt.counts["verified_fresh_intervals"] == 1
        assert len(reader.requests) == 4
        await hunt.cycle(now=60, wall=1060)
        assert len(store.events()) == 1 and len(reader.requests) == 5

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


@pytest.mark.parametrize(
    "kind", ["ordinary", "burned", "wrong_id", "wrong_type", "wrong_slug", "error"]
)
def test_missing_not_success_or_unmatched_direct_never_creates_event(tmp_path, kind):
    async def scenario(store):
        reader = FakeReader()
        reader.rows = [raw(1)]
        hunt = hunt_for(store, reader)
        hunt.probe_missing = True
        await hunt.cycle(now=0, wall=1000)
        candidate = raw(1, crafted=kind != "ordinary", burned=kind == "burned")
        if kind == "wrong_id":
            candidate["id"] += 1
        if kind == "wrong_type":
            candidate["gift_id"] += 1
        if kind == "wrong_slug":
            candidate["slug"] = "Example-99"
        reader.direct["Example-1"] = OSError("private text") if kind == "error" else candidate
        reader.rows = []
        await hunt.cycle(now=30, wall=1030)
        assert not store.events() and hunt.counts["verified_transitions"] == 0
        assert hunt.counts["missing_probe_attempts"] == 1 and len(reader.requests) == 3
        assert "private text" not in json.dumps(hunt.summary())

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_defaults_and_unobserved_or_unsupported_rows_never_probe(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        reader.rows = [raw(1)]
        hunt = hunt_for(store, reader)
        await hunt.cycle(now=0, wall=1000)
        reader.rows = []
        await hunt.cycle(now=30, wall=1030)
        hunt.probe_missing = True
        await hunt.cycle(now=60, wall=1060)
        unsupported = raw(2)
        unsupported["craft_chance_permille"] = None
        reader.rows = [unsupported, raw(3, crafted=True), raw(4, burned=True)]
        await hunt.cycle(now=90, wall=1090)
        reader.rows = []
        await hunt.cycle(now=120, wall=1120)
        assert not any(
            type(r) is functions.payments.GetUniqueStarGiftRequest for r in reader.requests
        )

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_missing_probe_caps_and_reappearance_do_not_repeat_probes(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        reader.rows = [raw(i) for i in range(1, 11)]
        reader.direct = {f"Example-{i}": raw(i) for i in range(1, 11)}
        hunt = hunt_for(store, reader)
        hunt.probe_missing = True
        await hunt.cycle(now=0, wall=1000)
        for step in range(1, 7):
            reader.rows = []
            await hunt.cycle(now=step * 60 - 30, wall=1000 + step * 60 - 30)
            reader.rows = [raw(i) for i in range(1, 11)]
            await hunt.cycle(now=step * 60, wall=1000 + step * 60)
        probes = [
            r for r in reader.requests if type(r) is functions.payments.GetUniqueStarGiftRequest
        ]
        assert len(probes) == 8 and len({r.slug for r in probes}) == 8
        assert hunt.counts["missing_probe_capped"] > 0

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


def test_restored_disappearance_confirms_gap_but_never_fresh(tmp_path):
    async def scenario(store):
        reader = FakeReader()
        reader.rows = [raw(1)]
        hunt = hunt_for(store, reader)
        await hunt.cycle(now=0, wall=1000)
        restored, _ = profile_continuity.unpack(
            profile_continuity.pack(hunt, observer=1),
            store,
            reader,
            observer=1,
            source_channel=hunt.source_channel,
        )
        restored.probe_missing = True
        reader.rows = []
        reader.direct["Example-1"] = raw(1, crafted=True)
        await restored.cycle(now=30, wall=1030)
        assert restored.counts["verified_restart_gap_intervals"] == 1
        assert restored.counts["verified_fresh_intervals"] == 0

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))


@pytest.mark.parametrize(
    "failure", [BudgetExhausted(), errors.FloodWaitError(None, 5), asyncio.CancelledError()]
)
def test_missing_probe_gate_and_cancellation_propagate(tmp_path, failure):
    async def scenario(store):
        reader = FakeReader()
        reader.rows = [raw(1)]
        hunt = hunt_for(store, reader)
        hunt.probe_missing = True
        await hunt.cycle(now=0, wall=1000)
        reader.rows = []
        reader.direct["Example-1"] = failure
        original = reader.call

        async def call(request):
            if type(request) is functions.payments.GetUniqueStarGiftRequest:
                raise failure
            return await original(request)

        reader.call = call
        with pytest.raises(type(failure)):
            await hunt.cycle(now=30, wall=1030)
        assert not store.events()

    with Store(tmp_path / "db") as store:
        asyncio.run(scenario(store))
