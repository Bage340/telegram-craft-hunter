"""Explicit, bounded acceptance of a provider-confirmed no-charge Swift Gifts trial."""

import argparse
import json
import math
import re
import sqlite3
import time
import warnings
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from getpass import GetPassWarning, getpass
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener
from uuid import uuid4

from .bot_api import NoRedirect
from .flipping_sources import Page
from .instance import InstanceLock
from .markets import HttpResponse, _timestamp, retry_time
from .paths import project_root
from .swift_market import MARKETS, PAGE_SIZE, SOURCE, SwiftMarket
from .vault import load_vault, restrict_directory, save_vault

BASE = "https://partners.swiftgifts.tg"
KEY_FILE = "swift-partner-trial.dpapi"
ROUTES = {
    "listings": ("/api/aggregator", {"market", "collections"}),
    "detail": ("/api/single", {"provider", "id"}),
    "mrkt_bids": ("/api/offers/mrkt", {"collection", "limit", "cursor"}),
    "tonnel_bids": ("/api/collection_offers", {"collection", "limit", "provider", "gift_id"}),
    "mrkt_history": ("/api/actions/services/mrkt", {"collection", "type"}),
    "tonnel_history": ("/api/actions/services/tonnel", {"collection", "type"}),
}


@dataclass(frozen=True)
class SwiftTrial:
    token: str = field(repr=False)
    maximum_requests: int
    expires_at: float
    routes: tuple[str, ...] = tuple(ROUTES)
    minimum_interval: float = 1.25
    trial_id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self):
        if (
            not isinstance(self.token, str)
            or not re.fullmatch(r"[!-~]{12,4096}", self.token)
            or type(self.maximum_requests) is not int
            or not 1 <= self.maximum_requests <= 100
            or type(self.expires_at) not in (int, float)
            or not math.isfinite(self.expires_at)
            or self.expires_at <= 0
            or not isinstance(self.routes, (tuple, list))
            or not self.routes
            or any(not isinstance(route, str) or route not in ROUTES for route in self.routes)
            or type(self.minimum_interval) not in (int, float)
            or not 1.25 <= self.minimum_interval <= 300
            or not isinstance(self.trial_id, str)
            or not re.fullmatch(r"[0-9a-f]{32}", self.trial_id)
        ):
            raise ValueError("invalid_trial_vault")


def load_trial(path):
    payload = load_vault(path)
    if not isinstance(payload, dict) or payload.get("kind") != "swift-no-charge-trial-v1":
        raise ValueError("wrong_trial_vault")
    try:
        return SwiftTrial(**payload["trial"])
    except (TypeError, KeyError):
        raise ValueError("invalid_trial_vault") from None


def _validate_page_request(route, query, body):
    paged = route == "listings" or route.endswith("_history")
    if paged:
        if (
            set(query) != {"page", "limit"}
            or type(query["page"]) is not int
            or not 0 <= query["page"] <= (999 if route == "listings" else 35)
            or query["limit"] != PAGE_SIZE
        ):
            raise ValueError("unapproved_page_bounds")
    elif query:
        raise ValueError("unexpected_page_query")
    if route == "listings":
        markets, names = body.get("market"), body.get("collections")
        if markets not in ([market] for market in MARKETS) or not (
            isinstance(names, list)
            and len(names) == 1
            and isinstance(names[0], str)
            and 0 < len(names[0]) <= 200
        ):
            raise ValueError("unapproved_market_scope")
    elif route == "detail":
        if body.get("provider") not in MARKETS or not isinstance(body.get("id"), str):
            raise ValueError("unapproved_detail_scope")
    elif not isinstance(body.get("collection"), str) or not 0 < len(body["collection"]) <= 200:
        raise ValueError("unapproved_collection_scope")
    if route.endswith("_bids") and body.get("limit") != PAGE_SIZE:
        raise ValueError("unapproved_bid_bounds")
    if route == "tonnel_bids" and (
        body.get("provider") != "tonnel" or not isinstance(body.get("gift_id"), str)
    ):
        raise ValueError("unapproved_tonnel_bid_scope")


