"""Separate durable budget and observations for Swift read-only acceptance."""

import json
import math
import sqlite3
from dataclasses import asdict
from decimal import Decimal

from .markets import HttpResponse, retry_time
from .swift_market import SOURCE

ARCHIVE = "swift-partner-evidence.sqlite3"


class SwiftArchive:
    """Claims and evidence live separately from the trade and Portals databases."""

    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS partner_gate(
            id INTEGER PRIMARY KEY CHECK(id=1), used INTEGER, until REAL, status INTEGER);
          CREATE TABLE IF NOT EXISTS partner_trial(
            id INTEGER PRIMARY KEY CHECK(id=1), binding TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS partner_cursor(
            market TEXT, collection TEXT, side TEXT, gift TEXT, cursor TEXT,
            PRIMARY KEY(market,collection,side,gift));
          CREATE TABLE IF NOT EXISTS partner_quotes(
            market TEXT, side TEXT, identity TEXT, observed REAL, payload TEXT,
            PRIMARY KEY(market,side,identity));
          CREATE TABLE IF NOT EXISTS partner_detail(
            market TEXT, identity TEXT, collection TEXT, observed REAL, status TEXT, payload TEXT,
            PRIMARY KEY(market,identity,collection));
        """)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def bind(self, trial):
        with self.db:
            self.db.execute("INSERT INTO partner_trial VALUES(1,?)", (trial.trial_id,))
            self.db.execute("INSERT INTO partner_gate VALUES(1,0,0,0)")

    def verify_trial(self, trial):
        found = self.db.execute("SELECT binding FROM partner_trial WHERE id=1").fetchone()
        if found != (trial.trial_id,):
            raise ValueError("trial_ledger_unverified")
        self._gate()

    def _gate(self):
        row = self.db.execute("SELECT used,until,status FROM partner_gate WHERE id=1").fetchone()
        if (
            row is None
            or type(row[0]) is not int
            or not 0 <= row[0] <= 100
            or type(row[1]) not in (int, float)
            or not math.isfinite(row[1])
            or row[1] < 0
            or type(row[2]) is not int
            or not 0 <= row[2] <= 599
        ):
            raise ValueError("trial_quota_ledger_unverified")
        return row

    def used(self):
        return self._gate()[0]

    def reserve(self, trial, now):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            used, until, status = self._gate()
            if used >= trial.maximum_requests or now >= trial.expires_at:
                return HttpResponse(402, None)
            if status in {401, 402, 403}:
                return HttpResponse(status, None)
            if now < until:
                return HttpResponse(status or 429, None, {"Retry-After": str(until - now)})
            self.db.execute(
                "UPDATE partner_gate SET used=used+1,until=?,status=429",
                (now + max(60, trial.minimum_interval),),
            )
        return None

    def cooldown(self, response, now, minimum_interval):
        status = response.status
        delay = minimum_interval
        if status == 429 or (
            status == 503 and any(key.lower() == "retry-after" for key in response.headers)
        ):
            delay = max(delay, retry_time(response.headers, now) - now)
        elif status >= 500:
            delay = max(delay, 30)
        with self.db:
            self.db.execute(
                "UPDATE partner_gate SET until=?,status=?",
                (now + delay, status if status >= 400 else 0),
            )

    def cursor(self, scope):
        row = self.db.execute(
            "SELECT cursor FROM partner_cursor "
            "WHERE market=? AND collection=? AND side=? AND gift=?",
            (scope[0], scope[1].casefold(), *scope[2:]),
        ).fetchone()
        return row[0] if row else None

    def record(self, scope, page):
        stats = {"new": 0, "repriced": 0}
        snapshot = page.snapshot
        if snapshot.status not in {"ok", "empty", "partial"}:
            return stats
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            for quote in snapshot.quotes:
                if (quote.market, quote.collection_id, quote.side) != scope[:3] or (
                    quote.source != SOURCE or quote.currency != "TON"
                ):
                    raise ValueError("archive_scope_mismatch")
                identity = quote.event_id if quote.side in {"trade", "event"} else quote.native_id
                if not identity:
                    raise ValueError("archive_identity_missing")
                stats["new"], stats["repriced"] = self._update_quote(quote, identity, stats)
            if snapshot.status != "partial" and (page.next_cursor is not None or page.terminal):
                self.db.execute(
                    "INSERT OR REPLACE INTO partner_cursor VALUES(?,?,?,?,?)",
                    (scope[0], scope[1].casefold(), *scope[2:], page.next_cursor),
                )
        return stats

    def record_detail(self, market, collection, identity, snapshot, *, observed):
        if snapshot.market != market or not math.isfinite(observed) or observed <= 0:
            raise ValueError("detail_scope_mismatch")
        payload = None
        if snapshot.status == "ok":
            (quote,) = snapshot.quotes
            if (
                (quote.market, quote.collection_id, quote.side, quote.native_id)
                != (market, collection, "ask", identity)
                or quote.source != SOURCE
                or quote.currency != "TON"
                or not 0 < quote.observed_at <= observed
            ):
                raise ValueError("detail_scope_mismatch")
            payload = json.dumps(asdict(quote), default=str)
        elif snapshot.status == "empty" and snapshot.quotes:
            raise ValueError("detail_empty_with_rows")
        with self.db:
            self.db.execute(
                """INSERT INTO partner_detail VALUES(?,?,?,?,?,?)
                   ON CONFLICT(market,identity,collection) DO UPDATE SET
                   observed=excluded.observed,status=excluded.status,payload=excluded.payload
                   WHERE excluded.observed > partner_detail.observed""",
                (market, identity, collection.casefold(), observed, snapshot.status, payload),
            )

    def _update_quote(self, quote, identity, stats):
        key = quote.market, quote.side, identity
        prior = self.db.execute(
            "SELECT observed,payload FROM partner_quotes WHERE market=? AND side=? AND identity=?",
            key,
        ).fetchone()
        payload = json.dumps(asdict(quote), default=str)
        if prior:
            previous = json.loads(prior[1])
            if previous["collection_id"].casefold() != quote.collection_id.casefold():
                raise ValueError("archive_identity_scope_changed")
            if quote.side in {"trade", "event"}:
                current = json.loads(payload)
                fields = ("currency", "source_at", "item_id", "gift_number", "price_basis")
                if Decimal(previous["price"]) != quote.price or any(
                    current[field] != previous[field] for field in fields
                ):
                    raise ValueError("archive_event_conflict")
                return stats["new"], stats["repriced"]
            if prior[0] >= quote.observed_at:
                return stats["new"], stats["repriced"]
        self.db.execute(
            "INSERT OR REPLACE INTO partner_quotes VALUES(?,?,?,?,?)",
            (*key, quote.observed_at, payload),
        )
        return stats["new"] + (prior is None), stats["repriced"] + (
            prior is not None and Decimal(previous["price"]) != quote.price
        )
