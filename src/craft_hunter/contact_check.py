"""Official read-only contact conditions, never a message/payment/delivery test."""

import math
import time

from telethon import errors, functions, types

SOURCE = "https://core.telegram.org/method/users.getRequirementsToContact"


def _fresh(at, now):
    return (
        type(at) in (int, float)
        and type(now) in (int, float)
        and math.isfinite(at)
        and math.isfinite(now)
        and 0 <= now - at <= 30
    )


def assess_contact(owner, evidence, *, requested_id, observed_at, now, observer_premium=None):
    out = {
        "owner_id": owner.get("id"),
        "status": "unknown",
        "observed_at": observed_at,
        "can_attempt_without_payment": False,
        "delivery_tested": False,
        "stars_amount": None,
        "source": SOURCE,
        "blocked_state": "unknown",
    }
    if owner.get("peer_type") != "user":
        return out | {"status": "not_personal"}
    if (
        type(owner.get("id")) is not int
        or owner["id"] <= 0
        or requested_id != owner["id"]
        or owner.get("status") not in {"owner_peer_verified", "username_verified"}
    ):
        return out
    if not _fresh(owner.get("observed_at"), now) or not _fresh(observed_at, now):
        return out | {"status": "stale"}
    if isinstance(evidence, dict) and evidence.get("_") == "UserFull":
        out["source"] = "https://core.telegram.org/method/users.getFullUser"
        if evidence.get("id") != requested_id or not all(
            k in evidence
            for k in ("blocked", "contact_require_premium", "send_paid_messages_stars")
        ):
            return out
        if any(
            evidence[k] is not None and type(evidence[k]) is not bool
            for k in ("blocked", "contact_require_premium")
        ):
            return out
        if evidence["blocked"] is True:
            return out | {"status": "blocked_by_self", "blocked_state": "blocked_by_self"}
        out["blocked_state"] = "not_blocked_by_self"
        paid = evidence["send_paid_messages_stars"]
        if paid is not None and (type(paid) is not int or paid < 0):
            return out
        if paid:
            return out | {
                "status": "paid_messages",
                "stars_amount": paid,
                "premium_also_required": evidence["contact_require_premium"] is True,
            }
        if evidence["contact_require_premium"] is True and observer_premium is not True:
            return out | {"status": "premium_required"}
        return out | {"status": "free", "can_attempt_without_payment": True}
    if type(evidence) is types.RequirementToContactEmpty:
        return out | {"status": "free", "can_attempt_without_payment": True}
    if type(evidence) is types.RequirementToContactPremium:
        return out | {"status": "premium_required"}
    if type(evidence) is types.RequirementToContactPaidMessages:
        amount = evidence.stars_amount
        if type(amount) is int and amount > 0:
            return out | {"status": "paid_messages", "stars_amount": amount}
    return out


async def check_contact(reader, owner, *, observer_premium, clock=time.time, raise_transient=False):
    """Bulk-requirements method only for non-Premium; full info otherwise.

    Freely contactable is an official read result, not proof that a message was
    delivered or that no other account-level restrictions can affect sending.
    """
    if type(observer_premium) is not bool:
        raise ValueError("Verified observer Premium state required")
    now = clock()
    result = assess_contact(owner, None, requested_id=owner.get("id"), observed_at=now, now=now)
    peer = owner.get("input_peer")
    if (
        result["status"] != "unknown"
        or not isinstance(peer, dict)
        or peer.get("kind") != "user"
        or type(owner.get("id")) is not int
        or owner["id"] <= 0
        or peer.get("user_id") != owner["id"]
        or type(peer.get("access_hash")) is not int
        or not peer["access_hash"]
        or owner.get("status") not in {"owner_peer_verified", "username_verified"}
    ):
        return result
    user = types.InputUser(owner["id"], peer["access_hash"])
    try:
        if observer_premium:
            response = await reader.call(functions.users.GetFullUserRequest(user))
            evidence = response.full_user.to_dict()
        else:
            response = await reader.call(functions.users.GetRequirementsToContactRequest([user]))
            evidence = response[0] if isinstance(response, list) and len(response) == 1 else None
    except (errors.FloodWaitError, errors.FloodPremiumWaitError):
        raise  # Reader's shared persisted gate governs all later requests.
    except (OSError, TimeoutError, errors.ServerError):
        if raise_transient:
            raise
        return result | {"status": "error", "reason": "contact_read_failed"}
    except errors.RPCError:
        return result | {"status": "error", "reason": "contact_read_failed"}
    except (TypeError, ValueError, AttributeError):
        return result | {"reason": "contact_response_invalid"}
    at = clock()
    return assess_contact(
        owner,
        evidence,
        requested_id=owner["id"],
        observed_at=at,
        now=at,
        observer_premium=observer_premium,
    )
