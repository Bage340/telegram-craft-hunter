"""Read-only market contracts and conditional paper calculations; no built-in network client."""

import json
import math
import sqlite3
import time
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Literal, Protocol
from uuid import UUID

from .portals_listing import PORTALS_SHARE_SOURCE, portals_share_url
from .purchase import cashflow

Side = Literal["ask", "bid", "trade", "config", "event"]
PORTALS_BASE = "https://portal-market.com/partners"
PORTALS_DOCS = "https://docs.portals.tg/developers/api/"


@dataclass(frozen=True)
class FeeSchedule:
    """All amounts per gift in currency; rates are fractions. None means unknown."""

    currency: str = "GRAM"
    source: str = ""
    buyer_rate: Decimal | None = None
    seller_rate: Decimal | None = None
    transfer: Decimal | None = None
    delivery: Decimal | None = None
    gift_withdraw: Decimal | None = None
    funds_withdraw: Decimal | None = None
    network: Decimal | None = None
    slippage: Decimal | None = None
    other: Decimal | None = None
    offer: Decimal | None = None


@dataclass(frozen=True)
class Quote:
    market: str
    collection_id: str
    side: str
    price: Decimal
    currency: str
    observed_at: float
    source_at: float | None = None
    depth: int = 1
    status: str = "active"
    source: str = ""
    source_confidence: str = "documented_schema_only"
    item_id: str | None = None
    attributes: tuple[tuple[str, str], ...] = ()
    attributes_verified: bool = False
    self_owned: bool | None = None
    unlocked: bool | None = None
    scope: str = "item"
    expires_at: float | None = None
    fees: FeeSchedule = field(default_factory=FeeSchedule)
    unknown_reasons: tuple[str, ...] = ()
    native_id: str | None = None
    telegram_reference: str | int | None = None
    raw_attributes: str = "null"
    event_id: str | None = None
    source_stamp: str | None = None
    unit_price_verified: bool = False
    gift_number: int | None = None
    gift_name: str | None = None
    photo_url: str | None = None
    exact_url: str | None = None
    exact_url_source: str | None = None
    single_gift: bool | None = None
    fiat_in_progress: bool | None = None
    expiry_known: bool = False
    market_floor: Decimal | None = None
    price_basis: str | None = None
    provider_ask: Decimal | None = None
    source_context_url: str | None = None
    source_variant: str | None = None


@dataclass(frozen=True)
class MarketSnapshot:
    market: str
    status: str
    quotes: tuple[Quote, ...] = ()
    reason: str = ""
    stale: bool = False
    retry_at: float = 0
    fees: FeeSchedule = field(default_factory=FeeSchedule)

    rows: int = 0
    excluded_bundle_rows: int = 0
    excluded_unknown_sales: int = 0


@dataclass(frozen=True)
class HttpResponse:
    status: int
    payload: object
    headers: Mapping[str, str] = field(default_factory=dict)


class HttpGet(Protocol):
    def __call__(
        self, url: str, *, params: Mapping[str, str], headers: Mapping[str, str]
    ) -> HttpResponse: ...


class MarketAdapter(Protocol):
    market: str

    def fetch(self, collection_id: str, side: Side, *, now: float) -> MarketSnapshot: ...


class MRKTAdapter:
    market = "mrkt"

    def fetch(self, collection_id: str, side: Side, *, now: float) -> MarketSnapshot:
        return MarketSnapshot(self.market, "unavailable", reason="official_contract_unverified")


class TonnelAdapter:
    market = "tonnel"

    def fetch(self, collection_id: str, side: Side, *, now: float) -> MarketSnapshot:
        return MarketSnapshot(self.market, "unavailable", reason="event_schema_unverified")


def _money(value: object) -> Decimal:
    if not isinstance(value, str):
        raise ValueError("Expected decimal string")
    number = Decimal(value)
    if not number.is_finite() or number <= 0:
        raise ValueError("Expected finite positive price")
    return number


