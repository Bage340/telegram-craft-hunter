import asyncio
import time
from types import SimpleNamespace

import pytest
from telethon import errors, functions, types

from craft_hunter.owner_probe import profile_sample


class Reader:
    def __init__(self, *, direct_id=901, direct_owner=42, channel=False, wallet=None, burned=False):
        self.calls = []
        self.direct_id, self.direct_owner, self.channel = direct_id, direct_owner, channel
        self.wallet, self.burned = wallet, burned

    async def call(self, request):
        self.calls.append(type(request))
        person = types.User(42, access_hash=99, username="owner_public")
        gift = types.StarGiftUnique(
            901, 77, "Gift", "Gift-1", 1, [], 1, 1, owner_id=types.PeerUser(42)
        )
        if isinstance(request, functions.contacts.ResolveUsernameRequest):
            return SimpleNamespace(
                peer=types.PeerChannel(42) if self.channel else types.PeerUser(42), users=[person]
            )
        if isinstance(request, functions.payments.GetSavedStarGiftsRequest):
            return SimpleNamespace(gifts=[SimpleNamespace(gift=gift)], users=[person], chats=[])
        if isinstance(request, functions.payments.GetUniqueStarGiftRequest):
            gift.id, gift.owner_id = self.direct_id, types.PeerUser(self.direct_owner)
            gift.owner_address, gift.burned = self.wallet, self.burned
            return SimpleNamespace(gift=gift)
        if isinstance(request, functions.users.GetRequirementsToContactRequest):
            return [types.RequirementToContactEmpty()]
        pytest.fail("Unexpected RPC")


def test_public_profile_owner_is_raw_peer_and_contact_is_not_message_delivery():
    reader = Reader()
    (row,) = asyncio.run(
        profile_sample(reader, "owner_public", premium=False, limit=3, contact_cache={})
    )
    assert row["owner"]["id"] == 42 and row["contact_conditions"]["status"] == "free"
    assert row["contact_conditions"]["delivery_tested"] is False
    assert row["fresh_craft"] is False and row["external_listing_status"] == "unknown"
    assert len(reader.calls) == 4


def test_probe_exposes_strict_policy_and_unknown_observer_never_becomes_free():
    from test_owner_policy import observer

    current = observer(observed_at=time.time())
    (row,) = asyncio.run(
        profile_sample(
            Reader(), "owner_public", premium=False, limit=3, contact_cache={}, observer=current
        )
    )
    assert row["owner_eligibility"]["status"] == "HUMAN_CONTACTABLE_FREE"
    assert row["owner_eligibility"]["observer_id"] == current["id"]
    (unknown,) = asyncio.run(
        profile_sample(Reader(), "owner_public", premium=False, limit=3, contact_cache={})
    )
    assert unknown["owner_eligibility"]["status"] == "CONTACT_UNKNOWN"


@pytest.mark.parametrize(
    "changes",
    [{"direct_id": 902}, {"direct_owner": 43}, {"wallet": "public-wallet"}, {"burned": True}],
)
def test_direct_mismatch_invalidates_cached_free_contact(changes):
    reader = Reader(**changes)
    cache = {
        ("user", 42): {
            "owner_id": 42,
            "status": "free",
            "observed_at": time.time(),
            "can_attempt_without_payment": True,
            "delivery_tested": False,
        }
    }
    (row,) = asyncio.run(
        profile_sample(reader, "owner_public", premium=False, limit=3, contact_cache=cache)
    )
    assert row["owner"]["status"] == "stale"
    assert not row["contact_conditions"]["can_attempt_without_payment"]
    assert row["owner_eligibility"]["status"] == "STALE"


def test_channel_profile_does_not_become_a_human_owner():
    reader = Reader(channel=True)
    (row,) = asyncio.run(
        profile_sample(reader, "public_channel", premium=False, limit=3, contact_cache={})
    )
    assert row["status"] == "not_user_profile" and len(reader.calls) == 1


def test_public_lookup_error_is_distinct_from_hidden_owner_and_does_not_lose_next_profile():
    from craft_hunter.owner_probe import collect_profiles

    class Partial(Reader):
        async def call(self, request):
            if (
                isinstance(request, functions.contacts.ResolveUsernameRequest)
                and request.username == "gone"
            ):
                raise errors.UsernameNotOccupiedError(request)
            return await super().call(request)

    rows = asyncio.run(
        collect_profiles(Partial(channel=True), ["gone", "public_channel"], premium=False, limit=3)
    )
    assert rows[0]["status"] == "profile_read_failed"
    assert rows[1]["status"] == "not_user_profile"
