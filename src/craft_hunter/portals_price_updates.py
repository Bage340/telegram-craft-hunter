"""Read-only Portals price changes and recoverable hints for exact listing checks."""

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from decimal import Decimal, InvalidOperation
from math import isfinite
from typing import NamedTuple
from uuid import UUID

from .markets import _money, _timestamp
from .portals_priority import PRIORITY_TTL

PRICE_UPDATE_INTERVAL = 60
PAGE_SIZE = 20
OVERLAP = 4
PAGE_STEP = PAGE_SIZE - OVERLAP
MAX_OFFSET = PAGE_STEP * 4
SEEN_TTL = 86400
MAX_FUTURE_HINT_SECONDS = 60


@dataclass(frozen=True)
class PriceUpdate:
    key: str
    listing: str
    collection: str
    source_at: float
    old_price: Decimal
    price: Decimal

    @property
    def drop(self):
        return self.old_price > self.price

    @property
    def rank(self):
        return 20 + int(min(20, (self.old_price - self.price) * 40 / self.old_price))


@dataclass(frozen=True)
class PriceUpdatePage:
    status: str
    events: tuple[PriceUpdate, ...] = ()
    reason: str = ""
    rows: int = 0
    rejected: int = 0
    contiguous: bool = False
    retry_at: float = 0
    unexpected_actions: int = 0
    deferred_clock: int = 0


class PriorityClaim(NamedTuple):
    listing: str
    collection: str
    observed: float
    event_at: float | None = None
    event_only: bool = False
    event_price: Decimal | None = None


def _identity(value):
    if not isinstance(value, str) or len(value) != 36 or str(UUID(value)) != value.lower():
        raise ValueError("Invalid Portals UUID")
    return value.lower()


def _bounded_price(value):
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("Invalid Portals price precision")
    price = _money(value)
    if not -18 <= price.adjusted() <= 20:
        raise ValueError("Portals price outside permitted bounds")
    return price


def _price_key(value):
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _event(row, now):
    if not isinstance(row, dict) or row.get("type") != "price_update":
        raise ValueError("Invalid Portals price action")
    nft = row.get("nft")
    if not isinstance(nft, dict):
        raise ValueError("Missing Portals NFT identity")
    listing, collection = _identity(nft.get("id")), _identity(nft.get("collection_id"))
    if row.get("currency", "GRAM") != "GRAM" or nft.get("currency", "GRAM") != "GRAM":
        raise ValueError("Unverified Portals currency")
    stamp = _timestamp(row.get("created_at"))
    if stamp is None or not isfinite(stamp) or not 0 < stamp <= now + MAX_FUTURE_HINT_SECONDS:
        raise ValueError("Invalid Portals price action timestamp")
    old, price = _bounded_price(row.get("old_price")), _bounded_price(row.get("amount"))
    identity = f"{listing}:{collection}:{stamp:.6f}:{_price_key(old)}:{_price_key(price)}"
    key = hashlib.sha256(identity.encode("ascii")).hexdigest()
    return PriceUpdate(key, listing, collection, stamp, old, price)


def decode_price_updates(payload, *, now):
    rows = payload.get("actions") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or len(rows) > PAGE_SIZE:
        return PriceUpdatePage("unavailable", reason="price_update_schema_error")
    events, rejected, unexpected_actions = [], 0, 0
    for row in rows:
        try:
            events.append(_event(row, now))
        except (ValueError, TypeError, InvalidOperation, OverflowError, OSError):
            rejected += 1
            unexpected_actions += not isinstance(row, dict) or row.get("type") != "price_update"
    keys = {event.key for event in events}
    ordered = all(a.source_at >= b.source_at for a, b in zip(events, events[1:], strict=False))
    deferred = sum(event.source_at > now for event in events)
    contiguous = not (rejected or deferred) and len(keys) == len(events) and ordered
    return PriceUpdatePage(
        "ok" if rows else "empty",
        tuple(events),
        "" if contiguous else "price_update_unverified_page",
        len(rows),
        rejected,
        contiguous,
        unexpected_actions=unexpected_actions,
        deferred_clock=deferred,
    )


@dataclass(frozen=True)
class FeedPosition:
    anchor: tuple[str, ...] = ()
    head: tuple[str, ...] = ()
    tail: tuple[str, ...] = ()
    next_offset: int = 0
    coverage: str = "uninitialized"
    gaps: int = 0

    def _reset(self, anchor, coverage, *, gap=False):
        return FeedPosition(anchor=anchor, coverage=coverage, gaps=self.gaps + gap)

    def advance(self, page, offset):
        if not page.contiguous:
            if offset:
                return self._reset(self.head, "gap_unverified_page", gap=True)
            return replace(self, coverage="unverified_page")
        keys = tuple(event.key for event in page.events)
        head = keys[:OVERLAP] if offset == 0 else self.head
        if not self.anchor:
            return self._reset(head, "bootstrap")
        if offset and (not self.tail or not _contains(keys, self.tail)):
            return self._reset(head, "gap_offset_drift", gap=True)
        if _contains(keys, self.anchor):
            return self._reset(head, "anchored")
        if len(keys) < PAGE_SIZE:
            return self._reset(head, "gap_terminal", gap=True)
        if offset >= MAX_OFFSET:
            return self._reset(head, "gap_budget", gap=True)
        return replace(
            self,
            head=head,
            tail=keys[-OVERLAP:],
            next_offset=offset + PAGE_STEP,
            coverage="backfill",
        )


