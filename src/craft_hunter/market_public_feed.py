"""Bounded cached observations from an explicitly configured official public channel."""

import asyncio
import json
import time
from dataclasses import asdict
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
        now = time.time()
        with MarketCache(folder / f"v15-{self.market}.sqlite3", refresh_seconds=900) as cache:
            result = cache.read(self, "*", self.side, now=now)
            added, total = self._record_posts(cache.db, result, time.time())
        rows = result.quotes
        summary = {
            "status": self.label if result.status == "ok" else "unavailable",
            "reason": result.reason,
            "sample": len(rows),
            "collections": len({q.collection_id for q in rows}),
            "latest_post_at": max((q.source_at for q in rows), default=None),
            "stale": result.stale,
            "current_quotes": 0,
            "archived_new": added,
            "archived_30d": total,
        }
        if self.market == "mrkt-reported-sales":
            summary["source_context_links"] = sum(bool(q.source_context_url) for q in rows)
        return summary

    def _record_posts(self, db, snapshot, now):
        db.execute("""
            CREATE TABLE IF NOT EXISTS public_post_history(
                post_id TEXT PRIMARY KEY, published_at REAL NOT NULL, payload TEXT NOT NULL
            )
        """)
        rows = [
            (quote.event_id, quote.source_at, json.dumps(asdict(quote), default=str))
            for quote in snapshot.quotes
            if quote.event_id
            and quote.source_at is not None
            and 0 <= quote.source_at <= now
            and quote.status in {"announced", "reported_sale"}
        ]
        added = 0
        if rows and snapshot.status == "ok" and not snapshot.stale:
            added = db.executemany(
                "INSERT OR IGNORE INTO public_post_history VALUES(?,?,?)", rows
            ).rowcount
        db.execute(
            "CREATE INDEX IF NOT EXISTS public_post_history_time "
            "ON public_post_history(published_at)"
        )
        total = db.execute(
            "SELECT count(*) FROM public_post_history WHERE published_at BETWEEN ? AND ?",
            (now - 30 * 86400, now),
        ).fetchone()[0]
        return added, total
