import asyncio
import time
from types import SimpleNamespace

from telethon import functions, types

from craft_hunter.public_scout import sample_profile, search_once
from craft_hunter.storage import Store


def test_search_gate_deduplicates_without_paid_flags_or_message_time_freshness(tmp_path):
    calls = []

    class Reader:
        async def call(self, request):
            calls.append(request)
            assert type(request) is functions.channels.SearchPostsRequest
            assert request.allow_paid_stars is None and request.query is None
            return {"messages": [], "chats": []}

    with Store(tmp_path / "db") as store:
        a = asyncio.run(search_once(Reader(), store, "крафт", source="posts", now=100))
        b = asyncio.run(search_once(Reader(), store, "крафт", source="posts", now=129))
        assert a["status"] == "ok" and b["status"] == "gated" and len(calls) == 1


def profile_response(owner_id):
    raw = {
        "_": "StarGiftUnique",
        "id": 101,
        "gift_id": 7,
        "title": "Example",
        "slug": "Example-1",
        "num": 1,
        "crafted": True,
        "attributes": [],
        "owner_id": {"_": "PeerUser", "user_id": owner_id},
    }
    return SimpleNamespace(
        gifts=[SimpleNamespace(gift=raw)],
        users=[types.User(42, access_hash=99, username="public_user")],
        chats=[],
    )


class ProfileReader:
    def __init__(self, owner):
        self.owner, self.methods = owner, []

    async def call(self, request):
        self.methods.append(type(request))
        if type(request) is functions.payments.GetSavedStarGiftsRequest:
            return profile_response(self.owner)
        if type(request) is functions.users.GetUsersRequest:
            return [types.User(9, is_self=True)]
        if type(request) is functions.users.GetRequirementsToContactRequest:
            return [types.RequirementToContactEmpty()]
        raise AssertionError("Unexpected RPC")


def publisher():
    return {
        "peer": types.InputPeerUser(42, 99),
        "peer_id": 42,
        "entity": types.User(42, access_hash=99, username="public_user").to_dict(),
        "username": "public_user",
        "story_id": 3,
        "observed_at": time.time(),
        "published_at": time.time() - 60,
    }


def test_public_story_publisher_is_not_assigned_ownership_without_raw_match(tmp_path):
    with Store(tmp_path / "db") as store:
        reader = ProfileReader(43)
        result = asyncio.run(sample_profile(reader, store, publisher()))
        assert result[0]["owner_status"] == "OWNER_UNKNOWN"
        assert reader.methods == [functions.payments.GetSavedStarGiftsRequest]
        assert store.events()[0]["kind"] == "historical_crafted"


def test_profile_raw_owner_and_official_conditions_can_prove_free_without_dm(tmp_path):
    with Store(tmp_path / "db") as store:
        reader = ProfileReader(42)
        result = asyncio.run(sample_profile(reader, store, publisher()))
        assert result[0]["owner_status"] == "HUMAN_CONTACTABLE_FREE"
        assert result[0]["owner_id"] == 42 and result[0]["fresh_craft"] is False
        assert len(reader.methods) == 3
