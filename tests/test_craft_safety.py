import asyncio
import json
import time
from dataclasses import replace

import pytest
from telethon import types
from test_engine import raw
from test_forum import TelegramFixture, router
from test_owner_policy import observer
from test_valuation import market, policy

from craft_hunter.contact_check import assess_contact
from craft_hunter.forum import CraftEligibility, ForumError
from craft_hunter.models import inspect_gift
from craft_hunter.owner_policy import assess_owner
from craft_hunter.owners import normalize_owner
from craft_hunter.storage import Store
from craft_hunter.valuation import GiftTraits, score_opportunity


def eligible_gift(now):
    envelope = {
        "gift": raw(crafted=True)
        | {
            "attributes": [
                {
                    "_": "StarGiftAttributeModel",
                    "name": "m",
                    "document": {"id": 5},
                    "rarity": {"_": "StarGiftAttributeRarityEpic"},
                },
                {"_": "StarGiftAttributeBackdrop", "name": "b", "backdrop_id": 6},
            ]
        },
        "users": [{"_": "User", "id": 42, "username": "owner", "access_hash": 99}],
    }
    owner = normalize_owner(envelope["gift"], envelope["users"], [], observed_at=now, now=now)
    raw_contact = assess_contact(
        owner, types.RequirementToContactEmpty(), requested_id=42, observed_at=now, now=now
    )
    contact = assess_owner(owner, raw_contact, observer(id=11, observed_at=now), now=now)
    gift = replace(inspect_gift(envelope), owner=contact["owner"], contact_evidence=contact)
    traits = GiftTraits("77", "5", "6", 9, crafted=True, craft_rarity="EPIC")
    evidence = dict(
        gift_id=gift.id,
        fingerprint=gift.fingerprint,
        owner_id=42,
        observed_at=now,
        source="fixture",
        traits=traits,
        market=market(collection_id="77", model_id="5", backdrop_id="6", observed_at=now),
        policy=policy(),
    )
    evidence["result"] = score_opportunity(traits, evidence["market"], evidence["policy"], now=now)
    listing = dict(
        status="unlisted",
        gift_id=gift.id,
        fingerprint=gift.fingerprint,
        owner_id=42,
        observed_at=now,
        source="fixture",
        scope="current_gift",
    )
    return replace(
        gift, listing_status="unlisted", listing_evidence=listing, valuation_evidence=evidence
    )


def eligibility(gift, now):
    return CraftEligibility(
        True,
        True,
        gift.owner["status"],
        gift.listing_status,
        current_gift=gift,
        event={
            "kind": "confirmed_transition",
            "window_start": now - 5,
            "window_end": now,
            "verified_at": now,
            "detected_at": now,
            "slug": gift.slug,
            "payload": json.dumps({"id": gift.id, "fingerprint": gift.fingerprint}),
        },
    )


def test_complete_verified_economics_and_contact_are_required_for_forum_send(tmp_path):
    gift, api = eligible_gift(time.time()), TelegramFixture()
    gate = eligibility(gift, time.time())
    assert gate.eligible
    with Store(tmp_path / "db") as store:
        route = router(store, api)
        asyncio.run(route.ensure_topics())
        assert asyncio.run(route.send("craft", "gift", "verified", craft=gate)).status == "sent"


@pytest.mark.parametrize(
    "case",
    [
        "paid",
        "premium",
        "bot",
        "community",
        "unknown",
        "stale",
        "owner_change",
        "forged_value",
        "stale_value",
        "stale_listing",
        "old_interval",
        "fake_verified_result",
        "unrelated_craft",
    ],
)
def test_every_missing_or_changed_boundary_proves_zero_sends(tmp_path, case):
    now, api = time.time(), TelegramFixture()
    gift = eligible_gift(now)
    if case in {"paid", "premium", "bot", "community", "unknown", "stale"}:
        status = dict(
            paid="PAID_MESSAGES",
            premium="PREMIUM_REQUIRED",
            bot="BOT",
            community="COMMUNITY",
            unknown="CONTACT_UNKNOWN",
            stale="STALE",
        )[case]
        gift = replace(gift, contact_evidence=gift.contact_evidence | {"status": status})
    elif case == "owner_change":
        gift = replace(gift, owner=gift.owner | {"id": 43})
    elif case == "forged_value":
        gift = replace(gift, valuation_evidence={"status": "ACCEPT", "tier": "T1"})
    elif case == "stale_value":
        gift = replace(gift, valuation_evidence=gift.valuation_evidence | {"observed_at": now - 31})
    elif case == "fake_verified_result":
        value = gift.valuation_evidence
        gift = replace(
            gift,
            valuation_evidence=value | {"market": replace(value["market"], costs_complete=False)},
        )
    elif case == "stale_listing":
        gift = replace(gift, listing_evidence=gift.listing_evidence | {"observed_at": now - 31})
    gate = eligibility(gift, now)
    if case == "old_interval":
        gate = replace(gate, event=gate.event | {"window_start": now - 121})
    if case == "unrelated_craft":
        gate = replace(gate, event=gate.event | {"slug": "OtherGift-1"})
    with Store(tmp_path / "db") as store:
        route = router(store, api)
        with pytest.raises(ForumError, match="craft_ineligible"):
            asyncio.run(route.send("craft", "gift", "blocked", craft=gate))
    assert api.calls == []


