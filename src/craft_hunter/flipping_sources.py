"""Bounded, read-only v1.5 market adapters."""

import asyncio
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener
from uuid import UUID

from dotenv import dotenv_values

from .bot_api import NoRedirect
from .browser_market import BrowserGet
from .instance import InstanceLock
from .market_credentials import load_key
from .markets import HttpResponse, MarketSnapshot, PortalsAdapter, retry_time
from .portals_catalog import Collection
from .portals_history_chain import MAX_HISTORY_OFFSET
from .portals_price_updates import PAGE_SIZE, PriceUpdatePage, decode_price_updates
from .tonnel_market import EVENTS_URL, TonnelEventAdapter

DEFAULT_COLLECTION = "6d216503-7294-4204-aece-ac11534640a4"


@dataclass(frozen=True)
class Capabilities:
    market: str
    status: str
    currency: str
    asks: bool = False
    detail: bool = False
    bids: bool = False
    history: bool = False
    photo_field: bool = False
    exact_links: bool = False
    balance: bool = False
    fees_verified: bool = False
    buy_supported: bool = False
    reason: str = ""


PORTALS = Capabilities(
    "portals",
    "READ_ONLY",
    "GRAM",
    asks=True,
    detail=True,
    bids=True,
    history=True,
    photo_field=True,
    exact_links=True,
    balance=True,
    reason="base_fee_only; wallet_may_be_unavailable",
)
TONNEL = Capabilities(
    "tonnel",
    "HISTORY_ONLY",
    "TON / TONNEL / USDT",
    history=True,
    reason="current_snapshot_unverified; official_market_ui_403",
)
MRKT = Capabilities(
    "mrkt",
    "ACCESS_BLOCKED",
    "unknown",
    reason="NO_APPROVED_API / UI_EMPTY",
)


@dataclass(frozen=True)
class Page:
    snapshot: MarketSnapshot
    next_cursor: str | None
    terminal: bool


@dataclass(frozen=True)
class Balance:
    currency: str
    available: Decimal | None = None
    frozen: Decimal | None = None
    reason: str = ""
    http_status: int | None = None


class PortalsPacedGet:
    """One on-disk gate for both Portals aliases, held over the actual request."""

    def __init__(self, get, path, *, clock=time.time, sleep=time.sleep):
        self.get, self.path, self.clock, self.sleep = get, Path(path), clock, sleep

    def __call__(self, url, *, params, headers):
        with InstanceLock(str(self.path) + ".lock"), closing(sqlite3.connect(self.path)) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS pacing"
                "(id INTEGER PRIMARY KEY, until REAL, status INTEGER)"
            )
            row = db.execute("SELECT until,status FROM pacing WHERE id=1").fetchone()
            if row and row[0] > self.clock():
                if row[1]:
                    return HttpResponse(row[1], None, {"Retry-After": str(row[0] - self.clock())})
                self.sleep(row[0] - self.clock())
            # Leave a cooldown across an unexpected process exit during dispatch.
            self._save(db, self.clock() + 60, 429)
            response = None
            try:
                response = self.get(url, params=params, headers=headers)
                return response
            finally:
                now = self.clock()
                status = response.status if response is not None else 0
                if status == 429:
                    self._save(db, retry_time(response.headers, now), status)
                elif status in {401, 403}:
                    self._save(db, now + 300, status)
                else:
                    self._save(db, now + 1.5, 0)

    @staticmethod
    def _save(db, until, status):
        with db:
            db.execute("INSERT OR REPLACE INTO pacing VALUES(1,?,?)", (until, status))


