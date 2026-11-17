"""Bounded public-channel references; a published link is never a craft event."""

import math
import re
from datetime import datetime
from urllib.parse import urlsplit

from .models import as_dict, entity_username, validate_slug
from .storage import Store

_URL = re.compile(r"(?<![\w@/])https?://[^\s<>\"']+", re.IGNORECASE)
_MAX_TEXT = 16384


def _epoch(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Expected a finite nonnegative timestamp")
    if not math.isfinite(value) or not 0 <= value <= 253402300799:
        raise ValueError("Expected a finite nonnegative timestamp")
    return float(value)


def _slug(url):
    if not isinstance(url, str) or len(url) > _MAX_TEXT or any(ord(c) <= 32 for c in url):
        return None
    try:
        url.encode("utf-8")
        parsed = urlsplit(url)
        if parsed.scheme.lower() not in {"http", "https"} or parsed.netloc.lower() != "t.me":
            return None
        if not parsed.path.startswith("/nft/"):
            return None
        return validate_slug(parsed.path[5:])
    except ValueError:
        return None


def content_references(text, entities=None):
    """Return slug/quote/UTF16 spans, rejecting corrupt entity geometry."""
    if not isinstance(text, str) or len(text) > _MAX_TEXT:
        return []
    try:
        encoded = text.encode("utf-16-le")
    except UnicodeEncodeError:
        return []
    boundaries = {0}
    offset = 0
    for char in text:
        offset += 2 if ord(char) > 0xFFFF else 1
        boundaries.add(offset)
    if entities is None:
        entities = []
    if not isinstance(entities, list) or len(entities) > 1000:
        return []
    quotes, links = [], []
    for entity in entities:
        entity = as_dict(entity)
        if not isinstance(entity, dict):
            return []
        start, length = entity.get("offset"), entity.get("length")
        if (
            type(start) is not int
            or type(length) is not int
            or length <= 0
            or start not in boundaries
            or start + length not in boundaries
        ):
            return []
        kind = entity.get("_")
        if kind == "MessageEntityBlockquote":
            quotes.append((start, start + length))
        elif kind == "MessageEntityTextUrl":
            if slug := _slug(entity.get("url")):
                links.append((slug, start, length))
        elif kind == "MessageEntityUrl":
            url = encoded[start * 2 : (start + length) * 2].decode("utf-16-le")
            if url.startswith("t.me/"):
                url = "https://" + url
            if slug := _slug(url):
                links.append((slug, start, length))
    for match in _URL.finditer(text):
        if slug := _slug(match.group()):
            start = len(text[: match.start()].encode("utf-16-le")) // 2
            length = len(match.group().encode("utf-16-le")) // 2
            links.append((slug, start, length))
    result, seen = [], set()
    for slug, start, length in links:
        quoted = any(start < end and start + length > begin for begin, end in quotes)
        if (slug, quoted) not in seen:
            seen.add((slug, quoted))
            result.append(
                {"slug": slug, "quoted": quoted, "offset_utf16": start, "length_utf16": length}
            )
        if len(result) == 20:
            break
    return result


def extract_references(page, observed_at):
    observed_at = _epoch(observed_at)
    page = as_dict(page)
    if not isinstance(page, dict):
        return []
    messages, chats = page.get("messages"), page.get("chats")
    if not isinstance(messages, list) or not isinstance(chats, list):
        return []
    channels = {}
    for chat in chats[:1000]:
        chat = as_dict(chat)
        if (
            isinstance(chat, dict)
            and chat.get("_") == "Channel"
            and chat.get("broadcast") is True
            and not chat.get("min")
        ):
            username, _ = entity_username(chat)
            if username and type(chat.get("id")) is int and chat["id"] > 0:
                channels[chat["id"]] = username
    result, seen = [], set()
    for message in messages[:20]:
        message = as_dict(message)
        if not isinstance(message, dict) or message.get("_") != "Message":
            continue
        peer = as_dict(message.get("peer_id"))
        if (
            not isinstance(peer, dict)
            or "user_id" in peer
            or "chat_id" in peer
            or peer.get("_") not in {None, "PeerChannel"}
        ):
            continue
        channel_id, post_id = peer.get("channel_id"), message.get("id")
        if (
            type(channel_id) is not int
            or channel_id not in channels
            or type(post_id) is not int
            or post_id <= 0
        ):
            continue
        published = message.get("date")
        if isinstance(published, datetime):
            if published.tzinfo is None or published.utcoffset() is None:
                continue
            published = published.timestamp()
        try:
            published_at = _epoch(published)
        except ValueError:
            continue
        if published_at > observed_at:
            continue
        username = channels[channel_id]
        for link in content_references(message.get("message"), message.get("entities")):
            key = (channel_id, post_id, link["slug"], link["quoted"])
            if key in seen:
                continue
            seen.add(key)
            result.append(
                {
                    "source_kind": "public_post",
                    "peer_type": "channel",
                    "peer_id": channel_id,
                    "object_id": post_id,
                    "channel_id": channel_id,
                    "post_id": post_id,
                    "username": username,
                    "source_url": f"https://t.me/{username}/{post_id}",
                    **link,
                    "published_at": published_at,
                    "observed_at": observed_at,
                    "fresh": False,
                    "craft_time": None,
                }
            )
    return result


def reserve_search(store: Store, hashtag: str, now, interval=30):
    now, interval = _epoch(now), _epoch(interval)
    if interval < 30:
        raise ValueError("Public search interval must be at least 30 seconds")
    if not isinstance(hashtag, str) or not re.fullmatch(r"\w{1,64}", hashtag):
        raise ValueError("Expected a hashtag without #")
    with store.db:
        store.db.execute(
            "CREATE TABLE IF NOT EXISTS public_post_search_attempts("
            "hashtag TEXT PRIMARY KEY,last_attempt REAL NOT NULL)"
        )
        cursor = store.db.execute(
            "INSERT INTO public_post_search_attempts VALUES(?,?) "
            "ON CONFLICT(hashtag) DO UPDATE SET last_attempt=excluded.last_attempt "
            "WHERE public_post_search_attempts.last_attempt<=?",
            (hashtag.casefold(), now, now - interval),
        )
    return cursor.rowcount == 1


def store_references(store: Store, refs):
    fields = (
        "source_kind",
        "peer_type",
        "peer_id",
        "object_id",
        "slug",
        "quoted",
        "published_at",
        "observed_at",
        "username",
        "source_url",
        "fresh",
        "craft_time",
        "offset_utf16",
        "length_utf16",
    )
    inserted = 0
    with store.db:
        store.db.execute("""CREATE TABLE IF NOT EXISTS public_post_refs(
            source_kind TEXT NOT NULL, peer_type TEXT NOT NULL, peer_id INTEGER NOT NULL,
            object_id INTEGER NOT NULL, slug TEXT NOT NULL, quoted INTEGER NOT NULL,
            published_at REAL NOT NULL, observed_at REAL NOT NULL, username TEXT NOT NULL,
            source_url TEXT NOT NULL, fresh INTEGER NOT NULL CHECK(fresh=0),
            craft_time REAL CHECK(craft_time IS NULL), offset_utf16 INTEGER NOT NULL,
            length_utf16 INTEGER NOT NULL,
            PRIMARY KEY(source_kind,peer_type,peer_id,object_id,slug,quoted))""")
        for ref in refs:
            ref = ref | {"fresh": False, "craft_time": None}
            inserted += store.db.execute(
                f"INSERT INTO public_post_refs({','.join(fields)}) "
                f"VALUES({','.join('?' for _ in fields)}) "
                "ON CONFLICT(source_kind,peer_type,peer_id,object_id,slug,quoted) DO NOTHING",
                tuple(ref[field] for field in fields),
            ).rowcount
    return inserted