def test_contact_expiring_while_destination_is_verified_never_sends(tmp_path, monkeypatch):
    import craft_hunter.forum as forum

    now = time.time()
    gift, api = eligible_gift(now), TelegramFixture()
    with Store(tmp_path / "db") as store:
        route = router(store, api)
        asyncio.run(route.ensure_topics())
        original = route.verify_destination

        async def delayed_verify():
            await original()
            monkeypatch.setattr(forum.time, "time", lambda: now + 31)

        route.verify_destination = delayed_verify
        with pytest.raises(ForumError, match="craft_ineligible"):
            asyncio.run(route.send("craft", "gift", "expires", craft=eligibility(gift, now)))
    assert not api.writes("sendMessage")


def test_another_accounts_free_contact_is_denied_by_pinned_forum(tmp_path):
    gift, api, now = eligible_gift(time.time()), TelegramFixture(), time.time()
    contact = gift.contact_evidence
    gift = replace(
        gift,
        contact_evidence=contact
        | {"observer_id": 99, "observer": contact["observer"] | {"id": 99}},
    )
    assert eligibility(gift, now).eligible
    with Store(tmp_path / "db") as store:
        with pytest.raises(ForumError, match="craft_ineligible"):
            asyncio.run(
                router(store, api).send(
                    "craft", "gift", "wrong-account", craft=eligibility(gift, now)
                )
            )
    assert api.calls == []


def test_native_rate_wait_expiry_prevents_http_send_and_is_terminal(tmp_path, monkeypatch):
    from test_forum import CHAT

    import craft_hunter.dedicated_bot as native
    from craft_hunter.dedicated_bot import BotIdentity, DedicatedBotTransport

    baseline = time.time()
    gift = eligible_gift(baseline)
    clock = [baseline + 26.5, 100.0]
    requests = []
    api = TelegramFixture()

    async def sleep(delay):
        clock[0] += delay
        clock[1] += delay

    def fake_request(method, parameters):
        requests.append(method)
        if method == "getChat":
            return {"ok": True, "result": api.chat}
        if method == "getChatMember":
            return {"ok": True, "result": api.owner if parameters["user_id"] == 11 else api.bot}
        assert method == "sendMessage"
        return {
            "ok": True,
            "result": {
                "message_id": 7,
                "chat": {"id": CHAT},
                "message_thread_id": parameters["message_thread_id"],
            },
        }

    monkeypatch.setattr(native.time, "time", lambda: clock[0])
    monkeypatch.setattr(native.time, "monotonic", lambda: clock[1])
    monkeypatch.setattr(native.asyncio, "sleep", sleep)
    with Store(tmp_path / "db") as store:
        transport = DedicatedBotTransport(
            BotIdentity("Craft_Hunter_bot", "22:" + "x" * 30, 11, CHAT), store
        )
        transport.verified = True
        transport.last_request_at = clock[1]
        transport._request = fake_request
        route = router(store, transport)
        with store.db:
            store.db.execute(
                "INSERT INTO forum_topics VALUES(?,101,'craft',?,'ready',NULL)", (CHAT, baseline)
            )
        result = asyncio.run(
            route.send("craft", "gift", "native-expiry", craft=eligibility(gift, baseline))
        )
        assert result.status == "failed"
        assert result.error == "craft_ineligible_before_dispatch"
        assert requests == ["getChat", "getChatMember", "getChatMember"]
        row = store.db.execute("SELECT status,error FROM forum_notifications").fetchone()
        assert tuple(row) == ("failed", "craft_ineligible_before_dispatch")
        with pytest.raises(ForumError, match="craft_ineligible"):
            asyncio.run(
                route.send("craft", "gift", "native-expiry", craft=eligibility(gift, baseline))
            )
        assert "sendMessage" not in requests
        refreshed = eligible_gift(clock[0])
        repeated = asyncio.run(
            route.send("craft", "gift", "native-expiry", craft=eligibility(refreshed, clock[0]))
        )
        assert repeated.status == "failed"
        assert "sendMessage" not in requests


def test_unknown_transport_cannot_fall_back_to_unguarded_craft_dispatch(tmp_path):
    now, api = time.time(), TelegramFixture()
    gift = eligible_gift(now)
    api.call_guarded = None
    with Store(tmp_path / "db") as store:
        route = router(store, api)
        asyncio.run(route.ensure_topics())
        result = asyncio.run(
            route.send("craft", "gift", "unsupported-guard", craft=eligibility(gift, now))
        )
        assert (result.status, result.error) == ("failed", "guarded_dispatch_required")
    assert not api.writes("sendMessage")
