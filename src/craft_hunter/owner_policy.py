"""Strict account-bound owner policy using only the shared read-only RPC gate."""

import time
from typing import Literal

from telethon import errors, functions, types

from .contact_check import SOURCE, _fresh, check_contact
from .models import as_dict
from .owners import normalize_owner

OwnerStatus = Literal[
    "HUMAN_CONTACTABLE_FREE",
    "PAID_MESSAGES",
    "PREMIUM_REQUIRED",
    "COMMUNITY",
    "BOT",
    "OWNER_UNKNOWN",
    "CONTACT_UNKNOWN",
    "STALE",
]


def observer_is_current(observer, *, now):
    return (
        isinstance(observer, dict)
        and type(observer.get("id")) is int
        and observer["id"] > 0
        and type(observer.get("premium")) is bool
        and observer.get("verified") is True
        and observer.get("entity_type") == "User"
        and observer.get("is_self") is True
        and all(observer.get(k) is False for k in ("bot", "deleted", "min"))
        and _fresh(observer.get("observed_at"), now)
    )


async def read_observer(reader, *, clock=time.time, raise_transient=False):
    """Verify the account itself through the same serialized Reader as owner reads."""
    try:
        result = await reader.call(functions.users.GetUsersRequest([types.InputUserSelf()]))
    except (errors.FloodWaitError, errors.FloodPremiumWaitError):
        raise
    except (OSError, TimeoutError, errors.ServerError):
        if raise_transient:
            raise
        return {}
    except errors.RPCError:
        return {}
    if not isinstance(result, list) or len(result) != 1 or type(result[0]) is not types.User:
        return {}
    user = result[0]
    return dict(
        id=user.id,
        premium=bool(user.premium),
        observed_at=clock(),
        verified=True,
        entity_type="User",
        is_self=user.is_self is True,
        bot=bool(user.bot),
        deleted=bool(user.deleted),
        min=bool(user.min),
    )


def _owner_status(owner, now):
    if owner.get("status") == "stale" or not _fresh(owner.get("observed_at"), now):
        return "STALE"
    if owner.get("burned") or owner.get("status") in {
        "unavailable",
        "wallet_only",
        "hidden",
        "display_name_only",
    }:
        return "OWNER_UNKNOWN"
    if owner.get("peer_type") in {"chat", "channel"}:
        return "COMMUNITY"
    if owner.get("bot") is True:
        return "BOT"
    if owner.get("status") not in {"owner_peer_verified", "username_verified"}:
        return "OWNER_UNKNOWN"
    peer = owner.get("input_peer")
    actual = owner.get("actual_input_peer")
    if (
        owner.get("peer_type") != "user"
        or owner.get("entity_verified") is not True
        or owner.get("entity_type") != "User"
        or owner.get("username_status") == "invalid"
        or any(owner.get(k) is not False for k in ("bot", "deleted", "min"))
        or type(owner.get("id")) is not int
        or owner["id"] <= 0
        or not isinstance(peer, dict)
        or peer.get("user_id") != owner["id"]
        or type(peer.get("access_hash")) is not int
        or not peer["access_hash"]
        or not isinstance(actual, dict)
        or actual.get("_") != "InputPeerUser"
        or actual.get("user_id") != owner["id"]
        or actual.get("access_hash") != peer["access_hash"]
    ):
        return "OWNER_UNKNOWN"
    return None


