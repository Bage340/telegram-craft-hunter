from decimal import Decimal

import pytest

from craft_hunter.markets import HttpResponse
from craft_hunter.swift_market import SwiftMarket

GIFT = "c50820f1-1dde-4713-b1d0-164221e64d47"
NOW = 1795667800.0


def record(provider="mrkt", *, basis="live_listing_total", token="TON", **changes):
    return {
        "provider": provider,
        "normalized": {
            "market": {"provider": provider, "event_id": "e1", "event_type": "purchase"},
            "gift": {
                "id": GIFT if provider == "mrkt" else "4672",
                "collection": "Artisan Brick",
                "number": 42,
                "on_sale": True,
                "attributes": {kind: {"name": "Trait"} for kind in ("model", "backdrop", "symbol")},
            },
            "price": {
                "currency": token,
                "basis": basis,
                "ton": Decimal("2.340000001"),
                "total_ton": Decimal("2.340000001"),
                "seller_ton": Decimal("2.2"),
                "nano": "2340000001",
            },
        },
        **changes,
    }


def test_market_adapter_preserves_price_basis_and_never_creates_executable_quote():
    def post(route, query, body):
        assert route == "listings" and query == {"page": 0, "limit": 20}
        assert body == {"market": ["mrkt"], "collections": ["Artisan Brick"]}
        return HttpResponse(200, {"items": [record()], "has_more": True})

    page = SwiftMarket("mrkt", post, clock=lambda: NOW).page("Artisan Brick", "ask", now=NOW)
    assert page.next_cursor == "1"
    (quote,) = page.snapshot.quotes
    assert quote.price == Decimal("2.340000001") and quote.provider_ask == Decimal("2.2")
    assert quote.price_basis == "live_listing_total"
    assert quote.status == "partner_reported" and quote.source_at is None
    assert quote.exact_url is None and quote.fees.seller_rate is None


def test_partial_wrong_venue_and_history_are_not_current_quotes():
    def post(*_):
        return HttpResponse(
            200,
            {
                "items": [record("tonnel"), record(basis="completed_sale")],
                "has_more": False,
                "meta": {"partial": True},
            },
        )

    page = SwiftMarket("mrkt", post, clock=lambda: NOW).page("Artisan Brick", "ask", now=NOW)
    assert not page.snapshot.quotes and not page.terminal
    assert page.snapshot.reason == "partial_provider_response"


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (401, "auth_required"),
        (403, "permission_required"),
        (402, "trial_inactive"),
        (429, "rate_limited"),
    ],
)
def test_partner_failures_are_sanitized_and_preserve_retry(status, reason):
    reply = HttpResponse(status, {"error": "secret-key"}, {"Retry-After": "75"})
    result = SwiftMarket("tonnel", lambda *_: reply).fetch("Artisan Brick", "ask", now=NOW)
    assert result.reason == reason and result.reason.find("secret") < 0
    assert (result.retry_at >= NOW + 75) == (status == 429)


def test_tonnel_bids_require_exact_gift_and_trade_requires_native_event_id():
    calls = []

    def post(route, query, body):
        calls.append((route, query, body))
        return HttpResponse(
            200,
            {
                "type": "buy",
                "markets": [
                    {
                        "provider": "tonnel",
                        "data": [
                            record(
                                "tonnel",
                                basis="completed_sale",
                                date="2026-11-25T04:00:00Z",
                                asset="TON",
                            ),
                            record(
                                "tonnel",
                                basis="last_sale",
                                date="2026-11-25T04:00:00Z",
                                asset="TON",
                            ),
                            record(
                                "tonnel",
                                basis="completed_sale",
                                date="2026-11-25T04:00:00Z",
                                asset="USDT",
                            ),
                        ],
                    }
                ],
            },
        )

    adapter = SwiftMarket("tonnel", post, clock=lambda: NOW)
    assert adapter.fetch("Artisan Brick", "bid", now=NOW).reason == "exact_gift_required"
    assert not calls
    result = adapter.fetch("Artisan Brick", "trade", now=NOW)
    (quote,) = result.quotes
    assert calls[0][0] == "tonnel_history" and quote.event_id == "e1"
    assert quote.status == "reported_sale" and not quote.unit_price_verified


def test_same_market_direct_link_and_exact_id_are_required():
    good = record(
        webapp_url=f"https://t.me/mrkt/app?startapp=gift_mrkt%3D{GIFT}%3DArtisan_Brick", giftId=GIFT
    )
    foreign = dict(good, webapp_url=f"https://t.me/example/app?startapp=gift_mrkt%3D{GIFT}")
    for row, expected in ((good, True), (foreign, False)):
        adapter = SwiftMarket(
            "mrkt", lambda *_, item=row: HttpResponse(200, {"items": [item]}), clock=lambda: NOW
        )
        (quote,) = adapter.detail("Artisan Brick", GIFT, now=NOW).quotes
        assert bool(quote.exact_url) is expected
