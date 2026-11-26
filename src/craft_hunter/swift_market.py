"""Swift Gifts contract adapter for partner-reported PAPER evidence."""

import json
import re
import time
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

from .flipping_sources import Page
from .markets import FeeSchedule, MarketSnapshot, Quote, _timestamp, retry_time
from .purchase import money

MARKETS = ("tonnel", "mrkt")
SOURCE = "swift_gifts_partner"
PAGE_SIZE = 20
UNAVAILABLE = {
    401: "auth_required",
    402: "trial_inactive",
    403: "permission_required",
    429: "rate_limited",
}
PRICE_BASIS = {
    "ask": "live_listing_total",
    "bid": "bid",
    "trade": "completed_sale",
    "event": "price_change",
}
TRAITS = ("model", "backdrop", "symbol")


def _object(value):
    if not isinstance(value, dict):
        raise ValueError("object_expected")
    return value


def _text(value, limit=200):
    if not isinstance(value, str) or not 0 < len(value) <= limit or not value.isprintable():
        raise ValueError("invalid_text")
    if value != value.strip():
        raise ValueError("surrounding_whitespace")
    return value


def _id(value):
    if type(value) is int and value > 0:
        value = str(value)
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_:-]{1,160}", value):
        raise ValueError("invalid_identifier")
    return value


def _decimal(value):
    if type(value) not in (int, Decimal) or not money(Decimal(value), positive=True):
        raise ValueError("unsupported_amount")
    amount = Decimal(value)
    if amount.adjusted() > 14 or amount.adjusted() < -9:
        raise ValueError("unsupported_amount_range")
    if amount.as_tuple().exponent < -9:
        raise ValueError("unsupported_amount_precision")
    return amount


def _safe_time(value, now):
    if type(value) is int and 1_000_000_000 <= value < 10_000_000_000:
        at = value
    elif type(value) is int and 1_000_000_000_000 <= value < 10_000_000_000_000:
        at = value / 1000
    else:
        at = _timestamp(value)
    if at is not None and not 0 < at <= now:
        raise ValueError("unexpected_upstream_time")
    return at


def _mrkt_link(value, native_id):
    if not isinstance(value, str) or not value.isascii() or not value.isprintable():
        return None
    url = urlsplit(value)
    if url.scheme != "https" or url.netloc != "t.me" or url.path != "/mrkt/app" or url.fragment:
        return None
    query = parse_qs(url.query, keep_blank_values=True)
    values = query.get("startapp", ())
    if len(values) != 1 or set(query) != {"startapp"}:
        return None
    target = values[0].split("=")
    if target[:2] == ["gift_mrkt", native_id] and 2 <= len(target) <= 3:
        return value
    return None


def _photo(value):
    if isinstance(value, str) and value.isascii() and value.isprintable():
        url = urlsplit(value)
        if url.scheme == "https" and url.netloc in {"cdn.swiftgifts.tg", "nft.fragment.com"}:
            if not (url.query or url.fragment):
                return value
    return None


def _terms(row, normalized, market, side, now):
    if side == "ask":
        if normalized["gift"].get("on_sale") is not True:
            raise ValueError("listing_state_unverified")
        if normalized["gift"].get("premarket") is True or any(
            row.get(key) is True for key in ("on_auction", "lucky_buy", "premarket")
        ):
            raise ValueError("unsupported_listing_kind")
        return "partner_reported", None, None, None, 0
    if side == "bid":
        stamp = _safe_time(row.get("created_at"), now)
        expires = row.get("expires_at")
        if expires is not None:
            expires = _safe_time(expires, now + 366 * 86400)
            if expires <= now:
                raise ValueError("expired_bid")
        quantity = row.get("quantity")
        depth = quantity if type(quantity) is int and quantity > 0 else 0
        return "partner_reported", _id(row["offer_id"]), stamp, expires, depth
    stamp = _safe_time(row["date"], now)
    if stamp is None or (market == "tonnel" and row.get("asset") != "TON"):
        raise ValueError("unverified_event_terms")
    return (
        "reported_sale" if side == "trade" else "reported_event",
        _id(normalized["market"]["event_id"]),
        stamp,
        None,
        0,
    )


def _price_components(price_meta, side):
    price = _decimal(price_meta["ton"])
    if (nano := price_meta.get("nano")) is not None:
        if not isinstance(nano, str) or not re.fullmatch(r"[0-9]{1,30}", nano):
            raise ValueError("invalid_nano_amount")
        if Decimal(nano) != price * 10**9:
            raise ValueError("inconsistent_nano_amount")
    original = price_meta.get("seller_ton") if side == "ask" else None
    original = _decimal(original) if original is not None else None
    if side == "ask" and (
        price != _decimal(price_meta["total_ton"]) or (original is not None and original > price)
    ):
        raise ValueError("inconsistent_listing_total")
    return price, original


