"""Bounded cached observations from an explicitly configured official public channel."""

import asyncio
import time
from datetime import datetime
from urllib.error import HTTPError

from .markets import MarketCache, MarketSnapshot, retry_time
from .public_controls import fetch_public_channel


def post_time(post, now):
    try:
        date = datetime.fromisoformat(post["date"])
        if date.tzinfo is not None and 0 < (stamp := date.timestamp()) <= now:
            return stamp
    except (TypeError, ValueError, OSError, OverflowError):
        return None
    return None


class PublicFeed:
    def __init__(self, market, channel, side, label, parse):
        self.market, self.channel, self.side = market, channel, side
        self.label, self.parse = label, parse

    def fetch(self, collection_id, side, *, now):
        if collection_id != "*" or side != self.side:
            raise ValueError("Unexpected public feed scope")
        try:
            html, received, _ = fetch_public_channel(self.channel)
            quotes = self.parse(html, now=received)
        except HTTPError as exc:
            until = retry_time(exc.headers, now) if exc.code == 429 else now + 86400
            return MarketSnapshot(
                self.market, "unavailable", reason=f"http_{exc.code}", retry_at=until
            )
        except (OSError, ValueError):
            return MarketSnapshot(self.market, "unavailable", reason="public_channel_read_failed")
        if not quotes:
            return MarketSnapshot(self.market, "unavailable", reason="no_recognized_public_posts")
        return MarketSnapshot(self.market, "ok", quotes, rows=len(quotes))

    async def collect(self, folder):
        return await asyncio.to_thread(self._collect, folder)

    def _collect(self, folder):
        with MarketCache(folder / f"v15-{self.market}.sqlite3", refresh_seconds=900) as cache:
            result = cache.read(self, "*", self.side, now=time.time())
        rows = result.quotes
        return {
            "status": self.label if result.status == "ok" else "unavailable",
            "reason": result.reason,
            "sample": len(rows),
            "collections": len({q.collection_id for q in rows}),
            "latest_post_at": max((q.source_at for q in rows), default=None),
            "stale": result.stale,
            "current_quotes": 0,
        }