def assess_owner(owner, contact, observer, *, now):
    """Pure final decision; lower-level legacy contact statuses never grant an alert."""
    result = dict(
        status="CONTACT_UNKNOWN",
        owner=owner,
        contact=contact,
        observer=observer,
        owner_id=owner.get("id"),
        observer_id=observer.get("id"),
        observer_premium=observer.get("premium"),
        observed_at=now,
        gift_id=owner.get("gift_id"),
        gift_slug=owner.get("gift_slug"),
        can_attempt_without_payment=False,
        delivery_tested=False,
    )
    status = _owner_status(owner, now)
    if status:
        return result | {"status": status}
    if not observer_is_current(observer, now=now):
        return result
    if not isinstance(contact, dict) or contact.get("owner_id") != owner["id"]:
        return result
    if (
        type(contact.get("owner_id")) is not int
        or contact.get("source")
        not in {SOURCE, "https://core.telegram.org/method/users.getFullUser"}
        or contact.get("delivery_tested") is not False
    ):
        return result
    if not _fresh(contact.get("observed_at"), now):
        return result | {"status": "STALE"}
    stars = contact.get("stars_amount")
    if stars is not None and (type(stars) is not int or stars < 0):
        return result
    if stars is not None and stars >= 1:
        return result | {"status": "PAID_MESSAGES"}
    if contact.get("blocked_state") not in {"unknown", "not_blocked_by_self"}:
        return result
    premium_required = contact.get("premium_also_required", False)
    if type(premium_required) is not bool:
        return result
    if premium_required and observer["premium"] is not True:
        return result | {"status": "PREMIUM_REQUIRED"}
    status = {
        "free": "HUMAN_CONTACTABLE_FREE",
        "paid_messages": "PAID_MESSAGES",
        "premium_required": "PREMIUM_REQUIRED",
        "stale": "STALE",
    }.get(contact.get("status"), "CONTACT_UNKNOWN")
    if (
        status == "HUMAN_CONTACTABLE_FREE"
        and contact.get("can_attempt_without_payment") is not True
    ):
        status = "CONTACT_UNKNOWN"
    return result | {
        "status": status,
        "can_attempt_without_payment": status == "HUMAN_CONTACTABLE_FREE",
    }


def contact_is_current(evidence, owner, *, observer_id, observer_premium, now):
    if not isinstance(evidence, dict) or evidence.get("status") != "HUMAN_CONTACTABLE_FREE":
        return False
    if (
        evidence.get("can_attempt_without_payment") is not True
        or evidence.get("delivery_tested") is not False
    ):
        return False
    observer = evidence.get("observer")
    if not isinstance(observer, dict):
        return False
    if (
        type(observer_id) is not int
        or type(observer_premium) is not bool
        or observer.get("id") != observer_id
        or observer.get("premium") is not observer_premium
        or evidence.get("observer_id") != observer_id
        or evidence.get("observer_premium") is not observer_premium
        or evidence.get("owner_id") != owner.get("id")
        or evidence.get("gift_id") != owner.get("gift_id")
        or evidence.get("gift_slug") != owner.get("gift_slug")
        or not _fresh(evidence.get("observed_at"), now)
    ):
        return False
    return (
        assess_owner(owner, evidence.get("contact"), observer, now=now)["status"]
        == "HUMAN_CONTACTABLE_FREE"
    )


async def evaluate_contact_owner(
    reader, owner, *, observer=None, clock=time.time, raise_transient=False
):
    now = clock()
    observer = observer if observer is not None else {}
    denied = assess_owner(owner, None, observer, now=now)
    if _owner_status(owner, now):
        return denied
    if not observer:
        observer = await read_observer(reader, clock=clock, raise_transient=raise_transient)
    if not observer_is_current(observer, now=clock()):
        return denied
    contact = await check_contact(
        reader,
        owner,
        observer_premium=observer["premium"],
        clock=clock,
        raise_transient=raise_transient,
    )
    return assess_owner(owner, contact, observer, now=clock())


async def evaluate_owner(reader, raw_envelope, *, observed_at, observer=None, clock=time.time):
    envelope = as_dict(raw_envelope)
    owner = normalize_owner(
        envelope.get("gift"),
        envelope.get("users") or [],
        envelope.get("chats") or [],
        observed_at=observed_at,
        now=clock(),
    )
    return await evaluate_contact_owner(reader, owner, observer=observer, clock=clock)
