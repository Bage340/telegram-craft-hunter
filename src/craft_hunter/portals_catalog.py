"""Portals collection discovery, bounded pagination and durable listing observations."""

import json
import sqlite3
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal, DecimalException

from .market_ask_context import FLOOR_BUCKET_SECONDS, OBSERVATION_AGE, ModelAsks
from .markets import quote_from_payload
from .portals_exit import entry_blocker
from .portals_price_updates import PRICE_UPDATE_INTERVAL, PriceUpdateFeed, PriorityClaim
from .portals_priority import PRIORITY_TTL, listing_priority

CATALOG_TTL = 6 * 3600
CATALOG_MAX_AGE = 24 * 3600
HEAD_INTERVAL = 300
BACKFILL_INTERVAL = 6 * 3600
FRESH_FOR = 120
FEE_TTL = 600
FLOOR_INTERVAL = 900
MARKET_HEAD_INTERVAL = 60
OWNER_WATCH_INTERVAL = 900
OWNER_WATCH_LIMIT = 12
OWNER_WATCH_PRIORITY = 14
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
            CREATE TABLE IF NOT EXISTS listing_price_episodes(
                listing TEXT NOT NULL, collection TEXT NOT NULL, listed_at REAL NOT NULL,
                currency TEXT NOT NULL, price TEXT NOT NULL, first_seen REAL NOT NULL,
                last_seen REAL NOT NULL, PRIMARY KEY(listing,listed_at,currency,price)
            );
            CREATE INDEX IF NOT EXISTS listing_episode_recent
                ON listing_price_episodes(collection,last_seen);
            CREATE TABLE IF NOT EXISTS listing_events(
                id INTEGER PRIMARY KEY, listing TEXT NOT NULL, kind TEXT NOT NULL,
                at REAL NOT NULL, price TEXT NOT NULL, currency TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS listing_events_listing ON listing_events(listing,at);
            CREATE TABLE IF NOT EXISTS model_floor_observations(
                collection TEXT NOT NULL, model TEXT NOT NULL,
                bucket INTEGER NOT NULL, observed REAL NOT NULL,
                floor TEXT NOT NULL, distinct_lots INTEGER NOT NULL,
                PRIMARY KEY(collection,model,bucket)
            );
            CREATE INDEX IF NOT EXISTS model_floor_age ON model_floor_observations(observed);
            CREATE TABLE IF NOT EXISTS listing_floor_scan(
                collection TEXT PRIMARY KEY, at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS listing_exact_presence(
                listing TEXT PRIMARY KEY, collection TEXT NOT NULL,
                status TEXT NOT NULL, observed REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS owner_listing_watch(
                listing TEXT PRIMARY KEY, added_at REAL NOT NULL, scheduled_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS listing_priority(
                listing TEXT PRIMARY KEY, observed REAL NOT NULL, expires REAL NOT NULL,
                priority INTEGER NOT NULL, retry REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS listing_scan_fee(
                id INTEGER PRIMARY KEY CHECK(id=1), observed_at REAL NOT NULL, rate TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS listing_scan_state(
                key TEXT PRIMARY KEY, stamp REAL NOT NULL
            );
        """)
        self.price_updates = PriceUpdateFeed(self.db)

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

    def floor_due(self, now):
        row = self.db.execute(
            """SELECT c.id FROM market_collections c
               LEFT JOIN listing_floor_scan f ON f.collection=c.id
               WHERE c.active=1 AND c.last_head IS NOT NULL AND
                 (f.at IS NULL OR f.at<=?)
               ORDER BY f.at NULLS FIRST, c.volume DESC NULLS LAST, c.id LIMIT 1""",
            (now - FLOOR_INTERVAL,),
        ).fetchone()
        return row[0] if row else None

    def record_floor(self, collection, page, now):
        worth = Counter()
        quotes = {q.native_id: q for q in page.snapshot.quotes if q.native_id}
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO listing_floor_scan VALUES(?,?)", (collection, now)
            )
            if page.snapshot.status in {"ok", "empty"}:
                for quote in quotes.values():
                    worth[self._record(quote)] += 1
        return worth

    def record_market_head(self, snapshot, now):
        counts = Counter()
        changed = defaultdict(list)
        quotes = {q.native_id: q for q in snapshot.quotes if q.native_id}
        with self.db:
            self._stamp("market_head", now)
            if snapshot.status in {"ok", "empty"}:
                for quote in quotes.values():
                    outcome = self._record(quote)
                    counts[outcome] += 1
                    if outcome in {"new", "price_changed", "price_drop"}:
                        changed[quote.collection_id].append(quote)
        return counts, changed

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

    def active_collection(self, collection):
        return (
            self.db.execute(
                "SELECT 1 FROM market_collections WHERE id=? AND active=1", (collection,)
            ).fetchone()
            is not None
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

    def _record(self, quote, *, queue_priority=True):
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
        if (
            kind == "price_changed"
            and prior[0] == quote.currency
            and Decimal(prior[1]) > quote.price
        ):
            kind = "price_drop"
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
        self._record_price_episode(quote)
        if kind != "unchanged":
            self.db.execute(
                "INSERT INTO listing_events(listing,kind,at,price,currency) VALUES(?,?,?,?,?)",
                (key, "price_changed" if kind == "price_drop" else kind, at, price, quote.currency),
            )
            if queue_priority:
                previous_price = Decimal(prior[1]) if kind == "price_drop" else None
                self._record_priority(quote, kind, previous_price)
        return kind

    def _record_priority(self, quote, kind, previous_price):
        score = listing_priority(quote, kind)
        if score and previous_price is not None and previous_price > quote.price:
            score += int(min(20, (previous_price - quote.price) * 40 / previous_price))
        if score:
            since = quote.observed_at if kind == "price_drop" else quote.source_at
            self.db.execute(
                """INSERT INTO listing_priority VALUES(?,?,?,?,?)
                   ON CONFLICT(listing) DO UPDATE SET observed=excluded.observed,
                   expires=excluded.expires,priority=excluded.priority""",
                (quote.native_id, quote.observed_at, since + PRIORITY_TTL, score, 0),
            )
        else:
            self.db.execute("DELETE FROM listing_priority WHERE listing=?", (quote.native_id,))

    def exact_presence(self, listing):
        return self.db.execute(
            "SELECT status,observed FROM listing_exact_presence WHERE listing=?",
            (listing,),
        ).fetchone()

    def mark_exact_presence(self, listing, collection, status, now):
        if status not in {"observed", "not_listed"}:
            raise ValueError("Invalid exact listing observation")
        with self.db:
            self.db.execute(
                """INSERT INTO listing_exact_presence VALUES(?,?,?,?)
                   ON CONFLICT(listing) DO UPDATE SET status=excluded.status,
                       observed=excluded.observed
                   WHERE collection=excluded.collection AND observed<=excluded.observed""",
                (listing, collection, status, now),
            )

    def known_quote(self, listing):
        row = self.db.execute("SELECT quote FROM market_listings WHERE id=?", (listing,)).fetchone()
        return quote_from_payload(json.loads(row[0])) if row else None

    def set_owner_watch(self, listing, watching, now):
        with self.db:
            if not watching:
                removed = self.db.execute(
                    "DELETE FROM owner_listing_watch WHERE listing=?", (listing,)
                )
                self.db.execute(
                    "DELETE FROM listing_priority WHERE listing=? AND priority=?",
                    (listing, OWNER_WATCH_PRIORITY),
                )
                return removed.rowcount == 1
            if self.db.execute(
                "SELECT 1 FROM owner_listing_watch WHERE listing=?", (listing,)
            ).fetchone():
                return True
            if (
                self.db.execute("SELECT count(*) FROM owner_listing_watch").fetchone()[0]
                >= OWNER_WATCH_LIMIT
            ):
                return False
            return (
                self.db.execute(
                    """INSERT INTO owner_listing_watch
                   SELECT id,?,0 FROM market_listings WHERE id=? AND currency='GRAM'""",
                    (now, listing),
                ).rowcount
                == 1
            )

    def owner_watch(self, now):
        return tuple(
            quote_from_payload(json.loads(row[0]))
            for row in self.db.execute(
                """SELECT m.quote FROM owner_listing_watch w
                   JOIN market_listings m ON m.id=w.listing
                   WHERE w.added_at<=? ORDER BY w.added_at DESC,w.listing""",
                (now,),
            )
        )

    def queue_discount_review(self, quote, now):
        if (
            entry_blocker(quote, now)
            or quote.source_at is None
            or not 0 <= now - quote.source_at <= PRIORITY_TTL
        ):
            return False
        with self.db:
            return (
                self.db.execute(
                    """INSERT INTO listing_priority VALUES(?,?,?,?,?)
                   ON CONFLICT(listing) DO UPDATE SET
                     observed=CASE WHEN expires<=? THEN excluded.observed ELSE observed END,
                     expires=CASE WHEN expires<=? THEN excluded.expires ELSE expires END,
                     retry=CASE WHEN expires<=? THEN excluded.retry ELSE retry END,
                     priority=excluded.priority
                   WHERE listing_priority.expires<=?
                      OR listing_priority.priority<excluded.priority""",
                    (
                        quote.native_id,
                        quote.observed_at,
                        quote.source_at + PRIORITY_TTL,
                        18,
                        0,
                        now,
                        now,
                        now,
                        now,
                    ),
                ).rowcount
                == 1
            )

    def queue_owner_review(self, now):
        with self.db:
            row = self.db.execute(
                """SELECT w.listing FROM owner_listing_watch w
                   JOIN market_listings m ON m.id=w.listing
                   JOIN market_collections c ON c.id=m.collection
                   WHERE c.active=1 AND m.currency='GRAM' AND w.scheduled_at<=? AND w.added_at<=?
                   ORDER BY w.scheduled_at,w.added_at,w.listing LIMIT 1""",
                (now - OWNER_WATCH_INTERVAL, now),
            ).fetchone()
            if row is None:
                return False
            listing = row[0]
            self.db.execute(
                """INSERT INTO listing_priority VALUES(?,?,?,?,?)
                   ON CONFLICT(listing) DO UPDATE SET
                     observed=excluded.observed,expires=excluded.expires,
                     priority=excluded.priority,retry=excluded.retry
                   WHERE listing_priority.expires<=excluded.observed
                      OR listing_priority.priority<excluded.priority""",
                (listing, now, now + PRIORITY_TTL, OWNER_WATCH_PRIORITY, 0),
            )
            self.db.execute(
                "UPDATE owner_listing_watch SET scheduled_at=? WHERE listing=?", (now, listing)
            )
            return True

    def queue_watch_review(self, listing, collection, now):
        with self.db:
            found = self.db.execute(
                "SELECT 1 FROM market_listings m JOIN market_collections c ON c.id=m.collection "
                "WHERE m.id=? AND m.collection=? AND c.active=1 AND m.last_seen BETWEEN ? AND ?",
                (listing, collection, now - 3600, now),
            ).fetchone()
            if found is None:
                return None
            return (
                self.db.execute(
                    "INSERT OR IGNORE INTO listing_priority VALUES(?,?,?,?,?)",
                    (listing, now, now + PRIORITY_TTL, 0, 0),
                ).rowcount
                == 1
            )

    def claim_priority(self, now, exclude, predicate, *, allow_events=False, allow_watchlist=False):
        with self.db:
            self.db.execute("DELETE FROM listing_priority WHERE expires<=?", (now,))
            self.db.execute("DELETE FROM portals_price_hints WHERE expires<=?", (now,))
            candidates = self.db.execute(
                """SELECT p.listing,m.collection,p.observed,m.quote,p.priority,
                          NULL,NULL,w.listing IS NOT NULL FROM listing_priority p
                   JOIN market_listings m ON m.id=p.listing
                   JOIN market_collections c ON c.id=m.collection
                   LEFT JOIN owner_listing_watch w ON w.listing=p.listing
                   WHERE c.active=1 AND p.retry<=? AND p.observed<=?
                     AND (? OR p.priority>0)
                   UNION ALL
                   SELECT h.listing,h.collection,h.observed,m.quote,h.priority,
                          h.source_at,h.price,w.listing IS NOT NULL
                   FROM portals_price_hints h
                   LEFT JOIN market_listings m ON m.id=h.listing
                   JOIN market_collections c ON c.id=h.collection
                   LEFT JOIN owner_listing_watch w ON w.listing=h.listing
                   WHERE ? AND c.active=1 AND h.priority>0 AND h.retry<=? AND h.observed<=?
                     AND h.source_at<=?
                     AND (m.collection IS NULL OR m.collection=h.collection)
                     AND (h.retry>0 OR m.last_seen IS NULL OR m.last_seen<h.source_at)
                   ORDER BY 5 DESC,3 DESC,1""",
                (now, now, allow_watchlist, allow_events, now, now, now),
            )
            for listing, collection, observed, data, _, event_at, price, personal in candidates:
                if listing in exclude or (
                    not personal
                    and data is not None
                    and predicate
                    and not predicate(quote_from_payload(json.loads(data)))
                ):
                    continue
                self.db.execute(
                    "UPDATE listing_priority SET retry=? WHERE listing=?", (now + 90, listing)
                )
                if allow_events:
                    self.db.execute(
                        "UPDATE portals_price_hints SET retry=? WHERE listing=? AND source_at<=?",
                        (now + 90, listing, now),
                    )
                return PriorityClaim(
                    listing,
                    collection,
                    observed,
                    event_at,
                    data is None,
                    Decimal(price) if price is not None else None,
                )
        return None

    def record_priority_detail(self, quote, *, queue_priority=True):
        with self.db:
            return self._record(quote, queue_priority=queue_priority)

    def finish_priority(self, listing, observed, *, checked_at=None):
        with self.db:
            self.db.execute(
                "DELETE FROM listing_priority WHERE listing=? AND observed<=?", (listing, observed)
            )
            self.price_updates.finish(
                listing, observed, observed if checked_at is None else checked_at
            )

    def pending_priorities(self, now, *, allow_events=False, allow_watchlist=False):
        return self.db.execute(
            """SELECT count(*) FROM (
                 SELECT p.listing FROM listing_priority p
                 JOIN market_listings m ON m.id=p.listing
                 JOIN market_collections c ON c.id=m.collection
                 WHERE c.active=1 AND p.expires>? AND (? OR p.priority>0)
                 UNION
                 SELECT h.listing FROM portals_price_hints h
                 JOIN market_collections c ON c.id=h.collection
                 LEFT JOIN market_listings m ON m.id=h.listing
                 WHERE ? AND c.active=1 AND h.priority>0 AND h.expires>?
                   AND (m.collection IS NULL OR m.collection=h.collection)
                   AND (h.retry>0 OR m.last_seen IS NULL OR m.last_seen<h.source_at)
               )""",
            (now, allow_watchlist, allow_events, now),
        ).fetchone()[0]

    def _record_price_episode(self, quote):
        listed = quote.source_at
        seen = quote.observed_at
        if (
            listed is None
            or not 0 < listed <= seen
            or quote.status != "active"
            or quote.single_gift is not True
            or quote.self_owned is not False
        ):
            return
        self.db.execute(
            """INSERT INTO listing_price_episodes VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(listing,listed_at,currency,price) DO UPDATE SET
               first_seen=min(first_seen,excluded.first_seen),
               last_seen=max(last_seen,excluded.last_seen)""",
            (
                quote.native_id,
                quote.collection_id,
                listed,
                quote.currency,
                str(quote.price.normalize()),
                seen,
                seen,
            ),
        )

    def model_asks(self, collection, now):
        rows = self.db.execute(
            """SELECT m.quote FROM market_listings m WHERE m.collection=? AND m.currency='GRAM'
               AND m.last_seen BETWEEN ? AND ? AND NOT EXISTS(
                   SELECT 1 FROM listing_exact_presence p
                   WHERE p.listing=m.id AND p.collection=m.collection
                     AND p.status='not_listed' AND p.observed>=m.last_seen AND p.observed<=?
               )""",
            (collection, now - OBSERVATION_AGE, now, now),
        )
        return ModelAsks(
            (quote_from_payload(json.loads(row[0])) for row in rows), collection=collection, now=now
        )

    def record_model_floors(self, index):
        now = index.now
        bucket = int(now // FLOOR_BUCKET_SECONDS)
        floors = index.floors()
        if not floors:
            return
        with self.db:
            self.db.executemany(
                "INSERT OR IGNORE INTO model_floor_observations VALUES(?,?,?,?,?,?)",
                (
                    (index.collection, model, bucket, now, str(price), size)
                    for model, (price, size) in floors.items()
                ),
            )
            self.db.execute(
                "DELETE FROM model_floor_observations WHERE observed<?", (now - 172800,)
            )

    def past_model_floor(self, collection, model, now):
        row = self.db.execute(
            "SELECT floor,observed,distinct_lots FROM model_floor_observations "
            "WHERE collection=? AND model=? AND bucket BETWEEN ? AND ? "
            "AND observed BETWEEN ? AND ? ORDER BY bucket DESC LIMIT 1",
            (
                collection,
                model,
                int((now - 86400) // FLOOR_BUCKET_SECONDS),
                int((now - 3600) // FLOOR_BUCKET_SECONDS),
                now - 86400,
                now - 3600,
            ),
        ).fetchone()
        return (Decimal(row[0]), *row[1:]) if row else None

    def listing_observations(self, collection, after):
        observations = defaultdict(list)
        for identity, price, listed, seen in self.db.execute(
            "SELECT listing,price,listed_at,first_seen FROM listing_price_episodes "
            "WHERE collection=? AND currency='GRAM' AND last_seen>=?",
            (collection, after),
        ):
            observations[identity].append((Decimal(price), listed, seen))
        for identity, price, seen, data in self.db.execute(
            "SELECT id,price,last_seen,quote FROM market_listings "
            "WHERE collection=? AND currency='GRAM' AND last_seen>=?",
            (collection, after),
        ):
            quote = json.loads(data)
            listed = quote.get("source_at")
            if (
                type(listed) in (float, int)
                and 0 < listed <= seen
                and quote.get("single_gift") is True
                and quote.get("self_owned") is False
                and quote.get("status") == "active"
            ):
                observations[identity].append((Decimal(price), listed, seen))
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


def _watch_priority(quotes, model_book=None):
    ratios = []
    for quote in quotes:
        if quote.market_floor is not None:
            try:
                ratios.append(quote.price / quote.market_floor)
            except DecimalException:
                continue
    below_model = model_book is not None and any(
        context.discounted for quote in quotes if (context := model_book.context_for(quote))
    )
    return not below_model, min(ratios, default=Decimal("Infinity")), -len(quotes)


async def _priority_read(source, store, screen, claim, clock, keep_scanning):
    listing, collection, observed = claim.listing, claim.collection, claim.observed
    snapshot = await source.detail(collection, listing)
    checked_at = clock()
    if snapshot.reason in PAUSE_REASONS:
        wait = 30 if snapshot.reason == "rate_limited" else 300
        store.pause(max(clock() + wait, snapshot.retry_at))
        return snapshot, "", snapshot.reason, checked_at
    if snapshot.status == "empty" and snapshot.rows == 0:
        store.mark_exact_presence(listing, collection, "not_listed", checked_at)
        store.finish_priority(listing, observed, checked_at=checked_at)
    elif snapshot.status == "ok" and len(snapshot.quotes) == 1:
        quote = snapshot.quotes[0]
        if quote.native_id == listing and quote.collection_id == collection:
            if not entry_blocker(quote, checked_at):
                store.mark_exact_presence(listing, collection, "observed", checked_at)
            kind = store.record_priority_detail(quote)
            pause = await screen.page(
                collection, (quote,), store.commission(collection), sample="ask_priority"
            )
            if pause:
                store.pause(clock() + 30)
            elif not keep_scanning or keep_scanning():
                store.finish_priority(
                    listing, max(observed, quote.observed_at), checked_at=checked_at
                )
            return snapshot, kind, pause, checked_at
    return snapshot, "", "", checked_at


async def _price_update_read(source, store, clock):
    offset = store.price_updates.offset()
    page = await source.price_update_page(offset)
    now = clock()
    with store.db:
        store._stamp("price_updates", now)
    counts = store.price_updates.ingest(page, offset, now)
    if page.reason in PAUSE_REASONS:
        wait = 30 if page.reason == "rate_limited" else 300
        store.pause(max(now + wait, page.retry_at))
    call = {
        "side": "price_update",
        "status": page.status,
        "reason": page.reason,
        "rows": page.rows,
        "cursor": offset,
    }
    return call, counts


def _event_detail_stats(claim, snapshot, kind, checked_at):
    if claim.event_at is None:
        return {}
    counts = {
        "exact_checked": 1,
        "event_to_detail_s": round(checked_at - claim.event_at, 3),
        "observed_to_detail_s": round(checked_at - claim.observed, 3),
    }
    if not kind:
        counts["exact_unavailable"] = 1
        return counts
    quote = snapshot.quotes[0]
    if entry_blocker(quote, checked_at):
        counts["exact_ineligible"] = 1
        return counts
    counts["exact_active"] = 1
    counts["exact_event_only"] = int(claim.event_only)
    counts["exact_drop_confirmed"] = int(quote.price <= claim.event_price)
    return counts


async def scan_catalog(
    source,
    store,
    *,
    page_budget=4,
    clock=time.time,
    screen=None,
    keep_scanning=None,
    cheap_sample=False,
    market_watch=False,
    priority_watch=False,
    price_update_watch=False,
):
    started = clock()
    calls, changes, scanned = [], Counter(), set()
    reason = ""
    watch_changes = priority_checked = 0
    head_candidates = {}
    price_updates = store.price_updates.stats() if price_update_watch else {}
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
        watch_due = (
            market_watch
            and page_budget >= 4
            and started - store.stamp("market_head", float("-inf")) >= MARKET_HEAD_INTERVAL
            and (not keep_scanning or keep_scanning())
        )
        if watch_due:
            head = await source.market_head()
            now = clock()
            page_budget -= 1
            counted, groups = store.record_market_head(head, now)
            changes.update(counted)
            watch_changes = counted["new"] + counted["price_changed"] + counted["price_drop"]
            calls.append(
                {
                    "side": "market_head",
                    "status": head.status,
                    "reason": head.reason,
                    "rows": head.rows,
                    "collections": len({q.collection_id for q in head.quotes}),
                }
            )
            if head.reason in PAUSE_REASONS:
                reason = head.reason
                store.pause(max(now + (30 if reason == "rate_limited" else 300), head.retry_at))
                page_budget = 0
            elif groups and screen is not None and (not keep_scanning or keep_scanning()):
                for collection, quotes in groups.items():
                    if not store.active_collection(collection):
                        continue
                    filtered = [q for q in quotes if screen.filters is None or screen.filters(q)]
                    if not filtered:
                        continue
                    book = store.model_asks(collection, now)
                    head_candidates[collection] = (filtered, book)
                    if priority_watch:
                        for quote in filtered:
                            context = book.context_for(quote)
                            if context and context.discounted:
                                store.queue_discount_review(quote, now)
        if (
            price_update_watch
            and page_budget >= 2
            and started - store.stamp("price_updates", float("-inf")) >= PRICE_UPDATE_INTERVAL
            and (not keep_scanning or keep_scanning())
        ):
            page_budget -= 1
            call, counts = await _price_update_read(source, store, clock)
            calls.append(call)
            price_updates.update(counts)
            if call["reason"] in PAUSE_REASONS:
                reason = call["reason"]
                page_budget = 0
        if (
            priority_watch
            and page_budget >= 2
            and screen is not None
            and (not keep_scanning or keep_scanning())
        ):
            store.queue_owner_review(clock())
            if getattr(screen, "watchlist_enabled", False):
                screen.queue_watch_reviews(clock())
        if (
            priority_watch
            and page_budget >= 2
            and screen is not None
            and (not keep_scanning or keep_scanning())
            and (
                claim := store.claim_priority(
                    clock(),
                    screen.seen,
                    screen.filters,
                    allow_events=price_update_watch,
                    allow_watchlist=getattr(screen, "watchlist_enabled", False),
                )
            )
        ):
            page_budget -= 1
            priority_checked += 1
            snapshot, outcome, pause, checked_at = await _priority_read(
                source, store, screen, claim, clock, keep_scanning
            )
            calls.append(
                {
                    "side": "ask_priority",
                    "collection": claim[1],
                    "status": snapshot.status,
                    "reason": snapshot.reason,
                    "rows": snapshot.rows,
                    "queue_wait_seconds": round(max(0, checked_at - claim.observed), 3),
                    "price_event": claim.event_at is not None,
                }
            )
            price_updates.update(_event_detail_stats(claim, snapshot, outcome, checked_at))
            if outcome:
                scanned.add(claim[1])
                changes[outcome] += 1
            if pause:
                reason = pause
                page_budget = 0
        if (
            head_candidates
            and page_budget > 0
            and not reason
            and (not keep_scanning or keep_scanning())
        ):
            collection, (quotes, _) = min(
                head_candidates.items(), key=lambda item: _watch_priority(*item[1])
            )
            pause = await screen.page(
                collection, quotes, store.commission(collection), sample="market_head"
            )
            if pause:
                reason = pause
                store.pause(clock() + 30)
                page_budget = 0
        floor = store.floor_due(clock()) if cheap_sample and page_budget > 1 else None
        jobs = [(floor, None, True)] if floor else []
        rotation = store.due(clock(), page_budget)
        for collection, offset in rotation:
            if collection != floor and len(jobs) < page_budget:
                jobs.append((collection, offset, False))
        for collection, offset, cheapest in jobs:
            if keep_scanning and not keep_scanning():
                reason = "paused"
                break
            page = (
                await source.floor_page(collection)
                if cheapest
                else await source.listing_page(collection, offset)
            )
            snapshot = page.snapshot
            now = clock()
            calls.append(
                {
                    "side": "ask_floor" if cheapest else "ask",
                    "collection": collection,
                    "cursor": offset,
                    "status": snapshot.status,
                    "reason": snapshot.reason,
                    "rows": snapshot.rows,
                }
            )
            if cheapest:
                changes.update(store.record_floor(collection, page, now))
            if snapshot.status in {"ok", "empty"}:
                scanned.add(collection)
                if not cheapest:
                    changes.update(store.record(collection, offset, page, now))
                if screen is not None:
                    pause = await screen.page(
                        collection,
                        snapshot.quotes,
                        store.commission(collection),
                        sample="ask_floor" if cheapest else "ask",
                    )
                    if pause:
                        reason = pause
                        store.pause(clock() + 30)
                        break
                continue
            reason = snapshot.reason
            if not cheapest:
                store.failed(collection, reason, now)
            if reason in PAUSE_REASONS:
                store.pause(max(now + (30 if reason == "rate_limited" else 300), snapshot.retry_at))
                break
        if screen is not None and not reason:
            reason = await screen.backfill(store)
            if reason:
                store.pause(clock() + 30)
    return {
        "status": "unavailable" if reason and not scanned else "READ_ONLY",
        "reason": reason,
        "calls": calls,
        "collections_this_cycle": len(scanned),
        "market_head_changes": watch_changes,
        "new_listings": changes["new"],
        "price_changes": changes["price_changed"] + changes["price_drop"],
        "price_drops": changes["price_drop"],
        "priority_checked": priority_checked,
        "priority_pending": (
            store.pending_priorities(
                clock(),
                allow_events=price_update_watch,
                allow_watchlist=getattr(screen, "watchlist_enabled", False),
            )
            if priority_watch
            else 0
        ),
        **({"price_updates": price_updates} if price_update_watch else {}),
        "unchanged_listings": changes["unchanged"],
        **store.counts(clock()),
        "elapsed_seconds": round(clock() - started, 3),
    }
