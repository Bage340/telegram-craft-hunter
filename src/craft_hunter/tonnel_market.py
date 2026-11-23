"""One-page reader for the documented free Tonnel public marketplace replay.

These are historical events, never proof of a current executable listing or
bid. The injected HttpGet owns transport; no credentials or financial methods.
"""

import json
import math
from collections.abc import Mapping
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from .markets import FeeSchedule, HttpGet, MarketSnapshot, Quote, Side, retry_time

EVENTS_URL = "https://gifts.coffin.meme/api/marketplace/events"
CONTRACT_URL = "https://gifts.coffin.meme/MARKETPLACE_EVENTS.md"
EVENT_TYPES = {
    "ask": ("listing.created", "listing.price_changed"),
    "bid": ("buy_offer.created",),
    "trade": ("sale.completed",),
}
EVENT_LIMITATIONS = (
    "historical_event_not_current_quote",
    "gift_identity_and_attributes_unverified",
    "complete_fees_unknown",
    "ownership_unknown",
    "transfer_state_unknown",
)


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise ValueError("Expected bounded nonempty public text")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Unexpected control character")
    return value


def _occurred_at(value: object, now: float, *, retain_future=False) -> float:
    text = _text(value)
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError("Expected UTC event timestamp")
    result = parsed.timestamp()
    if not math.isfinite(result) or result < 0 or (result > now and not retain_future):
        raise ValueError("Invalid or future event timestamp")
    return result


def _money(value: object) -> Decimal:
    # JSON numbers, not invented decimal-string support. Decimal is allowed for
    # transports that preserve numeric tokens with json.loads(parse_float=...).
    if type(value) not in (int, float, Decimal):
        raise ValueError("Expected JSON numeric price")
    number = Decimal(str(value))
    if not number.is_finite() or number <= 0:
        raise ValueError("Expected positive finite price")
    return number


def _gift(value: object) -> dict:
    if not isinstance(value, dict):
        raise ValueError("Missing public gift")
    for name in ("gift_id", "gift_num"):
        if type(value.get(name)) is not int or value[name] <= 0:
            raise ValueError("Invalid public gift identity")
    for name in ("gift_name", "model", "backdrop", "symbol"):
        _text(value.get(name))
    return value


