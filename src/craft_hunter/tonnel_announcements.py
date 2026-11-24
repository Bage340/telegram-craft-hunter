"""Official Tonnel published listings as observations, without current market claims."""

import asyncio
import re
import time
from datetime import datetime
from decimal import Decimal
from urllib.error import HTTPError

from .markets import MarketCache, MarketSnapshot, Quote, retry_time
from .public_controls import fetch_public_channel, parse_public_posts

CHANNEL = "TonnelGift"
SOURCE = "https://t.me/s/" + CHANNEL
LOT = re.compile(r"https://t\.me/tonnel_network_bot/gift\?startapp=([1-9][0-9]{0,14})")
COLLECTION = re.compile(r"([^#\n]{1,80}) #([1-9][0-9]{0,11})")
PRICE = re.compile(r"Price: ([0-9]{1,12}(?:\.[0-9]{1,9})?) \$(TON|TONNEL|USDT)")
TRAIT = re.compile(r"(Model|Backdrop|Symbol): (.{1,90}?)\s*\((?:[0-9.]+%|[A-Za-z]+)\)")


def parse_announcements(html, *, now):
    quotes = []
    for post in parse_public_posts(html, CHANNEL):
        quote = _quote(post, now)
        if quote is not None:
            quotes.append(quote)
    return tuple(quotes)


def _quote(post, now):
    lines = [line.strip() for line in "".join(post["text"]).splitlines() if line.strip()]
    if len(lines) < 6 or lines[0] != "New Gift Listed":
        return None
    names = COLLECTION.fullmatch(lines[1])
    if names is None:
        return None
    try:
        published = datetime.fromisoformat(post["date"])
    except (TypeError, ValueError):
        return None
    if published.tzinfo is None or not 0 < published.timestamp() <= now:
        return None
    name, number = names.groups()
    prices = [match.groups() for line in lines if (match := PRICE.fullmatch(line))]
    if len(prices) != 1 or (amount := Decimal(prices[0][0])) <= 0:
        return None
    traits = [
        (match[1].lower(), match[2].strip()) for line in lines if (match := TRAIT.fullmatch(line))
    ]
    if len(traits) != 3 or {kind for kind, _ in traits} != {"model", "backdrop", "symbol"}:
        return None
    slugs = set(post["slugs"])
    links = {href for href in post["links"] if LOT.fullmatch(href)}
    if len(slugs) != 1 or len(links) != 1:
        return None
    slug, link = slugs.pop(), links.pop()
    if slug.rsplit("-", 1)[-1] != number:
        return None
    return Quote(
        "tonnel",
        name,
        "ask",
        amount,
        prices[0][1],
        now,
        published.timestamp(),
        depth=0,
        status="announced",
        source=f"https://t.me/{CHANNEL}/{post['post_id']}",
        source_confidence="official_public_announcement",
        attributes=tuple(traits),
        native_id=LOT.fullmatch(link)[1],
        telegram_reference=slug,
        gift_number=int(number),
        gift_name=name,
        exact_url=link,
        exact_url_source="official_tonnel_public_post",
        unknown_reasons=("current_listing_unverified", "liquidity_unverified", "fees_unknown"),
        event_id=str(post["post_id"]),
    )


class TonnelAnnouncements:
    market = "tonnel_announcements"

    def fetch(self, collection_id, side, *, now):
        if collection_id != "*" or side != "ask":
            raise ValueError("Expected one public announcements observation")
        try:
            html, received, _ = fetch_public_channel(CHANNEL)
            quotes = parse_announcements(html, now=received)
        except HTTPError as exc:
            reason = f"http_{exc.code}"
            until = retry_time(exc.headers, now) if exc.code == 429 else now + 86400
            return MarketSnapshot("tonnel", "unavailable", reason=reason, retry_at=until)
        except (OSError, ValueError):
            return MarketSnapshot("tonnel", "unavailable", reason="public_channel_read_failed")
        if not quotes:
            return MarketSnapshot("tonnel", "unavailable", reason="no_recognized_public_posts")
        return MarketSnapshot("tonnel", "ok", quotes, rows=len(quotes))


async def collect_announcements(folder):
    def collect():
        with MarketCache(folder / "v15-tonnel-announcements.sqlite3", refresh_seconds=900) as cache:
            result = cache.read(TonnelAnnouncements(), "*", "ask", now=time.time())
        rows = result.quotes
        return {
            "status": "ANNOUNCEMENTS_ONLY" if result.status == "ok" else "unavailable",
            "reason": result.reason,
            "sample": len(rows),
            "collections": len({q.collection_id for q in rows}),
            "latest_post_at": max((q.source_at for q in rows), default=None),
            "stale": result.stale,
            "current_quotes": 0,
        }

    return await asyncio.to_thread(collect)