def _optional_market_floor(row):
    value = row.get("floor_price")
    if not isinstance(value, str):
        return None
    try:
        return _money(value)
    except (ValueError, InvalidOperation):
        return None


def _timestamp(value: object) -> float | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Expected ISO timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timestamp has no timezone")
    return parsed.timestamp()


def _rows(value: object) -> list:
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ValueError("Expected array of objects")
    return value


def retry_time(headers, now):
    metadata = {key.lower(): value for key, value in headers.items()}
    retry_at = now + 30
    for key in ("retry-after", "x-ratelimit-reset"):
        value = metadata.get(key, "")
        try:
            delay = float(value)
        except (TypeError, ValueError):
            if key != "retry-after" or not value:
                continue
            try:
                date = parsedate_to_datetime(value)
                delay = date.timestamp() - now if date.tzinfo else 0
            except (TypeError, ValueError, OverflowError):
                continue
        if math.isfinite(delay):
            retry_at = max(retry_at, now + delay)
    return retry_at


class PortalsAdapter:
    market = "portals"
    base_url = PORTALS_BASE
    requires_key = True

    def __init__(self, get: HttpGet, *, partner_key: str | None = None):
        self._get, self._key = get, partner_key

    def fetch(
        self,
        collection_id: str | None,
        side: Side,
        *,
        now: float | None = None,
        offset: int = 0,
        period: str | None = None,
        listing_id: str | None = None,
        bid_scope: str | None = None,
        book_limit: int = 20,
        ask_traits: Mapping[str, str] | None = None,
        trade_traits: Mapping[str, str] | None = None,
        newest: bool = False,
        chronological: bool = False,
    ) -> MarketSnapshot:
        if bid_scope not in (None, "broad", "trait") or (bid_scope and side != "bid"):
            raise ValueError("Invalid book scope")
        if type(book_limit) is not int or not 1 <= book_limit <= 100:
            raise ValueError("Invalid collection book limit")
        traits = ask_traits or trade_traits
        if traits and (
            (ask_traits and side != "ask")
            or (trade_traits and (side != "trade" or not self.requires_key))
            or collection_id is None
            or listing_id is not None
            or set(traits) - {"models", "backdrops", "symbols"}
            or any(
                not isinstance(value, str) or not value.strip() or "," in value
                for value in traits.values()
            )
        ):
            raise ValueError("Invalid trait filter")
        if self.requires_key and not self._key:
            return MarketSnapshot(self.market, "unavailable", reason="auth_required")
        if collection_id is None:
            if side != "ask" or not newest or offset or listing_id is not None or ask_traits:
                raise ValueError("Market-wide reading is limited to the newest listed page")
        else:
            UUID(collection_id)
        if newest and (side != "ask" or listing_id is not None):
            raise ValueError("Newest ordering requires an ask page")
        max_offset = 100_000 if newest else 700
        if type(offset) is not int or not 0 <= offset <= max_offset:
            raise ValueError("Invalid page offset")
        if period not in (None, "seven_days", "fourteen_days", "one_month"):
            raise ValueError("Invalid sales period")
        if listing_id is not None:
            UUID(listing_id)
            if side != "ask":
                raise ValueError("Invalid detail side")
        if now is not None and not math.isfinite(now):
            raise ValueError("Invalid observation time")
        paths = {
            "ask": "/nfts/search",
            "bid": f"/collection-offers/{collection_id}/all",
            "trade": "/market/actions/",
            "config": "/market/config",
        }
        params = {"limit": "20"}
        if collection_id is not None:
            params["collection_id"] = collection_id
        if side == "ask":
            ordering = "listed_at desc" if newest else "price asc"
            params.update(status="listed", sort_by=ordering, offset=str(offset))
            if listing_id is not None:
                params.update(ids=listing_id, limit="1")
        elif side == "trade":
            # The live API accepts the filter alias 'buy', while returned completed
            # events are named 'purchase'. A requested period was not validated live.
            params.update(action_types="buy", offset=str(offset))
            if chronological:
                params["sort_by"] = "created_at desc"
            if period is not None:
                params["period"] = period
        elif side == "config":
            params = {}
        elif side == "bid":
            params = {"limit": str(book_limit)}
            if bid_scope:
                params["scope"] = bid_scope
        else:
            raise ValueError("Unsupported quote side")
        if traits:
            params.update({f"filter_by_{name}": value for name, value in traits.items()})
        try:
            response = self.read(paths[side], params)
        except (OSError, TimeoutError):
            return MarketSnapshot(self.market, "unavailable", reason="network_error")
        if now is None:
            now = time.time()
        if response.status != 200:
            reason = {429: "rate_limited", 403: "access_blocked", 401: "auth_rejected"}.get(
                response.status, f"http_{response.status}"
            )
            retry_at = retry_time(response.headers, now) if response.status == 429 else now + 30
            return MarketSnapshot(self.market, "unavailable", reason=reason, retry_at=retry_at)
        try:
            return self._parse(response.payload, collection_id, side, now)
        except (ValueError, TypeError, KeyError, InvalidOperation, OverflowError):
            return MarketSnapshot(self.market, "unavailable", reason="schema_error")

    def read(self, path, params):
        return self._get(
            self.base_url + path,
            params=params,
            headers={"Authorization": "partners " + self._key}
            if self.requires_key and self._key
            else {},
        )

    def _parse(
        self, payload: object, collection: str | None, side: Side, now: float
    ) -> MarketSnapshot:
        if side == "config":
            value = Decimal(payload["commission"])
            if (
                not isinstance(payload["commission"], str)
                or not value.is_finite()
                or not 0 <= value < 1
            ):
                raise ValueError("Invalid commission fraction")
            return MarketSnapshot(
                self.market,
                "ok",
                fees=FeeSchedule(source=PORTALS_DOCS + "get-market-config", seller_rate=value),
            )
        if side == "bid":
            if isinstance(payload, dict):
                rows = _rows(payload["offers"])
            else:
                rows = [offer for group in _rows(payload) for offer in _rows(group["offers"])]
        else:
            rows = _rows(payload["results" if side == "ask" else "actions"])
        quotes = []
        excluded_bundle_rows = excluded_unknown_sales = 0
        for row in rows:
            if side == "trade":
                action = row.get("type")
                if action == "bundle_purchase":
                    excluded_bundle_rows += 1
                    continue
                if action != "purchase":
                    continue
            trade_gift = row.get("nft") if side == "trade" else None
            if side == "trade":
                bundle = row.get("bundle")
                nested = trade_gift.get("bundle_id") if isinstance(trade_gift, dict) else None
                if (bundle is not None and bundle is not False) or nested is not None:
                    excluded_bundle_rows += 1
                    continue
                if not isinstance(trade_gift, dict):
                    excluded_unknown_sales += 1
                    continue
            if side == "ask" and row.get("status") != "listed":
                continue
            if side == "bid" and row.get("status") != "pending":
                continue
            nft = trade_gift if side == "trade" else row
            if (
                not isinstance(nft, dict)
                or (collection is not None and nft["collection_id"] != collection)
                or not isinstance(nft["id"], str)
                or not nft["id"]
            ):
                raise ValueError("Invalid quote identity")
            row_collection = collection or str(UUID(nft["collection_id"]))
            price = _money(row["price" if side == "ask" else "amount"])
            depth, scope, expiry, owned = 1, "item", None, None
            if side == "bid":
                maximum, current = row["max_nfts"], row["current_nfts"]
                if (
                    type(maximum) is not int
                    or type(current) is not int
                    or not 0 <= current <= maximum
                ):
                    raise ValueError("Invalid bid depth")
                depth, expiry = maximum - current, _timestamp(row.get("expires_at"))
                filters = row["scope"]
                if isinstance(filters, dict):
                    if not set(filters) <= {"models", "backdrops", "symbols"} or any(
                        not isinstance(v, list) or any(not isinstance(x, str) or not x for x in v)
                        for v in filters.values()
                    ):
                        raise ValueError("Invalid bid filters")
                    scope = "trait" if any(filters.values()) else "broad"
                else:
                    scope = filters
                if scope not in {"broad", "trait"}:
                    raise ValueError("Invalid bid scope")
                if "sender_id" in row:
                    owned = True if row["sender_id"] is not None else None
                elif self.requires_key:
                    # The authenticated contract exposes sender_id only for the key's owner.
                    owned = False
                if depth == 0 or (expiry is not None and expiry <= now):
                    continue
            source_at = _timestamp(
                row.get({"ask": "listed_at", "bid": "updated_at", "trade": "created_at"}[side])
            )
            unlock = _timestamp(row.get("unlocks_at")) if side == "ask" else None
            if side == "ask" and type(row.get("is_owned")) is bool:
                owned = row["is_owned"]
            raw_traits = nft.get("attributes")
            traits = (
                tuple(
                    (item["type"], item["value"])
                    for item in raw_traits
                    if isinstance(item, dict)
                    and item.get("type") in {"model", "backdrop", "symbol"}
                    and isinstance(item.get("value"), str)
                    and item["value"]
                )
                if isinstance(raw_traits, list) and side != "bid"
                else ()
            )
            number = nft.get("external_collection_number")
            if type(number) is not int or number < 1:
                number = None
            share_url = portals_share_url(nft["id"]) if side == "ask" else None
            quotes.append(
                Quote(
                    self.market,
                    row_collection,
                    side,
                    price,
                    "GRAM",
                    now,
                    source_at,
                    depth,
                    source=PORTALS_DOCS,
                    status="completed" if side == "trade" else "active",
                    attributes=traits,
                    self_owned=owned,
                    scope=scope,
                    expires_at=expiry,
                    unlocked=(unlock <= now) if unlock is not None else None,
                    unknown_reasons=("identity_and_attributes_unverified", "complete_fees_unknown"),
                    native_id=nft["id"],
                    telegram_reference=nft.get("tg_id"),
                    gift_number=number,
                    gift_name=nft.get("name") if isinstance(nft.get("name"), str) else None,
                    photo_url=nft.get("photo_url")
                    if isinstance(nft.get("photo_url"), str)
                    else None,
                    exact_url=share_url,
                    exact_url_source=PORTALS_SHARE_SOURCE if share_url else None,
                    source_stamp=row.get("created_at") if side == "trade" else None,
                    unit_price_verified=side == "trade" and "bundle" in row,
                    single_gift=nft["bundle_id"] is None
                    if side == "ask" and "bundle_id" in nft
                    else None,
                    fiat_in_progress=row.get("fiat_purchase_in_progress")
                    if side == "ask" and type(row.get("fiat_purchase_in_progress")) is bool
                    else None,
                    expiry_known=side == "bid" and "expires_at" in row,
                    market_floor=_optional_market_floor(row) if side == "ask" else None,
                    raw_attributes=json.dumps(
                        row["scope"]
                        if side == "bid" and isinstance(row["scope"], dict)
                        else nft.get("attributes"),
                        sort_keys=True,
                    ),
                )
            )
        return MarketSnapshot(
            self.market,
            "ok" if quotes else "empty",
            tuple(quotes),
            rows=len(rows),
            excluded_bundle_rows=excluded_bundle_rows,
            excluded_unknown_sales=excluded_unknown_sales,
        )


