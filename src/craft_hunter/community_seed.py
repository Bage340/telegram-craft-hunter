"""Gift-status references from real public chat authors, never assumed owners."""

from datetime import datetime

from telethon import types

from .models import as_dict, peer_identity, validate_slug
from .public_posts import _epoch


def authors(page, *, channel_id, now):
    now = _epoch(now)
    if type(channel_id) is not int or channel_id <= 0:
        raise ValueError("Verified public channel identity required")
    page = as_dict(page)
    if not isinstance(page, dict):
        return []
    messages, users = page.get("messages"), page.get("users")
    if not isinstance(messages, list) or not isinstance(users, list):
        return []
    active = []
    for message in messages[:50]:
        message = as_dict(message)
        if not isinstance(message, dict) or message.get("_") != "Message":
            continue
        if peer_identity(message.get("peer_id")) != ("channel", channel_id):
            continue
        kind, identity = peer_identity(message.get("from_id"))
        if kind == "user" and type(identity) is int and identity > 0 and identity not in active:
            active.append(identity)
    entities = {
        u["id"]: u
        for value in users[:1000]
        if isinstance(u := as_dict(value), dict) and type(u.get("id")) is int
    }
    result = []
    for identity in active:
        user = entities.get(identity, {})
        if (
            user.get("_") != "User"
            or any(user.get(k) for k in ("min", "bot", "deleted", "self", "is_self"))
            or type(user.get("access_hash")) is not int
            or not user["access_hash"]
        ):
            continue
        status = as_dict(user.get("emoji_status"))
        if not isinstance(status, dict) or status.get("_") != "EmojiStatusCollectible":
            continue
        if type(status.get("collectible_id")) is not int or status["collectible_id"] <= 0:
            continue
        expiry = status.get("until")
        try:
            if isinstance(expiry, datetime):
                if expiry.tzinfo is None or expiry.utcoffset() is None:
                    continue
                expiry = expiry.timestamp()
            if expiry is not None and _epoch(expiry) <= now:
                continue
            slug = validate_slug(status.get("slug") or "")
        except (TypeError, ValueError):
            continue
        result.append(
            {
                "peer": types.InputPeerUser(identity, user["access_hash"]),
                "entity": user,
                "slug": slug,
                "collectible_id": status["collectible_id"],
                "owner_verified": False,
                "fresh_proven": False,
            }
        )
        if len(result) == 2:
            break
    return result
