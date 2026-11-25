"""Durable completed-sale evidence and conservative native-currency comparisons."""

import hashlib
import json
import math
import sqlite3
from dataclasses import dataclass
from decimal import Decimal
from statistics import median
from time import time

from .markets import Quote
from .valuation import classify_number

DAY = 86400
DISPLAY_SALE_DAYS = (7, 30)
TRAITS = ("model", "backdrop", "symbol")


@dataclass(frozen=True)
class SaleWindow:
    days: int
    coverage: str
    observed: int
    count: int | None = None
    mean: Decimal | None = None
    median: Decimal | None = None
    conservative_exit: Decimal | None = None
    exact: int = 0
    relaxed: int = 0
    confidence: str = "LOW_SAMPLE"
    flags: tuple[str, ...] = ()
    linked_sales: int = 0
    median_listed_seconds: float | None = None
    distinct_exact: int | None = None
    exact_number_sales: int = 0
    exact_number_median: Decimal | None = None
    independent_median: Decimal | None = None
    sale_days: int = 0
    newest_exact_at: float | None = None
    listed_low_seconds: float | None = None
    listed_high_seconds: float | None = None
    priced_durations: tuple[tuple[Decimal, float], ...] | None = None


def sale_identity(quote):
    source_at = quote.source_stamp or format(quote.source_at, ".6f")
    return (
        quote.event_id
        or hashlib.sha256(
            json.dumps(
                [quote.native_id, source_at, str(quote.price.normalize()), quote.currency]
            ).encode()
        ).hexdigest()
    )


def _encode_sale(quote):
    if (
        quote.side != "trade"
        or quote.status != "completed"
        or not quote.native_id
        or quote.source_at is None
        or not math.isfinite(quote.source_at)
        or not math.isfinite(quote.observed_at)
        or not quote.price.is_finite()
        or quote.price <= 0
        or not quote.currency
    ):
        raise ValueError("Invalid completed sale")
    identity = sale_identity(quote)
    quality = "NATIVE_ID" if quote.event_id else "COMPOSITE"
    attributes = json.dumps(dict(quote.attributes), ensure_ascii=False, sort_keys=True)
    return (
        quote.market,
        identity,
        quality,
        quote.collection_id,
        quote.currency,
        quote.native_id,
        quote.source_at,
        quote.observed_at,
        str(quote.price),
        attributes,
        quote.unit_price_verified,
        quote.gift_number
        if type(quote.gift_number) is int and 0 < quote.gift_number < 2**63
        else None,
    )