class PortalsSource:
    capabilities = PORTALS

    def __init__(self, adapter):
        self.adapter = adapter

    def page(self, collection, side, cursor=None, *, period=None):
        offset = int(cursor or 0)
        result = self.adapter.fetch(collection, side, now=time.time(), offset=offset, period=period)
        ok = result.status in {"ok", "empty"}
        terminal = ok and result.rows < 20
        follow = str(offset + 20) if ok and not terminal and offset + 20 <= 700 else None
        return Page(result, follow, terminal)

    def collections(self):
        try:
            response = self.adapter.read("/collections/preview", {})
        except OSError:
            return "network_error", ()
        if response.status != 200:
            reason = {401: "auth_rejected", 403: "access_blocked", 429: "rate_limited"}
            return reason.get(response.status, f"http_{response.status}"), ()
        try:
            rows = response.payload["collections"]
            if not isinstance(rows, list) or not rows:
                raise ValueError("Unexpected collection catalog")
            catalog = {}
            for row in rows:
                collection_id, name = str(UUID(row["id"])), row["name"]
                if not isinstance(name, str) or not name.strip() or collection_id in catalog:
                    raise ValueError("Invalid catalog identity")
                volume = (
                    Decimal(row["day_volume"]) if isinstance(row.get("day_volume"), str) else None
                )
                if volume is not None and (
                    not volume.is_finite() or not 0 <= volume < Decimal("1e21")
                ):
                    volume = None
                zero = row.get("zero_commission")
                catalog[collection_id] = Collection(
                    collection_id, name, volume, zero if type(zero) is bool else None
                )
        except (AttributeError, KeyError, TypeError, ValueError, InvalidOperation):
            return "catalog_schema_error", ()
        return "ok", tuple(catalog.values())

    def market_head(self):
        return self.adapter.fetch(None, "ask", now=time.time(), newest=True)

    def listing_page(self, collection, cursor):
        offset = int(cursor or 0)
        result = self.adapter.fetch(collection, "ask", now=time.time(), offset=offset, newest=True)
        ok = result.status in {"ok", "empty"}
        terminal = ok and result.rows < 20
        follow = str(offset + 16) if ok and not terminal and offset + 16 <= 100_000 else None
        return Page(result, follow, terminal)

    def history_page(self, collection, cursor):
        offset = int(cursor or 0)
        result = self.adapter.fetch(
            collection,
            "trade",
            now=time.time(),
            offset=offset,
            period="one_month",
            chronological=True,
        )
        ok = result.status in {"ok", "empty"}
        terminal = ok and result.rows < 20
        follow = (
            str(offset + 16) if ok and not terminal and offset + 16 <= MAX_HISTORY_OFFSET else None
        )
        return Page(result, follow, terminal)

    def price_update_page(self, offset=0):
        if type(offset) is not int or not 0 <= offset <= MAX_HISTORY_OFFSET:
            raise ValueError("Invalid Portals price event offset")
        params = {
            "action_types": "price_update",
            "sort_by": "created_at desc",
            "limit": str(PAGE_SIZE),
            "offset": str(offset),
        }
        try:
            result = self.adapter.read("/market/actions/", params)
        except (OSError, TimeoutError):
            return PriceUpdatePage("unavailable", reason="network_error")
        if result.status == 200:
            return decode_price_updates(result.payload, now=time.time())
        reasons = {401: "auth_rejected", 403: "access_blocked", 429: "rate_limited"}
        return PriceUpdatePage(
            "unavailable",
            reason=reasons.get(result.status, f"http_{result.status}"),
            retry_at=retry_time(result.headers, time.time()) if result.status == 429 else 0,
        )

    def floor_page(self, collection):
        return self.page(collection, "ask")

    def scoped_history(self, collection, traits, *, offset=0):
        return self.adapter.fetch(
            collection,
            "trade",
            now=time.time(),
            period="one_month",
            chronological=True,
            trade_traits=traits,
            offset=offset,
        )

    def scoped_asks(self, collection, traits):
        return self.adapter.fetch(collection, "ask", now=time.time(), ask_traits=traits)

    def scoped_offers(self, collection, scope, *, limit=50):
        return self.adapter.fetch(
            collection,
            "bid",
            now=time.time(),
            bid_scope=scope,
            book_limit=limit,
        )

    def zero_commission(self, collection):
        try:
            response = self.adapter.read("/collection-offers/collections", {})
            if response.status != 200 or not isinstance(response.payload, dict):
                return None
            rows = response.payload.get("collections")
            if not isinstance(rows, list):
                return None
            selected = [
                row for row in rows if isinstance(row, dict) and row.get("id") == collection
            ]
            value = selected[0].get("zero_commission") if len(selected) == 1 else None
            return value if type(value) is bool else None
        except OSError:
            return None

    def detail(self, collection, listing_id):
        result = self.adapter.fetch(collection, "ask", now=time.time(), listing_id=listing_id)
        if result.status == "ok" and (
            len(result.quotes) != 1 or result.quotes[0].native_id != listing_id
        ):
            return MarketSnapshot("portals", "unavailable", reason="detail_identity_mismatch")
        return result

    def fees(self, collection):
        return self.adapter.fetch(collection, "config", now=time.time())

    def balance(self):
        try:
            response = self.adapter.read("/users/wallets/", {})
        except OSError:
            return Balance("GRAM", reason="wallet_read_failed")
        status = response.status
        if status != 200:
            reason = {
                401: "wallet_auth_rejected",
                403: "wallet_access_blocked",
                429: "wallet_rate_limited",
            }.get(status, "wallet_server_error" if 500 <= status <= 599 else "wallet_http_error")
            return Balance("GRAM", reason=reason, http_status=status)
        try:
            values = [response.payload[key] for key in ("balance", "frozen_funds")]
            if not all(isinstance(value, str) and len(value) <= 64 for value in values):
                raise ValueError("Wallet amounts must be decimal strings")
            available, frozen = map(Decimal, values)
            if any(not v.is_finite() or v < 0 for v in (available, frozen)):
                raise ValueError("Invalid wallet amount")
        except (KeyError, TypeError, InvalidOperation, ValueError):
            return Balance("GRAM", reason="wallet_schema_unverified", http_status=status)
        return Balance("GRAM", available, frozen, http_status=status)