class TonnelEventAdapter:
    """Explicit one-page replay; caller commits next_after with downstream work.

    collection_id here is the exact native PublicGift.gift_name, not a guessed
    Telegram slug or another market's UUID. Existing MarketCache supplies the
    >=30s refresh gate; direct use must preserve the same bound externally.
    """

    market = "tonnel"

    def __init__(
        self,
        get: HttpGet,
        *,
        limit: int = 20,
        after: str | None = None,
        all_collections: bool = False,
        retain_future: bool = False,
    ):
        self.all_collections, self.retain_future = all_collections, retain_future
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Tonnel replay limit must be 1..500")
        if after is not None:
            _text(after)
        self._get = get
        self.limit = limit
        self.after = after
        self.next_after: str | None = None
        self.last_event_ids: tuple[str, ...] = ()

    def fetch(self, collection_id: str, side: Side, *, now: float) -> MarketSnapshot:
        _text(collection_id)
        if type(now) not in (int, float):
            raise ValueError("Invalid observation time")
        try:
            valid_time = math.isfinite(now) and now >= 0
        except OverflowError:
            valid_time = False
        if not valid_time:
            raise ValueError("Invalid observation time")
        self.next_after, self.last_event_ids = None, ()
        if side == "config":
            return self._unavailable("fees_unavailable")
        if side not in EVENT_TYPES:
            raise ValueError("Unsupported event side")
        params = {"types": ",".join(EVENT_TYPES[side]), "limit": str(self.limit)}
        if self.after is not None:
            params["after"] = self.after
        try:
            response = self._get(EVENTS_URL, params=params, headers={})
        except OSError:
            return self._unavailable("network_error")
        if response.status != 200:
            reason = {
                400: "cursor_invalid_or_expired",
                401: "auth_required",
                403: "access_blocked",
                429: "rate_limited",
            }.get(response.status, f"http_{response.status}")
            retry_at = 0
            if response.status == 429:
                retry_at = retry_time(response.headers, now)
            return self._unavailable(reason, retry_at=retry_at)
        try:
            return self._parse(response.payload, collection_id, side, now)
        except (ValueError, TypeError, KeyError, InvalidOperation, OverflowError):
            return self._unavailable("schema_error")

    @staticmethod
    def _unavailable(reason: str, *, retry_at: float = 0) -> MarketSnapshot:
        return MarketSnapshot(
            "tonnel",
            "unavailable",
            reason=reason,
            retry_at=retry_at,
            fees=FeeSchedule(currency=""),
        )

    def _parse(self, payload: object, collection: str, side: str, now: float) -> MarketSnapshot:
        if not isinstance(payload, dict) or payload.get("status") != "success":
            raise ValueError("Invalid replay envelope")
        rows, cursor = payload["events"], payload["nextAfter"]
        if not isinstance(rows, list) or len(rows) > self.limit:
            raise ValueError("Invalid replay page length")
        if cursor is not None:
            _text(cursor)
        seen, quotes = {}, []
        for row in rows:
            if (
                not isinstance(row, dict)
                or type(row.get("version")) is not int
                or row["version"] != 1
            ):
                raise ValueError("Unsupported event envelope")
            event_id, kind = _text(row["eventId"]), _text(row["type"])
            occurred_at = _occurred_at(row["occurredAt"], now, retain_future=self.retain_future)
            if not isinstance(row["data"], Mapping):
                raise ValueError("Invalid event data")
            if event_id in seen:
                if seen[event_id] != row:
                    raise ValueError("Conflicting duplicate event")
                continue
            seen[event_id] = row
            if kind not in EVENT_TYPES[side]:
                continue  # Canonical sales exclude auction.finished and all barter/rent.
            quote = self._quote(row, occurred_at, side, now)
            if self.all_collections or quote.collection_id == collection:
                quotes.append(quote)
        if rows and cursor != rows[-1]["eventId"]:
            raise ValueError("Replay cursor must identify the last processed event")
        self.next_after, self.last_event_ids = cursor, tuple(seen)
        return MarketSnapshot(
            self.market,
            "ok" if quotes else "empty",
            tuple(quotes),
            fees=FeeSchedule(currency=""),
            rows=len(rows),
        )

    def _quote(self, row: dict, occurred_at: float, side: str, now: float) -> Quote:
        data = row["data"]
        gift = _gift(data["gift"])
        price, asset = _money(data["price"]), _text(data["asset"])
        reasons = list(EVENT_LIMITATIONS)
        if occurred_at > now:
            reasons.append("CLOCK_SKEW")
        if type(data["price"]) is float:
            reasons.append("json_number_precision_unverified")
        if row["type"] == "listing.created":
            sale_type = _text(data["sale_type"])
            if sale_type == "DUTCH":
                reasons.append("dutch_price_not_current")
            elif sale_type != "FIXED":
                reasons.append("sale_type_unrecognized")
        if side == "trade":
            _text(data["source"])
        native_id = _text(data["offer_id"]) if side == "bid" else str(gift["gift_id"])
        evidence = {
            name: gift[name]
            for name in (
                "gift_id",
                "gift_num",
                "gift_name",
                "model",
                "backdrop",
                "symbol",
            )
        }
        evidence.update(event_id=row["eventId"], event_type=row["type"])
        for name in ("source", "sale_type", "offer_id"):
            if name in data:
                evidence[name] = data[name]
        return Quote(
            market=self.market,
            collection_id=gift["gift_name"],
            side=side,
            price=price,
            currency=asset,
            observed_at=now,
            source_at=occurred_at,
            depth=1 if side == "trade" else 0,
            status="completed" if side == "trade" else "historical",
            source=EVENTS_URL,
            source_confidence="verified_event_schema",
            attributes=tuple((name, gift[name]) for name in ("model", "backdrop", "symbol")),
            native_id=native_id,
            event_id=row["eventId"],
            source_stamp=row["occurredAt"],
            gift_number=gift["gift_num"],
            gift_name=gift["gift_name"],
            unit_price_verified=side == "trade" and type(data["price"]) is not float,
            raw_attributes=json.dumps(evidence, ensure_ascii=False, sort_keys=True),
            fees=FeeSchedule(currency=asset),
            unknown_reasons=tuple(reasons),
        )
