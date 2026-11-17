import asyncio

import pytest
from telethon import functions, types

from craft_hunter import owner_policy
from craft_hunter.owners import normalize_owner


def observer(**changes):
    return (
        dict(
            id=7,
            premium=False,
            observed_at=100,
            verified=True,
            entity_type="User",
            is_self=True,
            bot=False,
            deleted=False,
            min=False,
        )
        | changes
    )


def envelope(**changes):
    gift = dict(id=901, slug="MythMask-1", owner_id={"user_id": 42}, burned=False)
    return {
        "gift": gift | changes,
        "users": [
            {
                "_": "User",
                "id": 42,
                "username": "owner",
                "bot": False,
                "deleted": False,
                "min": False,
                "access_hash": 99,
            }
        ],
        "chats": [],
    }


class ContactReader:
    def __init__(self, requirement=None):
        self.requirement = requirement or types.RequirementToContactEmpty()
        self.calls = []

    async def call(self, request):
        self.calls.append(request)
        assert type(request) is functions.users.GetRequirementsToContactRequest
        return [self.requirement]


def evaluate(env=None, obs=None, reader=None, now=102):
    return asyncio.run(
        owner_policy.evaluate_owner(
            reader or ContactReader(),
            env or envelope(),
            observed_at=100,
            observer=obs or observer(),
            clock=lambda: now,
        )
    )


def test_free_is_bound_to_actual_observer_current_owner_and_freshness():
    result = evaluate()
    assert result["status"] == "HUMAN_CONTACTABLE_FREE"
    assert result["owner_id"] == 42 and result["observer_id"] == 7
    assert owner_policy.contact_is_current(
        result, result["owner"], observer_id=7, observer_premium=False, now=103
    )
    assert not owner_policy.contact_is_current(
        result, result["owner"], observer_id=8, observer_premium=False, now=103
    )
    assert not owner_policy.contact_is_current(
        result, result["owner"] | {"id": 43}, observer_id=7, observer_premium=False, now=103
    )
    assert not owner_policy.contact_is_current(
        result, result["owner"], observer_id=7, observer_premium=False, now=133
    )
    changed = result | {"observer": observer(id=8)}
    assert not owner_policy.contact_is_current(
        changed, result["owner"], observer_id=7, observer_premium=False, now=103
    )


@pytest.mark.parametrize("amount", [1, 100])
def test_price_change_never_reuses_a_previous_free_result(amount):
    reader = ContactReader()
    assert evaluate(reader=reader)["status"] == "HUMAN_CONTACTABLE_FREE"
    reader.requirement = types.RequirementToContactPaidMessages(amount)
    assert evaluate(reader=reader)["status"] == "PAID_MESSAGES"
    assert len(reader.calls) == 2


@pytest.mark.parametrize(
    "change,status",
    [
        ({"owner_address": "wallet"}, "OWNER_UNKNOWN"),
        ({"owner_id": None}, "OWNER_UNKNOWN"),
        ({"burned": True}, "OWNER_UNKNOWN"),
        ({"owner_id": {"channel_id": 42}}, "COMMUNITY"),
    ],
)
def test_non_human_or_unknown_owners_do_not_query_contact(change, status):
    reader = ContactReader()
    assert evaluate(envelope(**change), reader=reader)["status"] == status
    assert reader.calls == []


@pytest.mark.parametrize(
    "change,status",
    [
        ({"bot": True}, "BOT"),
        ({"deleted": True}, "OWNER_UNKNOWN"),
        ({"min": True}, "OWNER_UNKNOWN"),
        ({"_": "UserEmpty"}, "OWNER_UNKNOWN"),
        ({"id": 43}, "OWNER_UNKNOWN"),
    ],
)
def test_unusable_entity_cannot_query_contact(change, status):
    env, reader = envelope(), ContactReader()
    env["users"][0].update(change)
    assert evaluate(env, reader=reader)["status"] == status
    assert reader.calls == []


def test_unverified_observer_and_expired_ownership_fail_closed():
    reader = ContactReader()
    assert evaluate(obs=observer(verified=False), reader=reader)["status"] == "CONTACT_UNKNOWN"
    assert evaluate(now=131, reader=reader)["status"] == "STALE"
    assert reader.calls == []


def test_premium_observer_uses_effective_full_info_without_false_premium_rejection():
    class Reader:
        async def call(self, request):
            assert type(request) is functions.users.GetFullUserRequest
            return types.users.UserFull(
                types.UserFull(
                    42,
                    types.PeerSettings(),
                    types.PeerNotifySettings(),
                    0,
                    contact_require_premium=True,
                ),
                [],
                [],
            )

    result = evaluate(obs=observer(premium=True), reader=Reader())
    assert result["status"] == "HUMAN_CONTACTABLE_FREE"


def test_normalizer_keeps_entity_evidence_and_real_input_peer():
    env = envelope()
    owner = normalize_owner(env["gift"], env["users"], [], observed_at=100, now=102)
    assert owner["entity_type"] == "User" and owner["entity_verified"] is True
    assert owner["actual_input_peer"]["_"] == "InputPeerUser"


@pytest.mark.parametrize(
    "changes",
    [
        {"stars_amount": 1},
        {"stars_amount": -1},
        {"stars_amount": True},
        {"stars_amount": "0"},
        {"source": "unverified"},
        {"delivery_tested": True},
        {"owner_id": 43},
        {"blocked_state": "blocked_by_self"},
        {"premium_also_required": True},
    ],
)
def test_contradictory_or_unbound_contact_evidence_cannot_grant_free(changes):
    result = evaluate()
    changed = result | {"contact": result["contact"] | changes}
    assert not owner_policy.contact_is_current(
        changed, result["owner"], observer_id=7, observer_premium=False, now=103
    )


@pytest.mark.parametrize("status,expected", [("stale", "STALE"), ("invented", "OWNER_UNKNOWN")])
def test_explicit_unusable_owner_status_cannot_be_overridden_by_recent_timestamp(status, expected):
    result = evaluate()
    owner = result["owner"] | {"status": status}
    assert (
        owner_policy.assess_owner(owner, result["contact"], observer(), now=103)["status"]
        == expected
    )
    assert not owner_policy.contact_is_current(
        result, owner, observer_id=7, observer_premium=False, now=103
    )
