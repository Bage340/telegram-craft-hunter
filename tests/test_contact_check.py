import asyncio
from types import SimpleNamespace

import pytest
from telethon import functions, types

from craft_hunter.contact_check import assess_contact, check_contact


def owner(**changes):
    return {
        "id": 42,
        "peer_type": "user",
        "status": "owner_peer_verified",
        "observed_at": 100,
        "input_peer": {"kind": "user", "user_id": 42, "access_hash": 99},
    } | changes


@pytest.mark.parametrize(
    "evidence,status,allowed",
    [
        (types.RequirementToContactEmpty(), "free", True),
        (types.RequirementToContactPremium(), "premium_required", False),
        (types.RequirementToContactPaidMessages(7), "paid_messages", False),
        (types.RequirementToContactPaidMessages(0), "unknown", False),
    ],
)
def test_official_requirement_is_not_actual_delivery_or_payment(evidence, status, allowed):
    result = assess_contact(owner(), evidence, requested_id=42, observed_at=101, now=102)
    assert result["status"] == status and result["can_attempt_without_payment"] is allowed
    assert result["delivery_tested"] is False


def test_old_or_mismatched_evidence_cannot_enable_contact():
    evidence = types.RequirementToContactEmpty()
    assert (
        assess_contact(owner(), evidence, requested_id=43, observed_at=101, now=102)["status"]
        == "unknown"
    )
    assert (
        assess_contact(owner(), evidence, requested_id=42, observed_at=101, now=132)["status"]
        == "stale"
    )
    assert (
        assess_contact(
            owner(peer_type="channel"), evidence, requested_id=42, observed_at=101, now=102
        )["status"]
        == "not_personal"
    )


def test_checked_full_info_distinguishes_self_block_from_owner_privacy():
    full = {
        "_": "UserFull",
        "id": 42,
        "blocked": True,
        "contact_require_premium": None,
        "send_paid_messages_stars": None,
    }
    assert (
        assess_contact(owner(), full, requested_id=42, observed_at=101, now=102)["status"]
        == "blocked_by_self"
    )
    assert (
        assess_contact(
            owner(), full | {"blocked": None}, requested_id=42, observed_at=101, now=102
        )["status"]
        == "free"
    )
    assert (
        assess_contact(owner(), full | {"id": 7}, requested_id=42, observed_at=101, now=102)[
            "status"
        ]
        == "unknown"
    )


@pytest.mark.parametrize(
    "premium,method",
    [
        (False, functions.users.GetRequirementsToContactRequest),
        (True, functions.users.GetFullUserRequest),
    ],
)
def test_only_documented_read_path_is_used_for_current_account(premium, method):
    class Reader:
        async def call(self, request):
            assert type(request) is method
            if premium:
                return SimpleNamespace(
                    full_user=SimpleNamespace(
                        to_dict=lambda: {
                            "_": "UserFull",
                            "id": 42,
                            "blocked": None,
                            "contact_require_premium": None,
                            "send_paid_messages_stars": None,
                        }
                    )
                )
            return [types.RequirementToContactEmpty()]

    result = asyncio.run(
        check_contact(Reader(), owner(), observer_premium=premium, clock=lambda: 102)
    )
    assert result["status"] == "free" and result["delivery_tested"] is False


def test_unknown_owner_does_not_trigger_identity_guess_or_request():
    class Reader:
        async def call(self, request):
            pytest.fail("Unknown owner must not trigger a contact request")

    result = asyncio.run(
        check_contact(Reader(), owner(id=None), observer_premium=False, clock=lambda: 102)
    )
    assert not result["can_attempt_without_payment"]