class PublicPortalsAdapter(PortalsAdapter):
    """Bounded reads of the same anonymous endpoints used by the official web app.

    Bids/history may reject unauthenticated requests. Such responses remain
    unavailable; this adapter does not log in or bypass authentication.
    """

    market = "portals_public"
    base_url = "https://portal-market.com/api"
    requires_key = False


def _encode(snapshot: MarketSnapshot) -> str:
    return json.dumps(asdict(snapshot), default=str)


def _fees(data: dict) -> FeeSchedule:
    return FeeSchedule(
        **{
            k: Decimal(v) if v is not None and k not in {"currency", "source"} else v
            for k, v in data.items()
        }
    )


def quote_from_payload(data: dict) -> Quote:
    row = data.copy()
    row["price"], row["fees"] = Decimal(row["price"]), _fees(row["fees"])
    for name in ("market_floor", "provider_ask"):
        if row.get(name) is not None:
            row[name] = Decimal(row[name])
    row["attributes"] = tuple(tuple(a) for a in row["attributes"])
    row["unknown_reasons"] = tuple(row["unknown_reasons"])
    return Quote(**row)


def _decode(payload: str) -> MarketSnapshot:
    data = json.loads(payload)
    quotes = tuple(map(quote_from_payload, data.pop("quotes")))
    data["fees"] = _fees(data["fees"])
    return MarketSnapshot(**data, quotes=quotes)