def _contains(keys, anchor):
    size = len(anchor)
    return any(keys[i : i + size] == anchor for i in range(len(keys) - size + 1))


class PriceUpdateFeed:
    def __init__(self, db):
        self.db = db
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS portals_price_position(
                id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS portals_price_seen(
                key TEXT PRIMARY KEY, observed REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS portals_price_seen_at ON portals_price_seen(observed);
            CREATE TABLE IF NOT EXISTS portals_price_hints(
                listing TEXT PRIMARY KEY, collection TEXT NOT NULL, source_at REAL NOT NULL,
                observed REAL NOT NULL, expires REAL NOT NULL, priority INTEGER NOT NULL,
                price TEXT NOT NULL, retry REAL NOT NULL DEFAULT 0
            );
        """)

    def _position(self):
        row = self.db.execute("SELECT payload FROM portals_price_position WHERE id=1").fetchone()
        if row is None:
            return FeedPosition()
        data = json.loads(row[0])
        for key in ("anchor", "head", "tail"):
            data[key] = tuple(data[key])
        return FeedPosition(**data)

    def offset(self):
        return self._position().next_offset

    def stats(self):
        position = self._position()
        return {
            "coverage": position.coverage,
            "next_offset": position.next_offset,
            "gaps": position.gaps,
        }

    def ingest(self, page, offset, now):
        current = self._position()
        if page.status not in {"ok", "empty"} or offset != current.next_offset:
            return self.stats()
        counts = {
            "rows": page.rows,
            "rejected": page.rejected,
            "unexpected_actions": page.unexpected_actions,
            "deferred_clock": page.deferred_clock,
            "drops": sum(event.drop for event in page.events),
            "unique_events": 0,
            "duplicate_events": 0,
            "queued": 0,
            "covered_by_snapshot": 0,
        }
        position = current.advance(page, offset)
        with self.db:
            self.db.execute("DELETE FROM portals_price_seen WHERE observed<=?", (now - SEEN_TTL,))
            self.db.execute("DELETE FROM portals_price_hints WHERE expires<=?", (now,))
            for event in sorted(page.events, key=lambda row: row.source_at):
                recorded = self.db.execute(
                    "INSERT OR IGNORE INTO portals_price_seen VALUES(?,?)", (event.key, now)
                )
                if not recorded.rowcount:
                    counts["duplicate_events"] += 1
                    continue
                counts["unique_events"] += 1
                outcome = self._record_hint(event, now)
                if outcome:
                    counts[outcome] += 1
            self.db.execute(
                "INSERT OR REPLACE INTO portals_price_position VALUES(1,?)",
                (json.dumps(asdict(position)),),
            )
        return {**counts, **self.stats()}

    def _record_hint(self, event, now):
        if event.source_at <= now - PRIORITY_TTL:
            return ""
        active = self.db.execute(
            "SELECT 1 FROM market_collections WHERE id=? AND active=1", (event.collection,)
        ).fetchone()
        if not active:
            return ""
        listing = self.db.execute(
            "SELECT collection,last_seen FROM market_listings WHERE id=?", (event.listing,)
        ).fetchone()
        if listing and listing[0] != event.collection:
            return ""
        covered = listing is not None and listing[1] >= event.source_at
        rank = event.rank if event.drop and not covered else 0
        updated = self.db.execute(
            """INSERT INTO portals_price_hints
                (listing,collection,source_at,observed,expires,priority,price) VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(listing) DO UPDATE SET source_at=excluded.source_at,
                    observed=excluded.observed,expires=excluded.expires,priority=excluded.priority,
                    price=excluded.price
                WHERE excluded.collection=collection AND excluded.source_at>source_at""",
            (
                event.listing,
                event.collection,
                event.source_at,
                now,
                event.source_at + PRIORITY_TTL,
                rank,
                str(event.price),
            ),
        )
        if not updated.rowcount:
            return ""
        if rank:
            return "queued"
        return "covered_by_snapshot" if event.drop and covered else ""

    def finish(self, listing, observed, checked_at):
        self.db.execute(
            "UPDATE portals_price_hints SET priority=0 "
            "WHERE listing=? AND observed<=? AND source_at<=?",
            (listing, observed, checked_at),
        )
