"""Public story references/publishers; publishing a gift never proves ownership."""

from datetime import datetime

from telethon import types

from .models import as_dict, entity_username, peer_identity, validate_slug
from .public_posts import _epoch, content_references


def _time(value):
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Aware story timestamps required")
        value = value.timestamp()
    return _epoch(value)


def _public_items(page, observed_at):
    now = _epoch(observed_at)
    page = as_dict(page)
    for found in (page.get("stories") or [])[:20]:
        found = as_dict(found)
        story = as_dict(found.get("story"))
        if (
            not isinstance(story, dict)
            or story.get("_") != "StoryItem"
            or story.get("public") is not True
        ):
            continue
        kind, identity = peer_identity(as_dict(found.get("peer")))
        if kind not in {"user", "channel"} or type(identity) is not int or identity <= 0:
            continue
        if type(story.get("id")) is not int or story["id"] <= 0:
            continue
        try:
            published, expiry = _time(story.get("date")), _time(story.get("expire_date"))
        except ValueError:
            continue
        if not published <= now < expiry:
            continue
        entities = page.get("users" if kind == "user" else "chats") or []
        entity = next((as_dict(e) for e in entities if as_dict(e).get("id") == identity), {})
        yield kind, identity, story, entity, published


def story_references(page, *, observed_at):
    rows, seen = [], set()
    for kind, identity, story, entity, published in _public_items(page, observed_at):
        username, _ = entity_username(entity)
        links = content_references(story.get("caption") or "", story.get("entities"))
        for raw_area in (story.get("media_areas") or [])[:20]:
            area = as_dict(raw_area)
            if area.get("_") == "MediaAreaStarGift":
                try:
                    slug = validate_slug(area.get("slug") or "")
                except (ValueError, TypeError):
                    continue
                links.append({"slug": slug, "quoted": False, "offset_utf16": -1, "length_utf16": 0})
            elif area.get("_") == "MediaAreaUrl":
                for ref in content_references(area.get("url") or ""):
                    links.append(ref | {"offset_utf16": -1, "length_utf16": 0})
        for link in links[:20]:
            key = kind, identity, story["id"], link["slug"], link["quoted"]
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                {
                    "source_kind": "public_story",
                    "peer_type": kind,
                    "peer_id": identity,
                    "object_id": story["id"],
                    "username": username or "",
                    "source_url": f"https://t.me/{username}/s/{story['id']}" if username else "",
                    **link,
                    "published_at": published,
                    "observed_at": observed_at,
                    "fresh": False,
                    "craft_time": None,
                }
            )
    return rows


def public_publishers(page, *, observed_at):
    """Usable public User peers for <=2 profile controls, never assumed gift owners."""
    result, seen = [], set()
    for kind, identity, story, entity, published in _public_items(page, observed_at):
        if kind != "user" or identity in seen or entity.get("_") != "User":
            continue
        access_hash = entity.get("access_hash")
        if (
            any(entity.get(k) for k in ("bot", "deleted", "min"))
            or type(access_hash) is not int
            or not access_hash
        ):
            continue
        seen.add(identity)
        username, _ = entity_username(entity)
        result.append(
            {
                "peer": types.InputPeerUser(identity, access_hash),
                "entity": entity,
                "peer_id": identity,
                "story_id": story["id"],
                "username": username or "",
                "observed_at": observed_at,
                "published_at": published,
            }
        )
    return result