def normalize(row, market, collection, side, now, *, expected=None):
    normalized = _object(row["normalized"])
    price_meta = _object(normalized["price"])
    gift = _object(normalized["gift"])
    origin = _object(normalized["market"])
    if row.get("provider") != market or origin.get("provider") != market:
        raise ValueError("venue_mismatch")
    if price_meta.get("currency") != "TON" or price_meta.get("basis") != PRICE_BASIS[side]:
        raise ValueError("unsupported_price_basis")
    price, original = _price_components(price_meta, side)
    native = _id(gift["id"]) if gift.get("id") is not None else None
    if side != "bid" and native is None:
        raise ValueError("gift_id_required")
    if expected is not None and native != expected:
        raise ValueError("gift_id_mismatch")
    title = _text(gift["collection"])
    if title.casefold() != collection.casefold():
        raise ValueError("collection_mismatch")
    number = gift.get("number")
    if number is not None and (type(number) is not int or number < 1):
        raise ValueError("invalid_gift_number")
    raw = _object(gift["attributes"])
    traits, rarity = {}, {}
    for name in TRAITS:
        attribute = _object(raw.get(name, {}))
        if attribute.get("name") is not None:
            traits[name] = _text(attribute["name"])
        rate = attribute.get("rarity_permille")
        if type(rate) in (int, Decimal) and Decimal(rate).is_finite() and 0 <= rate <= 1000:
            rarity[name] = str(rate)
    status, event_id, stamp, expires, quantity = _terms(row, normalized, market, side, now)
    if side in {"trade", "event"}:
        events = {
            "trade": {"buy", "purchase", "sale.completed"},
            "event": {"change_price", "price_change", "price_update", "listing.price_changed"},
        }
        if origin.get("event_type") not in events[side]:
            raise ValueError("unverified_native_event_type")
    link = (
        _mrkt_link(gift.get("webapp_url") or row.get("webapp_url"), native)
        if (market == "mrkt" and side == "ask")
        else None
    )
    return Quote(
        market,
        collection,
        side,
        price,
        "TON",
        now,
        source_at=stamp,
        source=SOURCE,
        source_confidence="partner_reported_unverified",
        status=status,
        depth=0,
        native_id=event_id if side == "bid" else native,
        item_id=native,
        event_id=event_id,
        gift_number=number,
        gift_name=title,
        attributes=tuple(traits.items()),
        raw_attributes=json.dumps(
            {"names": traits, "rarity_permille": rarity, "reported_quantity": quantity or None}
        ),
        expires_at=expires,
        expiry_known=expires is not None,
        scope="unverified",
        exact_url=link,
        exact_url_source=SOURCE if link else None,
        photo_url=_photo(gift.get("image_url")),
        source_stamp=datetime.fromtimestamp(stamp, UTC).isoformat() if stamp else None,
        fees=FeeSchedule(currency="TON", source=SOURCE),
        unknown_reasons=("native_market_unverified", "seller_net_unverified")
        + (("upstream_freshness_unverified",) if side in {"ask", "bid"} else ()),
        price_basis=price_meta["basis"],
        provider_ask=original,
        source_variant=_text(row["evidence_source"], 80) if row.get("evidence_source") else None,
    )


