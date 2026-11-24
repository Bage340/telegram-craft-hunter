"""Portals collection discovery, bounded pagination and durable listing observations."""

import json
import sqlite3
import time
from collections import Counter
from dataclasses import asdict, dataclass
from decimal import Decimal

CATALOG_TTL = 6 * 3600
CATALOG_MAX_AGE = 24 * 3600
HEAD_INTERVAL = 300
BACKFILL_INTERVAL = 6 * 3600
FRESH_FOR = 120
FEE_TTL = 600
PAUSE_REASONS = {"rate_limited", "access_blocked", "auth_rejected", "auth_required"}


@dataclass(frozen=True)
class Collection:
    id: str
    name: str
    volume: Decimal | None
    zero_commission: bool | None


class ListingStore:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS market_collections(
                id TEXT PRIMARY KEY, name TEXT NOT NULL, volume REAL, zero_commission INTEGER,
                active INTEGER NOT NULL DEFAULT 1,
                cursor TEXT, last_attempt REAL, last_head REAL,
                next_backfill REAL NOT NULL DEFAULT 0, last_was_head INTEGER NOT NULL DEFAULT 0,
                last_reason TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS market_listings(
                id TEXT PRIMARY KEY, collection TEXT NOT NULL, currency TEXT NOT NULL,
                price TEXT NOT NULL, first_seen REAL NOT NULL, last_seen REAL NOT NULL,
                quote TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS market_listings_fresh ON market_listings(last_seen);
            CREATE INDEX IF NOT EXISTS market_listings_collection
                ON market_listings(collection,last_seen);
            CREATE TABLE IF NOT EXISTS listing_events(
                id INTEGER PRIMARY KEY, listing TEXT NOT NULL, kind TEXT NOT NULL,
                at REAL NOT NULL, price TEXT NOT NULL, currency TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS listing_events_listing ON listing_events(listing,at);
            CREATE TABLE IF NOT EXISTS listing_scan_fee(
                id INTEGER PRIMARY KEY CHECK(id=1), observed_at REAL NOT NULL, rate TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS listing_scan_state(
                key TEXT PRIMARY KEY, stamp REAL NOT NULL
            );
        """)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def stamp(self, key, default):
        row = self.db.execute("SELECT stamp FROM listing_scan_state WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def _stamp(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO listing_scan_state VALUES(?,?)", (key, value))

    def pause(self, until):
        with self.db:
            self._stamp("retry", until)

    def refresh(self, collections, now):
        with self.db:
            self.db.execute("UPDATE market_collections SET active=0 WHERE active=1")
            self.db.executemany(
                """INSERT INTO market_collections(id,name,volume,zero_commission)
                VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,
                volume=excluded.volume, zero_commission=excluded.zero_commission, active=1""",
                [
                    (
                        c.id,
                        c.name,
                        float(c.volume) if c.volume is not None else None,
                        c.zero_commission,
                    )
                    for c in collections
                ],
            )
            self._stamp("catalog", now)

    def due(self, now, limit):
        return self.db.execute(
            """SELECT id, CASE WHEN cursor IS NOT NULL AND (last_was_head=1 OR last_head>?)
                               THEN cursor ELSE NULL END AS next_offset
               FROM market_collections
               WHERE active=1 AND (last_attempt IS NULL OR last_attempt <= ?)
                 AND (last_head IS NULL OR last_head <= ? OR cursor IS NOT NULL)
               ORDER BY last_attempt NULLS FIRST, volume DESC NULLS LAST, id LIMIT ?""",
            (now - HEAD_INTERVAL, now - 30, now - HEAD_INTERVAL, limit),
        ).fetchall()

    def cached_fee(self, now):
        row = self.db.execute(
            "SELECT rate FROM listing_scan_fee WHERE id=1 AND observed_at BETWEEN ? AND ?",
            (now - FEE_TTL, now),
        ).fetchone()
        return Decimal(row[0]) if row else None

    def save_fee(self, now, rate):
        if not isinstance(rate, Decimal) or not rate.is_finite() or not 0 <= rate < 1:
            raise ValueError("Invalid seller rate")
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO listing_scan_fee VALUES(1,?,?)", (now, str(rate))
            )

    def commission(self, collection):
        row = self.db.execute(
            "SELECT zero_commission FROM market_collections WHERE id=? AND active=1", (collection,)
        ).fetchone()
        return bool(row[0]) if row and row[0] in (0, 1) else None

    def failed(self, collection, reason, now):
        with self.db:
            self.db.execute(
                "UPDATE market_collections SET last_attempt=?,last_reason=? WHERE id=?",
                (now, reason, collection),
            )

    def record(self, collection, offset, page, now):
        counts = Counter()
        quotes = {quote.native_id: quote for quote in page.snapshot.quotes}
        quotes.pop(None, None)
        with self.db:
            for quote in quotes.values():
                counts[self._record(quote)] += 1
            if offset is None:
                self.db.execute(
                    """UPDATE market_collections SET last_head=?,last_attempt=?,last_was_head=1,
                       cursor=CASE WHEN cursor IS NULL AND next_backfill<=? THEN ? ELSE cursor END,
                       last_reason=? WHERE id=?""",
                    (now, now, now, page.next_cursor, self._coverage_reason(page), collection),
                )
            else:
                self.db.execute(
                    """UPDATE market_collections SET last_attempt=?,cursor=?,last_was_head=0,
                       next_backfill=CASE WHEN ? IS NULL THEN ? ELSE next_backfill END,
                       last_reason=? WHERE id=?""",
                    (
                        now,
                        page.next_cursor,
                        page.next_cursor,
                        now + BACKFILL_INTERVAL,
                        self._coverage_reason(page),
                        collection,
                    ),
                )
        return counts

    @staticmethod
    def _coverage_reason(page):
        return "offset_limit" if not page.terminal and page.next_cursor is None else ""

    def _record(self, quote):
        key, at, price = quote.native_id, quote.observed_at, str(quote.price)
        prior = self.db.execute(
            "SELECT currency,price,last_seen FROM market_listings WHERE id=?", (key,)
        ).fetchone()
        if prior and prior[2] > at:
            return "older_observations"
        kind = (
            "new"
            if prior is None
            else (
                "price_changed"
                if prior[0] != quote.currency or Decimal(prior[1]) != quote.price
                else "unchanged"
            )
        )
        self.db.execute(
            """INSERT INTO market_listings VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET currency=excluded.currency,price=excluded.price,
               collection=excluded.collection,last_seen=excluded.last_seen,quote=excluded.quote""",
            (
                key,
                quote.collection_id,
                quote.currency,
                price,
                at,
                at,
                json.dumps(asdict(quote), default=str),
            ),
        )
        if kind != "unchanged":
            self.db.execute(
                "INSERT INTO listing_events(listing,kind,at,price,currency) VALUES(?,?,?,?,?)",
                (key, kind, at, price, quote.currency),
            )
        return kind

    def listing_observations(self, collection, after):
        observations = {}
        for identity, price, seen, data in self.db.execute(
            "SELECT id,price,last_seen,quote FROM market_listings "
            "WHERE collection=? AND last_seen>=?",
            (collection, after),
        ):
            quote = json.loads(data)
            listed = quote.get("source_at")
            if type(listed) in (float, int) and 0 < listed <= seen and quote.get("single_gift"):
                observations[identity] = (Decimal(price), listed, seen)
        return observations

    def counts(self, now):
        collections, checked, pending = self.db.execute(
            """SELECT count(*),count(last_head),count(cursor)
               FROM market_collections WHERE active=1"""
        ).fetchone()
        tracked, fresh = self.db.execute(
            """SELECT count(*),coalesce(sum(last_seen>=? AND last_seen<=?
                AND collection IN (SELECT id FROM market_collections WHERE active=1)),0)
                FROM market_listings""",
            (now - FRESH_FOR, now),
        ).fetchone()
        return {
            "available_collections": collections,
            "checked_collections": checked,
            "pending_collections": pending,
            "tracked_listings": tracked,
            "fresh_listings": fresh,
        }


async def scan_catalog(
    source, store, *, page_budget=4, clock=time.time, screen=None, keep_scanning=None
):
    started = clock()
    calls, changes, scanned = [], Counter(), set()
    reason = ""
    catalog_at = store.stamp("catalog", float("-inf"))
    if store.stamp("retry", 0) > started:
        reason = "source_cooldown"
    elif started - catalog_at >= CATALOG_TTL:
        status, collections = await source.collections()
        calls.append({"side": "catalog", "status": status, "rows": len(collections)})
        if status == "ok":
            catalog_at = clock()
            store.refresh(collections, catalog_at)
        else:
            reason = status
            if status in PAUSE_REASONS:
                # The transport also persists the actual Retry-After or access cooldown.
                store.pause(clock() + 300)
    if not reason or (
        reason not in PAUSE_REASONS | {"source_cooldown"}
        and started - catalog_at <= CATALOG_MAX_AGE
    ):
        for collection, offset in store.due(clock(), page_budget):
            if keep_scanning and not keep_scanning():
                reason = "paused"
                break
            page = await source.listing_page(collection, offset)
            snapshot = page.snapshot
            now = clock()
            calls.append(
                {
                    "side": "ask",
                    "collection": collection,
                    "cursor": offset,
                    "status": snapshot.status,
                    "reason": snapshot.reason,
                    "rows": snapshot.rows,
                }
            )
            if snapshot.status in {"ok", "empty"}:
                scanned.add(collection)
                changes.update(store.record(collection, offset, page, now))
                if screen is not None:
                    pause = await screen.page(
                        collection,
                        snapshot.quotes,
                        store.commission(collection),
                    )
                    if pause:
                        reason = pause
                        store.pause(clock() + 30)
                        break
                continue
            reason = snapshot.reason
            store.failed(collection, reason, now)
            if reason in PAUSE_REASONS:
                store.pause(max(now + (30 if reason == "rate_limited" else 300), snapshot.retry_at))
                break
    return {
        "status": "unavailable" if reason and not scanned else "READ_ONLY",
        "reason": reason,
        "calls": calls,
        "collections_this_cycle": len(scanned),
        "new_listings": changes["new"],
        "price_changes": changes["price_changed"],
        "unchanged_listings": changes["unchanged"],
        **store.counts(clock()),
        "elapsed_seconds": round(clock() - started, 3),
    }