def _post(route, query, body, token):
    path, allowed = ROUTES[route]
    if not set(body) <= allowed or not set(query) <= {"page", "limit"}:
        raise ValueError("unapproved_request_fields")
    if "type" in body and body["type"] not in {"buy", "change_price"}:
        raise ValueError("unapproved_activity_filter")
    _validate_page_request(route, query, body)
    url = BASE + path
    if query:
        url += "?" + urlencode(query)
    request = Request(
        url,
        data=json.dumps(body).encode(),
        method="POST",
        headers={
            "X-API-KEY": token,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with build_opener(NoRedirect()).open(request, timeout=8) as response:
            raw = response.read(2_097_153)
            if len(raw) > 2_097_152:
                return HttpResponse(502, None)
            return HttpResponse(
                response.status, json.loads(raw, parse_float=Decimal), dict(response.headers)
            )
    except (RecursionError, UnicodeError):
        return HttpResponse(502, None)
    except HTTPError as exc:
        result = HttpResponse(exc.code, None, dict(exc.headers))
        exc.close()
        return result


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
            self.db.execute("UPDATE partner_gate SET used=used+1,until=?,status=429", (now + 60,))
        return None

    def cooldown(self, response, now, minimum_interval):
        status = response.status
        delay = minimum_interval
        if status == 429 or (
            status == 503 and any(key.lower() == "retry-after" for key in response.headers)
        ):
            delay = retry_time(response.headers, now) - now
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


class SwiftReader:
    def __init__(self, trial, archive, *, send=_post, clock=time.time):
        archive.verify_trial(trial)
        self.trial, self.archive, self.send, self.clock = trial, archive, send, clock

    def __call__(self, route, query, body):
        if route not in self.trial.routes:
            return HttpResponse(403, None)
        if blocked := self.archive.reserve(self.trial, self.clock()):
            return blocked
        try:
            response = self.send(route, query, body, self.trial.token)
        except (OSError, ValueError, HTTPException, RecursionError):
            response = HttpResponse(502, None)
        self.archive.cooldown(response, self.clock(), self.trial.minimum_interval)
        return response


def _read_once(args, archive, trial):
    adapter = SwiftMarket(args.market, SwiftReader(trial, archive))
    if args.side == "detail":
        snapshot = adapter.detail(args.collection, args.gift_id, now=time.time())
        counts = archive.record(
            (args.market, args.collection, "ask", ""),
            Page(snapshot, None, False),
        )
    else:
        scope = args.market, args.collection, args.side, args.gift_id or ""
        page = adapter.page(
            args.collection, args.side, archive.cursor(scope), now=time.time(), gift_id=args.gift_id
        )
        snapshot = page.snapshot
        counts = archive.record(scope, page)
    return {
        "market": args.market,
        "side": args.side,
        "status": snapshot.status,
        "reason": snapshot.reason,
        "read_rows": snapshot.rows,
        "quotes": len(snapshot.quotes),
        "exact_links": sum(bool(quote.exact_url) for quote in snapshot.quotes),
        "photo_references": sum(bool(quote.photo_url) for quote in snapshot.quotes),
        "retry_at": snapshot.retry_at,
        "financial_routes_called": 0,
        "trial_requests_used": archive.used(),
        **counts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    register = commands.add_parser("register")
    register.add_argument(
        "--expires", required=True, help="Provider expiry, ISO 8601 with timezone"
    )
    register.add_argument("--quota", type=int, required=True)
    register.add_argument("--allow", action="append", choices=ROUTES, required=True)
    register.add_argument("--minimum-interval", type=float, default=1.25)
    register.add_argument("--confirm-no-charge", action="store_true", required=True)
    read = commands.add_parser("read")
    read.add_argument("--market", choices=MARKETS, required=True)
    read.add_argument("--collection", required=True)
    read.add_argument("--side", choices=("ask", "detail", "bid", "trade", "event"), required=True)
    read.add_argument("--gift-id")
    args = parser.parse_args()
    folder = project_root() / "data" / "secure-market"
    vault = folder / KEY_FILE
    try:
        restrict_directory(folder)
        with InstanceLock(folder / "swift-partner.lock"):
            ledger = folder / "swift-partner-evidence.sqlite3"
            if args.command == "register":
                if vault.exists() or ledger.exists():
                    raise ValueError("trial_already_registered")
                expires = _timestamp(args.expires)
                if expires is None or expires <= time.time():
                    raise ValueError("trial_already_expired")
                with warnings.catch_warnings():
                    warnings.simplefilter("error", GetPassWarning)
                    trial = SwiftTrial(
                        getpass("Swift read-only trial key: "),
                        args.quota,
                        expires,
                        tuple(dict.fromkeys(args.allow)),
                        args.minimum_interval,
                    )
                with SwiftArchive(ledger) as archive:
                    archive.bind(trial)
                save_vault(vault, {"kind": "swift-no-charge-trial-v1", "trial": asdict(trial)})
                result = {"status": "trial_registered", "network_reads": 0}
            elif not vault.is_file():
                result = {"status": "AUTH_REQUIRED", "network_reads": 0}
            elif not ledger.is_file():
                result = {"status": "UNAVAILABLE", "reason": "trial_ledger_missing"}
            else:
                needs_gift = args.side == "detail" or (
                    args.side == "bid" and args.market == "tonnel"
                )
                if needs_gift != bool(args.gift_id):
                    raise ValueError("unexpected_gift_scope")
                with SwiftArchive(ledger) as archive:
                    trial = load_trial(vault)
                    result = _read_once(args, archive, trial)
    except (OSError, ValueError, sqlite3.Error, GetPassWarning, EOFError) as exc:
        print(json.dumps({"status": "UNAVAILABLE", "reason": type(exc).__name__}))
        raise SystemExit(1) from None
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