class SwiftMarket:
    """The usual MarketAdapter interface plus scoped pages and exact detail."""

    def __init__(self, market, request, *, clock=time.time):
        if market not in MARKETS:
            raise ValueError("unsupported_provider")
        self.market, self.request, self.clock = market, request, clock

    def fetch(self, collection_id, side, *, now):
        return self.page(collection_id, side, now=now).snapshot

    def detail(self, collection, native_id, *, now):
        native_id = _id(native_id)
        page = self._read(
            "detail",
            {},
            {"provider": self.market, "id": native_id},
            collection,
            "ask",
            now,
            exact=native_id,
        )
        return page.snapshot

    def page(self, collection, side, cursor=None, *, now, gift_id=None):
        _text(collection)
        if side == "bid":
            if self.market == "tonnel" and not gift_id:
                return self._unavailable("exact_gift_required")
            body = {"collection": collection, "limit": PAGE_SIZE}
            if self.market == "tonnel":
                if cursor is not None:
                    raise ValueError("tonnel_bid_pagination_unavailable")
                body.update(provider="tonnel", gift_id=_id(gift_id))
            elif cursor:
                body["cursor"] = _text(cursor, 2048)
            return self._read(f"{self.market}_bids", {}, body, collection, side, now, cursor)
        if side not in {"ask", "trade", "event"}:
            return self._unavailable("route_unverified")
        if cursor is not None and not (
            isinstance(cursor, str) and re.fullmatch(r"(?:0|[1-9][0-9]{0,2})", cursor)
        ):
            raise ValueError("invalid_page_cursor")
        index = int(cursor or 0)
        if side != "ask" and index > 35:
            raise ValueError("history_page_limit")
        query = {"page": index, "limit": PAGE_SIZE}
        if side == "ask":
            body = {"market": [self.market], "collections": [collection]}
            return self._read("listings", query, body, collection, side, now, cursor)
        body = {"collection": collection, "type": "buy" if side == "trade" else "change_price"}
        return self._read(f"{self.market}_history", query, body, collection, side, now, cursor)

    def _unavailable(self, reason, *, retry_at=0):
        return Page(
            MarketSnapshot(self.market, "unavailable", reason=reason, retry_at=retry_at),
            None,
            False,
        )

    def _read(self, route, query, body, collection, side, now, cursor=None, *, exact=None):
        _text(collection)
        try:
            response = self.request(route, query, body)
        except (OSError, ValueError):
            return self._unavailable("partner_transport_unavailable")
        observed = max(now, self.clock())
        if response.status != 200:
            retry = retry_time(response.headers, observed) if response.status == 429 else 0
            return self._unavailable(
                UNAVAILABLE.get(response.status, "partner_http_unavailable"), retry_at=retry
            )
        try:
            payload = _object(response.payload)
            rows = self._rows(payload, side)
            continuation, terminal = self._continuation(payload, side, cursor, exact, len(rows))
        except (TypeError, ValueError, KeyError):
            return self._unavailable("partner_schema_unverified")
        quotes, rejected = {}, 0
        for row in rows:
            try:
                item = normalize(
                    _object(row),
                    self.market,
                    collection,
                    side,
                    observed,
                    expected=exact or (body.get("gift_id") if side == "bid" else None),
                )
            except (ValueError, KeyError, TypeError, OverflowError):
                rejected += 1
                continue
            identity = item.event_id or item.native_id if side != "ask" else item.native_id
            if identity in quotes and quotes[identity] != item:
                return self._unavailable("conflicting_partner_identity")
            quotes[identity] = item
        metadata = payload.get("meta", {})
        partial = metadata.get("partial") is True or any(
            metadata.get(key)
            for key in ("providerErrors", "partialProviders", "providers_disabled")
        )
        reason = "partial_provider_response" if partial else "unverified_rows" if rejected else ""
        if reason:
            continuation, terminal = None, False
        return Page(
            MarketSnapshot(
                self.market,
                "partial" if reason else "ok" if rows else "empty",
                tuple(quotes.values()),
                reason=reason,
                rows=len(rows),
            ),
            continuation,
            terminal,
        )

    def _rows(self, payload, side):
        rows = payload["items"] if side in {"ask", "bid"} else []
        if side in {"trade", "event"}:
            if payload["type"] != ("buy" if side == "trade" else "change_price"):
                raise ValueError("wrong_action_type")
            for group in payload["markets"]:
                if group["provider"] != self.market or not isinstance(group["data"], list):
                    raise ValueError("invalid_provider_group")
                rows.extend(group["data"])
        if not isinstance(rows, list):
            raise ValueError("wrong_page_shape")
        _object(payload.get("meta", {}))
        return rows

    def _continuation(self, payload, side, cursor, exact, count):
        if exact:
            if count > 1 or (not count and payload.get("reason") != "listing_unavailable"):
                raise ValueError("unverified_exact_response")
            return None, True
        if side == "bid":
            next_token = _object(payload.get("provider_continuations", {})).get(self.market)
            if next_token is not None:
                next_token = _text(next_token, 2048)
                if self.market != "mrkt" or next_token == cursor or not count:
                    raise ValueError("invalid_bid_cursor")
                return next_token, False
            return None, payload.get("coverage_complete") is True
        current = int(cursor or 0)
        if side != "ask":
            next_page = payload.get("next_page")
            if next_page is not None:
                if type(next_page) is not int or next_page != current + 1 or not count:
                    raise ValueError("invalid_history_page")
                return (str(next_page), False) if next_page <= 35 else (None, False)
            return None, "next_page" in payload and payload.get("next_cursor") is None
        more = payload.get("has_more", payload.get("hasMore"))
        if more is True and count and current < 999:
            return str(current + 1), False
        return None, more is False