class SaleStore:
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=15)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS completed_sales(
                market TEXT NOT NULL, event_id TEXT NOT NULL, identity_quality TEXT NOT NULL,
                collection TEXT NOT NULL, currency TEXT NOT NULL, gift TEXT NOT NULL,
                source_at REAL NOT NULL, received_at REAL NOT NULL,
                amount TEXT NOT NULL, traits TEXT NOT NULL, unit_verified INTEGER NOT NULL,
                PRIMARY KEY(market,event_id));
            CREATE TABLE IF NOT EXISTS sales_frozen_receipts(
                market TEXT NOT NULL, event_id TEXT NOT NULL, identity_quality TEXT NOT NULL,
                collection TEXT NOT NULL, currency TEXT NOT NULL, gift TEXT NOT NULL,
                source_at REAL NOT NULL, received_at REAL NOT NULL,
                amount TEXT NOT NULL, traits TEXT NOT NULL, gift_number INTEGER,
                first_verification INTEGER NOT NULL,
                PRIMARY KEY(market,event_id)
            );
            CREATE INDEX IF NOT EXISTS frozen_receipts_collection
                ON sales_frozen_receipts(collection,received_at);
            CREATE INDEX IF NOT EXISTS completed_sales_window
                ON completed_sales(market,collection,currency,source_at);
            CREATE TABLE IF NOT EXISTS sales_checkpoints(
                market TEXT NOT NULL, scope TEXT NOT NULL, cursor TEXT,
                PRIMARY KEY(market,scope));
            CREATE TABLE IF NOT EXISTS sales_access_gate(
                market TEXT PRIMARY KEY, reason TEXT NOT NULL, retry_at REAL);
            CREATE TABLE IF NOT EXISTS sales_replay_generation(
                market TEXT NOT NULL, scope TEXT NOT NULL, oldest REAL NOT NULL,
                PRIMARY KEY(market,scope));
            CREATE TABLE IF NOT EXISTS sales_portals_chain(
                collection TEXT PRIMARY KEY, checkpoint TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sales_backfill_attempt(
                collection TEXT PRIMARY KEY, last_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sales_history_yield(
                collection TEXT PRIMARY KEY, pages INTEGER NOT NULL,
                independent_new INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sales_head_refresh_attempt(
                collection TEXT PRIMARY KEY, last_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sales_scan_phase(
                market TEXT NOT NULL, scope TEXT NOT NULL, head_at REAL NOT NULL,
                last_was_head INTEGER NOT NULL, PRIMARY KEY(market,scope));
            CREATE TABLE IF NOT EXISTS sales_coverage(
                market TEXT NOT NULL, scope TEXT NOT NULL, oldest REAL NOT NULL,
                newest REAL NOT NULL, PRIMARY KEY(market,scope));
            CREATE TABLE IF NOT EXISTS sales_focused_reads(
                scope TEXT PRIMARY KEY, at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sales_focused_progress(
                scope TEXT PRIMARY KEY, offset INTEGER NOT NULL, tail TEXT NOT NULL,
                requests INTEGER NOT NULL, independent_new INTEGER NOT NULL,
                status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS market_decisions(
                market TEXT NOT NULL, listing TEXT NOT NULL, category TEXT NOT NULL,
                observed REAL NOT NULL, basis TEXT NOT NULL,
                PRIMARY KEY(market,listing,category,observed)
            );
            CREATE TABLE IF NOT EXISTS watchlist_reviews(
                listing TEXT PRIMARY KEY, collection TEXT NOT NULL,
                model TEXT NOT NULL, reviewed_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sales_verified_coverage(
                market TEXT NOT NULL, scope TEXT NOT NULL, oldest REAL NOT NULL,
                newest REAL NOT NULL, PRIMARY KEY(market,scope));
        """)
        if "gift_number" not in {
            col[1] for col in self.db.execute("PRAGMA table_info(completed_sales)")
        }:
            with self.db:
                self.db.execute("ALTER TABLE completed_sales ADD COLUMN gift_number INTEGER")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def access_gate(self, market, now):
        row = self.db.execute(
            "SELECT reason,retry_at FROM sales_access_gate WHERE market=?", (market,)
        ).fetchone()
        return row[0] if row and (row[1] is None or row[1] > now) else ""

    def block_access(self, market, reason, retry_at=None):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO sales_access_gate VALUES(?,?,?)",
                (market, reason, retry_at),
            )

    def cursor(self, market, scope):
        row = self.db.execute(
            "SELECT cursor FROM sales_checkpoints WHERE market=? AND scope=?", (market, scope)
        ).fetchone()
        return row[0] if row else None

    def portals_chain(self, collection):
        row = self.db.execute(
            "SELECT checkpoint FROM sales_portals_chain WHERE collection=?", (collection,)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def pending_portals_chains(self):
        return self.db.execute(
            """SELECT p.collection FROM sales_portals_chain p
               JOIN sales_checkpoints s ON p.collection=s.scope AND s.market='portals'
               LEFT JOIN sales_backfill_attempt b ON p.collection=b.collection
               LEFT JOIN sales_history_yield y ON p.collection=y.collection
               WHERE p.checkpoint!='{}'
               ORDER BY CAST(b.last_at/900 AS INTEGER) NULLS FIRST,
                        1.0*y.independent_new/y.pages DESC NULLS LAST,b.last_at,p.collection"""
        ).fetchall()

    def record_history_yield(self, collection, independent_new):
        with self.db:
            self.db.execute(
                """INSERT INTO sales_history_yield VALUES(?,1,?) ON CONFLICT(collection)
                   DO UPDATE SET pages=pages+1,
                       independent_new=independent_new+excluded.independent_new""",
                (collection, independent_new),
            )

    def history_yields(self):
        return {
            collection: {
                "pages": pages,
                "new_independent": added,
                "per_page": round(added / pages, 2),
            }
            for collection, pages, added in self.db.execute(
                "SELECT collection,pages,independent_new FROM sales_history_yield "
                "ORDER BY collection"
            )
        }

    def due_coverage_refresh(self, now, *, has_backfill):
        if has_backfill:
            refresh_at = self.db.execute(
                "SELECT coalesce(max(last_at),0) FROM sales_head_refresh_attempt"
            ).fetchone()[0]
            backfill_at = self.db.execute(
                "SELECT coalesce(max(last_at),0) FROM sales_backfill_attempt"
            ).fetchone()[0]
            if refresh_at > backfill_at:
                return ()
        return self.db.execute(
            """SELECT c.scope FROM sales_verified_coverage c
               JOIN sales_portals_chain p ON p.collection=c.scope AND p.checkpoint!='{}'
               LEFT JOIN sales_head_refresh_attempt a ON a.collection=c.scope
               WHERE c.market='portals' AND c.oldest<=? AND c.newest BETWEEN ? AND ?
                 AND (a.last_at IS NULL OR a.last_at<=?)
               ORDER BY a.last_at NULLS FIRST,c.newest,c.scope""",
            (now - 7 * DAY, now - 2 * DAY, now - 180, now - 180),
        ).fetchall()

    def record_head_refresh_attempt(self, collection, now):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO sales_head_refresh_attempt VALUES(?,?)", (collection, now)
            )

    @staticmethod
    def _focused_scope(collection, traits):
        return json.dumps((collection, traits), sort_keys=True)

    def focused_progress(self, collection, traits):
        row = self.db.execute(
            "SELECT offset,tail,requests,independent_new,status "
            "FROM sales_focused_progress WHERE scope=?",
            (self._focused_scope(collection, traits),),
        ).fetchone()
        if row is None:
            return 0, (), 1.0, "new"
        offset, tail, requests, independent, status = row
        return offset, tuple(json.loads(tail)), independent / requests, status

    def pending_focused_reads(self, now):
        rows = self.db.execute(
            """SELECT p.scope,p.offset,p.tail,p.requests,p.independent_new,p.status
               FROM sales_focused_progress p JOIN sales_focused_reads r ON r.scope=p.scope
               WHERE p.offset>0 AND r.at>? AND r.at<=?
               ORDER BY CAST(r.at/900 AS INTEGER),
                        1.0*p.independent_new/p.requests DESC,r.at LIMIT 12""",
            (now - DAY, now - 1800),
        )
        return [
            (*json.loads(scope), (offset, tuple(json.loads(tail)), added / requests, status))
            for scope, offset, tail, requests, added, status in rows
        ]

    def record_focused_progress(self, collection, traits, *, offset, tail, added, status):
        with self.db:
            self.db.execute(
                """INSERT INTO sales_focused_progress VALUES(?,?,?,1,?,?)
                   ON CONFLICT(scope) DO UPDATE SET offset=excluded.offset,tail=excluded.tail,
                     status=excluded.status, requests=requests+1,
                     independent_new=independent_new+excluded.independent_new""",
                (self._focused_scope(collection, traits), offset, json.dumps(tail), added, status),
            )

    def independent_new_gifts(self, collection, quotes, now):
        known = {
            row[0]
            for row in self.db.execute(
                """SELECT DISTINCT gift FROM completed_sales
                   WHERE market='portals' AND collection=? AND currency='GRAM'
                   AND unit_verified=1 AND source_at BETWEEN ? AND ?""",
                (collection, now - 30 * DAY, now),
            )
        }
        return len({quote.native_id for quote in quotes} - known)

    def reserve_focused_read(self, collection, traits, now):
        scope = self._focused_scope(collection, traits)
        with self.db:
            self.db.execute("DELETE FROM sales_focused_reads WHERE at<=?", (now - DAY,))
            recent = self.db.execute("SELECT max(at) FROM sales_focused_reads").fetchone()[0]
            if recent is not None and recent > now - 180:
                return None
            prior = self.db.execute(
                "SELECT 1 FROM sales_focused_reads WHERE scope=? AND at>?",
                (scope, now - 1800),
            ).fetchone()
            if prior:
                return False
            self.db.execute("INSERT OR REPLACE INTO sales_focused_reads VALUES(?,?)", (scope, now))
        return True

    def record_backfill_attempt(self, collection, now):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO sales_backfill_attempt VALUES(?,?)", (collection, now)
            )

    def scan_phase(self, market, scope):
        row = self.db.execute(
            "SELECT head_at,last_was_head FROM sales_scan_phase WHERE market=? AND scope=?",
            (market, scope),
        ).fetchone()
        return row if row else (0, False)

    def replay_oldest(self, market, scope):
        row = self.db.execute(
            "SELECT oldest FROM sales_replay_generation WHERE market=? AND scope=?",
            (market, scope),
        ).fetchone()
        return row[0] if row else None

    def record(
        self,
        market,
        scope,
        quotes,
        *,
        cursor,
        oldest=None,
        reset_cursor=False,
        phase=None,
        chain=None,
        focused=False,
    ):
        rows = [_encode_sale(quote) for quote in quotes]
        if any(row[0] != market or (scope != "*" and row[3] != scope) for row in rows):
            raise ValueError("Page scope mismatch")
        with self.db:
            if focused and self._contradicts_coverage(market, scope, rows):
                self.db.execute(
                    "DELETE FROM sales_verified_coverage WHERE market=? AND scope=?",
                    (market, scope),
                )
                reset_cursor, phase, chain = True, (0, False), {}
            if market == "portals":
                verified = [row for row in rows if row[10]]
                received = time()
                self.db.executemany(
                    """INSERT OR IGNORE INTO sales_frozen_receipts
                       SELECT ?,?,?,?,?,?,?,?,?,?,?, NOT EXISTS (
                           SELECT 1 FROM completed_sales
                           WHERE market=? AND event_id=? AND unit_verified=1
                       )""",
                    (
                        row[:7] + (received,) + row[8:10] + row[11:] + row[:2]
                        for row in verified
                        if row[6] <= received
                    ),
                )
            before = self.db.total_changes
            self.db.executemany(
                "INSERT INTO completed_sales VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(market,event_id) DO NOTHING",
                rows,
            )
            added = self.db.total_changes - before
            if market == "portals":
                self.db.executemany(
                    "UPDATE completed_sales SET unit_verified=1, traits=?, "
                    "gift_number=coalesce(?,gift_number) "
                    "WHERE market=? AND event_id=? AND (unit_verified=0 OR gift_number IS NULL)",
                    [(row[9], row[11], row[0], row[1]) for row in verified],
                )
            if oldest is not None:
                self.db.execute(
                    "INSERT INTO sales_replay_generation VALUES(?,?,?) "
                    "ON CONFLICT(market,scope) DO UPDATE SET oldest=min(oldest,excluded.oldest)",
                    (market, scope, oldest),
                )
            if reset_cursor:
                self.db.execute(
                    "DELETE FROM sales_checkpoints WHERE market=? AND scope=?", (market, scope)
                )
            if chain is not None:
                self.db.execute(
                    "INSERT OR REPLACE INTO sales_portals_chain VALUES(?,?)",
                    (scope, json.dumps(chain)),
                )
            if phase is not None:
                self.db.execute(
                    "INSERT OR REPLACE INTO sales_scan_phase VALUES(?,?,?,?)",
                    (market, scope, *phase),
                )
            if cursor:
                self.db.execute(
                    "INSERT INTO sales_checkpoints VALUES(?,?,?) "
                    "ON CONFLICT(market,scope) DO UPDATE SET cursor=excluded.cursor",
                    (market, scope, cursor),
                )
        return added

    def _contradicts_coverage(self, market, scope, rows):
        proof = self.coverage(market, scope, verified=True)
        if proof is None:
            return False
        oldest, newest = proof
        for row in rows:
            if not row[10] or not oldest <= row[6] <= newest:
                continue
            prior = self.db.execute(
                "SELECT 1 FROM completed_sales WHERE market=? AND event_id=? AND unit_verified=1",
                (market, row[1]),
            ).fetchone()
            if prior is None:
                return True
        return False

    def cover(self, market, scope, oldest, newest):
        if not (math.isfinite(oldest) and math.isfinite(newest) and oldest <= newest):
            raise ValueError("Invalid coverage interval")
        with self.db:
            self.db.execute(
                """
                INSERT INTO sales_coverage VALUES(?,?,?,?)
                ON CONFLICT(market,scope) DO UPDATE SET
                  oldest=CASE WHEN excluded.oldest <= newest AND excluded.newest >= oldest
                    THEN min(oldest,excluded.oldest) ELSE excluded.oldest END,
                  newest=max(newest,excluded.newest)
                WHERE excluded.newest >= oldest
                """,
                (market, scope, oldest, newest),
            )

    def cover_history_chain(self, market, scope, oldest, newest):
        if not (math.isfinite(oldest) and math.isfinite(newest) and oldest <= newest):
            raise ValueError("Invalid coverage interval")
        with self.db:
            self.db.execute(
                """INSERT INTO sales_verified_coverage VALUES(?,?,?,?)
                   ON CONFLICT(market,scope) DO UPDATE SET oldest=excluded.oldest,
                       newest=excluded.newest WHERE excluded.newest>=newest""",
                (market, scope, oldest, newest),
            )

    def gap(self, market, scope):
        with self.db:
            self.db.execute(
                "DELETE FROM sales_coverage WHERE market=? AND scope=?", (market, scope)
            )
            self.db.execute(
                "DELETE FROM sales_checkpoints WHERE market=? AND scope=?", (market, scope)
            )
            self.db.execute(
                "DELETE FROM sales_replay_generation WHERE market=? AND scope=?", (market, scope)
            )

    def retain_watch_review(self, quote, now, *, watching):
        model = dict(quote.attributes).get("model")
        with self.db:
            if watching and model:
                self.db.execute(
                    "INSERT OR REPLACE INTO watchlist_reviews VALUES(?,?,?,?)",
                    (quote.native_id, quote.collection_id, model, now),
                )
            else:
                self.db.execute("DELETE FROM watchlist_reviews WHERE listing=?", (quote.native_id,))

    def due_watch_reviews(self, now):
        with self.db:
            self.db.execute("DELETE FROM watchlist_reviews WHERE reviewed_at<=?", (now - 3600,))
        return self.db.execute(
            """SELECT w.listing,w.collection,w.reviewed_at FROM watchlist_reviews w
                WHERE w.reviewed_at<=? AND EXISTS (
                    SELECT 1 FROM sales_frozen_receipts s WHERE s.market='portals'
                    AND s.collection=w.collection AND s.currency='GRAM' AND s.first_verification=1
                    AND s.gift!=w.listing AND s.source_at BETWEEN ? AND ?
                    AND s.received_at>w.reviewed_at AND s.received_at<=?
                    AND json_extract(s.traits,'$.model')=w.model
                ) ORDER BY w.reviewed_at,w.listing LIMIT 8""",
            (now, now - 30 * DAY, now, now),
        ).fetchall()

    def mark_watch_queued(self, listing, reviewed_at, now):
        with self.db:
            self.db.execute(
                "UPDATE watchlist_reviews SET reviewed_at=? WHERE listing=? AND reviewed_at=?",
                (now, listing, reviewed_at),
            )

    def record_market_decisions(self, rows):
        if rows:
            with self.db:
                self.db.executemany(
                    "INSERT OR IGNORE INTO market_decisions VALUES(?,?,?,?,?)", rows
                )

    def verified_sample(self, market, *, now):
        starts = {days: now - days * DAY for days in (7, 14, 30)}
        counts = dict.fromkeys(starts, 0)
        gifts = {days: set() for days in starts}
        collections = {days: set() for days in starts}
        totals = dict.fromkeys(DISPLAY_SALE_DAYS, Decimal(0))
        currencies = {days: set() for days in DISPLAY_SALE_DAYS}
        rows = self.db.execute(
            "SELECT source_at,gift,collection,currency,amount FROM completed_sales "
            "WHERE market=? AND unit_verified=1 AND source_at BETWEEN ? AND ?",
            (market, now - 30 * DAY, now),
        )
        for stamp, gift, collection, currency, amount in rows:
            price = Decimal(amount)
            for days, start in starts.items():
                if stamp < start:
                    continue
                counts[days] += 1
                gifts[days].add(gift)
                collections[days].add(collection)
                if days in totals:
                    totals[days] += price
                    currencies[days].add(currency)
        observed = {
            str(days): {
                "sales": counts[days],
                "gifts": len(gifts[days]),
                "collections": len(collections[days]),
            }
            for days in starts
        }
        for days in DISPLAY_SALE_DAYS:
            units = currencies[days]
            currency = next(iter(units)) if len(units) == 1 else None
            observed[str(days)].update(
                currency=currency,
                average_price=str(totals[days] / counts[days]) if currency else None,
            )
        windows = {
            str(days): self.db.execute(
                "SELECT count(*) FROM sales_verified_coverage WHERE market=? "
                "AND oldest<=? AND newest BETWEEN ? AND ?",
                (market, start, now - 300, now),
            ).fetchone()[0]
            for days, start in starts.items()
        }
        return {
            "verified_sales_30d": counts[30],
            "distinct_gifts_sold_30d": len(gifts[30]),
            "collections_with_sales": len(collections[30]),
            "covered_collections": windows,
            "observed_windows": observed,
        }

    def coverage(self, market, scope, *, verified=False):
        query = (
            "SELECT oldest,newest FROM sales_verified_coverage WHERE market=? AND scope=?"
            if verified
            else "SELECT oldest,newest FROM sales_coverage WHERE market=? AND scope=?"
        )
        return self.db.execute(query, (market, scope)).fetchone()

    def windows(
        self,
        quote: Quote,
        *,
        now: float,
        max_lag=300,
        sampled=False,
        history=None,
        listings=None,
    ):
        if history is None:
            history = self.comparables(quote, now=now)
        return self._windows(quote, now, max_lag, sampled, history, listings or {})

    def comparables(self, quote, *, now):
        return tuple(
            (stamp, Decimal(amount), json.loads(traits), quality, number, gift)
            for stamp, amount, traits, quality, number, gift in self.db.execute(
                "SELECT source_at,amount,traits,identity_quality,gift_number,gift "
                "FROM completed_sales "
                "WHERE market=? AND collection=? AND currency=? AND source_at BETWEEN ? AND ? "
                "AND unit_verified=1",
                (quote.market, quote.collection_id, quote.currency, now - 30 * DAY, now),
            )
        )

    def _windows(self, quote, now, max_lag, sampled, history, listings):
        anchored = sampled and quote.market == "portals"
        coverage = self.coverage(quote.market, quote.collection_id, verified=anchored)
        if coverage is None and not anchored:
            coverage = self.coverage(quote.market, "*")
        wanted = dict(quote.attributes)
        comparisons = []
        number = classify_number(quote.gift_number, now=now).pattern_class
        for source_at, amount, other, quality, other_number, gift in history:
            if not all(wanted.get(k) and wanted[k] == other.get(k) for k in TRAITS[:2]):
                continue
            if sampled and classify_number(other_number, now=now).pattern_class != number:
                continue
            exact = bool(wanted.get("symbol") and wanted["symbol"] == other.get("symbol"))
            lag = _listing_duration(listings.get(gift), amount, source_at) if exact else None
            same_number = (
                exact and quote.gift_number is not None and quote.gift_number == other_number
            )
            comparisons.append((source_at, amount, exact, quality, gift, lag, same_number))
        return tuple(
            _window(days, now, max_lag, coverage, comparisons, sampled=sampled)
            for days in (7, 14, 30)
        )


def _listing_duration(observations, amount, sold_at):
    if not observations:
        return None
    if isinstance(observations[0], Decimal):
        observations = (observations,)
    preceding = [
        (price, listed, seen)
        for price, listed, seen in observations
        if 0 < listed <= seen <= sold_at and sold_at - seen <= 7 * DAY
    ]
    if not preceding:
        return None
    price, listed, _ = max(preceding, key=lambda row: (row[1], row[2]))
    return sold_at - listed if price == amount else None


def _window(days, now, max_lag, evidence, comparisons, *, sampled=False):
    start = now - days * DAY
    rows = [row for row in comparisons if row[0] >= start]
    exact = [row for row in rows if row[2]]
    sample = exact if len(exact) >= 3 else rows
    observed = len(sample)
    coverage = evidence and evidence[0] <= start and 0 <= now - evidence[1] <= max_lag
    if not coverage and (not sampled or not rows):
        return SaleWindow(days, "PARTIAL" if rows or evidence else "NO_DATA", observed)
    prices = sorted(row[1] for row in sample)
    middle = median(prices) if prices else None
    by_gift = {}
    for row in exact:
        gift = row[4]
        price_and_time = (row[1], -row[0])
        prior = by_gift.get(gift)
        if prior is None or price_and_time < (prior[1], -prior[0]):
            by_gift[gift] = row
    independent_rows = tuple(by_gift.values())
    exit_prices = sorted(row[1] for row in independent_rows) if sampled else prices
    flags = []
    if any(row[3] == "COMPOSITE" for row in sample):
        flags.append("COMPOSITE_DEDUP")
    if middle is not None and any(p > middle * 3 or p * 3 < middle for p in prices):
        flags.append("PRICE_OUTLIER")
    linked = {}
    for row in exact:
        if row[5] is not None:
            linked[row[4]] = max(row[5], linked.get(row[4], row[5]))
    durations = sorted(linked.values())
    same_number = [row[1] for row in sample if row[6]]
    return SaleWindow(
        days,
        "COVERED_REPLAY" if coverage else "PARTIAL",
        observed,
        observed,
        sum(prices) / observed if prices else None,
        middle,
        exit_prices[(len(exit_prices) - 1) // 4] if len(exit_prices) >= 3 else None,
        len(exact),
        len(rows) - len(exact),
        "MATCHED_TRAITS" if len(exact) >= 3 and not flags else "LIMITED",
        tuple(flags),
        len(linked),
        median(linked.values()) if linked else None,
        len({row[4] for row in exact}),
        len(same_number),
        median(same_number) if same_number else None,
        median(exit_prices) if exit_prices else None,
        len({int(row[0] // DAY) for row in independent_rows}),
        max((row[0] for row in independent_rows), default=None),
        durations[(len(durations) - 1) // 4] if len(durations) >= 3 else None,
        durations[3 * (len(durations) - 1) // 4] if len(durations) >= 3 else None,
        tuple((row[1], row[5]) for row in independent_rows if row[5] is not None),
    )