def tonnel_get(url, *, params, headers):
    if (
        url != EVENTS_URL
        or headers
        or set(params) - {"types", "limit", "after"}
        or params.get("types") != "sale.completed"
        or not 1 <= int(params.get("limit", 0)) <= 500
        or not isinstance(params.get("after", ""), str)
        or len(params.get("after", "")) > 512
    ):
        raise ValueError("Unexpected Tonnel replay request")
    request = Request(url + "?" + urlencode(params), method="GET")
    try:
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            raw = response.read(2_097_153)
            if len(raw) > 2_097_152:
                raise OSError("Tonnel response exceeds limit")
            try:
                payload = json.loads(raw, parse_float=Decimal)
            except (ValueError, UnicodeError):
                payload = None
            return HttpResponse(response.status, payload, dict(response.headers))
    except HTTPError as exc:
        return HttpResponse(exc.code, None, dict(exc.headers))


class UnavailableSource:
    def __init__(self, capabilities):
        self.capabilities = capabilities

    def unavailable(self):
        return MarketSnapshot(
            self.capabilities.market, "unavailable", reason=self.capabilities.reason
        )

    def page(self, collection, side, cursor=None, *, period=None):
        return Page(self.unavailable(), None, False)

    def detail(self, collection, listing_id):
        return self.unavailable()

    def fees(self, collection):
        return self.unavailable()

    def balance(self):
        return Balance(self.capabilities.currency, reason=self.capabilities.reason)


class TonnelSource(UnavailableSource):
    def __init__(self, get=tonnel_get):
        super().__init__(TONNEL)
        self.get = get

    def page(self, collection, side, cursor=None, *, period=None):
        if side != "trade":
            return super().page(collection, side, cursor, period=period)
        adapter = TonnelEventAdapter(
            self.get,
            limit=500,
            after=cursor,
            all_collections=collection == "*",
            retain_future=True,
        )
        snapshot = adapter.fetch(collection, side, now=time.time())
        terminal = snapshot.status in {"ok", "empty"} and snapshot.rows < adapter.limit
        return Page(snapshot, adapter.next_after, terminal)


class AsyncSource:
    """A single owner thread per synchronous source, including Chrome teardown."""

    def __init__(self, capabilities, factory):
        self.capabilities, self.factory = capabilities, factory
        self.thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix=capabilities.market)
        self.source = None

    def _call(self, method, args, kwargs):
        if self.source is None:
            self.source = self.factory()
        return getattr(self.source, method)(*args, **kwargs)

    async def _run(self, method, *args, **kwargs):
        return await asyncio.get_running_loop().run_in_executor(
            self.thread, self._call, method, args, kwargs
        )

    async def page(self, collection, side, cursor=None, *, period=None):
        return await self._run("page", collection, side, cursor, period=period)

    async def detail(self, collection, listing):
        return await self._run("detail", collection, listing)

    async def collections(self):
        return await self._run("collections")

    async def market_head(self):
        return await self._run("market_head")

    async def listing_page(self, collection, cursor):
        return await self._run("listing_page", collection, cursor)

    async def history_page(self, collection, cursor):
        return await self._run("history_page", collection, cursor)

    async def price_update_page(self, offset=0):
        return await self._run("price_update_page", offset)

    async def floor_page(self, collection):
        return await self._run("floor_page", collection)

    async def scoped_history(self, collection, traits, *, offset=0):
        return await self._run("scoped_history", collection, traits, offset=offset)

    async def scoped_asks(self, collection, traits):
        return await self._run("scoped_asks", collection, traits)

    async def scoped_offers(self, collection, scope, *, limit=50):
        return await self._run("scoped_offers", collection, scope, limit=limit)

    async def zero_commission(self, collection):
        return await self._run("zero_commission", collection)

    async def fees(self, collection):
        return await self._run("fees", collection)

    async def balance(self):
        return await self._run("balance")

    async def close(self):
        try:

            def close_source():
                close = getattr(self.source, "close", None)
                if close:
                    close()

            await asyncio.get_running_loop().run_in_executor(self.thread, close_source)
        finally:
            self.thread.shutdown(wait=False, cancel_futures=True)


class LocalPortals(PortalsSource):
    def __init__(self, folder):
        settings = dotenv_values(folder / "market.env")
        owner = int(settings["PORTALS_OWNER_ID"])
        token = load_key(settings["PORTALS_KEY_VAULT"], owner_id=owner).token
        self.browser = BrowserGet()
        self.browser.__enter__()
        super().__init__(
            PortalsAdapter(
                PortalsPacedGet(self.browser, folder / "v15-portals-gate.sqlite3"),
                partner_key=token,
            )
        )

    def close(self):
        self.browser.__exit__(None, None, None)


def sources(folder, *, enabled=("portals", "tonnel", "mrkt")):
    return {
        caps.market: AsyncSource(caps, factory)
        for caps, factory in (
            (PORTALS, lambda: LocalPortals(folder)),
            (TONNEL, TonnelSource),
            (MRKT, lambda: UnavailableSource(MRKT)),
        )
        if caps.market in enabled
    }
