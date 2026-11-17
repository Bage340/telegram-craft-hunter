"""Evidence-only owner normalization and inert offer drafts; no financial RPC imports."""

import math
from decimal import Decimal

from telethon import types

from .models import entity_username, peer_identity, validate_slug


def normalize_owner(gift, users, chats, *, observed_at, now, max_age=30):
    out = {
        "status": "unavailable",
        "observed_at": observed_at,
        "id": None,
        "peer_type": None,
        "profile_url": None,
        "can_message": False,
        "contact": "unknown",
        "input_peer": None,
        "username_status": "unknown",
        "entity_verified": False,
        "entity_type": None,
        "bot": None,
        "deleted": None,
        "min": None,
        "actual_input_peer": None,
    }
    if not isinstance(gift, dict):
        return out
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (observed_at, now)):
        return out
    if now < observed_at or now - observed_at > max_age:
        return out | {"status": "stale"}
    out.update(
        host_not_owner=bool(gift.get("host_id")),
        released_by_not_owner=bool(gift.get("released_by")),
        burned=bool(gift.get("burned")),
        gift_id=str(gift.get("id", "")),
        gift_slug=gift.get("slug"),
    )
    if gift.get("owner_address"):
        return out | {"status": "wallet_only", "wallet": gift["owner_address"]}
    kind, identity = peer_identity(gift.get("owner_id"))
    if identity is None:
        name = gift.get("owner_name")
        return out | {"status": "display_name_only" if name else "hidden", "display_name": name}
    if not isinstance(identity, int) or isinstance(identity, bool) or identity <= 0:
        return out
    out.update(status="owner_peer_verified", id=identity, peer_type=kind)
    entity = next(
        (x for x in (users if kind == "user" else chats) if x.get("id") == identity), None
    )
    if entity:
        out.update(
            entity_type=entity.get("_"),
            bot=bool(entity.get("bot")),
            deleted=bool(entity.get("deleted")),
            min=bool(entity.get("min")),
        )
    if not entity or entity.get("min") or entity.get("_") in {"UserEmpty", "ChatEmpty"}:
        return out
    if entity.get("deleted") or entity.get("_", "").endswith("Forbidden"):
        return out | {"status": "unavailable", "contact": "unavailable"}
    out["entity_verified"] = entity.get("_") == "User" if kind == "user" else True
    username, out["username_status"] = entity_username(entity)
    if username:
        out.update(
            status="username_verified", username=username, profile_url=f"https://t.me/{username}"
        )
    if entity.get("contact_require_premium"):
        out["contact"] = "premium_requirement_hint"
    elif kind != "user":
        out["contact"] = "not_personal_dm"
    access_hash = entity.get("access_hash")
    if (
        kind in {"user", "channel"}
        and isinstance(access_hash, int)
        and not isinstance(access_hash, bool)
        and access_hash
    ):
        out["input_peer"] = {kind + "_id": identity, "access_hash": access_hash, "kind": kind}
        if kind == "user":
            out["actual_input_peer"] = types.InputPeerUser(identity, access_hash).to_dict()
    return out


def prepare_offer(gift, owner, *, currency, price, duration, now):
    """Validate local inputs only. Server eligibility, balance and fees remain unverified."""
    kind, identity = peer_identity(gift.get("owner_id"))
    peer = owner.get("input_peer")
    if (
        owner["status"] not in {"owner_peer_verified", "username_verified"}
        or not owner.get("input_peer")
        or gift.get("burned")
        or identity != owner.get("id")
        or kind != owner.get("peer_type")
        or not isinstance(peer, dict)
        or peer.get("kind") != kind
        or peer.get(str(kind) + "_id") != identity
        or type(peer.get("access_hash")) is not int
        or not peer.get("access_hash")
        or not 0 <= now - owner["observed_at"] <= 30
    ):
        raise ValueError("Fresh matching Telegram owner with usable InputPeer is required")
    if duration not in {21600, 43200, 86400, 129600, 172800, 259200} or isinstance(duration, bool):
        raise ValueError("Unsupported production offer duration")
    if (
        currency not in {"STARS", "TON"}
        or not isinstance(price, Decimal)
        or not price.is_finite()
        or price <= 0
    ):
        raise ValueError("Explicit positive STARS or TON Decimal is required")
    units = price if currency == "STARS" else price * Decimal(10**9)
    if units != units.to_integral_value() or units >= 2**63:
        raise ValueError("Offer precision or amount invalid")
    if currency == "STARS" and price < Decimal(gift.get("offer_min_stars") or 0):
        raise ValueError("Price below published minimum")
    return {
        "method": "payments.sendStarGiftOffer",
        "slug": validate_slug(gift["slug"]),
        "peer": dict(owner["input_peer"]),
        "currency": currency,
        "price": str(price),
        "duration": duration,
        "allow_paid_stars": None,
        "execution_enabled": False,
        "server_eligibility": "unverified",
        "funds_reserved": False,
    }