class MarketCache:
    """Additive SQLite cache; reservations commit before injected HTTP executes."""

    def __init__(self, path: str | Path, *, refresh_seconds: float = 30):
        if not math.isfinite(refresh_seconds) or refresh_seconds < 30:
            raise ValueError("Market refresh must be at least 30 seconds")
        self.refresh_seconds = refresh_seconds
        self.db = sqlite3.connect(path, isolation_level=None, timeout=5)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS market_quote_cache(
                cache_key TEXT PRIMARY KEY, next_at REAL NOT NULL, payload TEXT);
            CREATE TABLE IF NOT EXISTS market_quote_gate(
                market TEXT PRIMARY KEY, next_at REAL NOT NULL);
        """)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def read(
        self, adapter: MarketAdapter, collection_id: str, side: Side, *, now: float
    ) -> MarketSnapshot:
        if not math.isfinite(now):
            raise ValueError("Invalid cache time")
        key = json.dumps([adapter.market, collection_id, side])
        rate_key = "portals" if adapter.market == "portals_public" else adapter.market
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute(
                "SELECT next_at,payload FROM market_quote_cache WHERE cache_key=?", (key,)
            ).fetchone()
            gate = self.db.execute(
                "SELECT max(next_at) FROM market_quote_gate WHERE market IN (?,?)",
                (rate_key, "portals_public" if rate_key == "portals" else rate_key),
            ).fetchone()
            blocked = max(row[0] if row else 0, (gate[0] or 0) if gate else 0) > now
            if not blocked:
                self.db.execute(
                    "INSERT INTO market_quote_cache VALUES(?,?,NULL) "
                    "ON CONFLICT(cache_key) DO UPDATE SET next_at=excluded.next_at",
                    (key, now + self.refresh_seconds),
                )
                self.db.execute(
                    "INSERT INTO market_quote_gate VALUES(?,?) "
                    "ON CONFLICT(market) DO UPDATE SET next_at=excluded.next_at",
                    (rate_key, now + 1),
                )
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
        previous = _decode(row[1]) if row and row[1] else None
        if blocked:
            if previous:
                stale = previous.stale or any(
                    now - q.observed_at >= self.refresh_seconds for q in previous.quotes
                )
                return replace(previous, stale=stale)
            return MarketSnapshot(adapter.market, "unavailable", reason="refresh_gated")
        result = adapter.fetch(collection_id, side, now=now)
        if result.status == "unavailable" and previous and previous.quotes:
            result = replace(result, quotes=previous.quotes, stale=True)
        with self.db:
            self.db.execute(
                "UPDATE market_quote_cache SET payload=? WHERE cache_key=?", (_encode(result), key)
            )
            self.db.execute(
                "UPDATE market_quote_gate SET next_at=max(next_at,?) WHERE market=?",
                (result.retry_at, rate_key),
            )
        return result


@dataclass(frozen=True)
class TransferRoute:
    buy_market: str
    sell_market: str
    verified: bool = False
    unlocked: bool = False
    source: str = ""


@dataclass(frozen=True)
class PaperProfit:
    profit: Decimal | None = None
    roi: Decimal | None = None
    reasons: tuple[str, ...] = ()
    conditional: bool = True
    buy_all_in: Decimal | None = None
    sell_net: Decimal | None = None


def paper_profit(
    ask: Quote | None,
    bid: Quote | None,
    fees: FeeSchedule,
    route: TransferRoute,
    *,
    now: float,
    max_age: float = 30,
) -> PaperProfit:
    """One gift. Legacy route legs apply on exit and buyer rate applies on entry."""
    reasons = []
    if ask is None or ask.side != "ask":
        reasons.append("missing_ask")
    if bid is None or bid.side != "bid":
        reasons.append("missing_bid")
    if reasons:
        return PaperProfit(reasons=tuple(reasons))
    assert ask is not None and bid is not None
    if not math.isfinite(now) or not math.isfinite(max_age) or max_age <= 0:
        raise ValueError("Invalid paper observation window")
    if ask.currency != bid.currency or ask.currency != fees.currency:
        reasons.append("currency_mismatch")
    if ask.collection_id != bid.collection_id or not ask.collection_id:
        reasons.append("collection_mismatch")
    if not ask.attributes_verified or not bid.attributes_verified:
        reasons.append("attributes_unverified")
    if bid.scope not in {"item", "broad", "trait"} or (bid.scope == "trait" and not bid.attributes):
        reasons.append("scope_unverified")
    if not set(bid.attributes).issubset(ask.attributes) or (
        bid.scope == "item" and ask.item_id != bid.item_id
    ):
        reasons.append("attributes_mismatch")
    if bid.scope == "item" and (not ask.item_id or not bid.item_id):
        reasons.append("gift_identity_unknown")
    for q in (ask, bid):
        if not isinstance(q.price, Decimal) or not q.price.is_finite() or q.price <= 0:
            reasons.append("invalid_price")
        if not math.isfinite(q.observed_at) or not 0 <= now - q.observed_at < max_age:
            reasons.append("stale_quote")
        if not q.source or q.source_confidence != "verified" or q.unknown_reasons:
            reasons.append("source_unverified")
        if q.status != "active" or (q.expires_at is not None and q.expires_at <= now):
            reasons.append("inactive_quote")
        if type(q.depth) is not int or q.depth < 1:
            reasons.append("insufficient_depth")
        if q.self_owned is not False:
            reasons.append("self_trade" if q.self_owned else "self_ownership_unknown")
        if q.unlocked is not True:
            reasons.append("transfer_locked")
    if not route.verified or not route.source:
        reasons.append("route_unverified")
    if not route.unlocked:
        reasons.append("transfer_locked")
    if (route.buy_market, route.sell_market) != (ask.market, bid.market):
        reasons.append("route_mismatch")
    costs = [v for k, v in asdict(fees).items() if k not in {"currency", "source"}]
    if not fees.source or any(
        not isinstance(v, Decimal) or not v.is_finite() or v < 0 for v in costs
    ):
        reasons.append("missing_fees")
    if reasons:
        return PaperProfit(reasons=tuple(dict.fromkeys(reasons)))
    flow = cashflow(
        ask.price,
        bid.price,
        ask.price * fees.buyer_rate,
        bid.price * fees.seller_rate + sum(costs[2:]),
        Decimal(0),
    )
    if flow is None:
        return PaperProfit(reasons=("invalid_arithmetic",))
    return PaperProfit(
        flow.profit,
        flow.profit / flow.buy_all_in,
        buy_all_in=flow.buy_all_in,
        sell_net=flow.sell_net,
    )
