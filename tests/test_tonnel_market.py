"""Offline contract fixtures based on the official free Tonnel replay schema."""

from copy import deepcopy
from decimal import Decimal as D

import pytest

from craft_hunter.markets import FeeSchedule, HttpResponse, MarketCache, TransferRoute, paper_profit
from craft_hunter.tonnel_market import EVENTS_URL, TonnelEventAdapter

NOW = 1794860000.0


def payload(kind="sale.completed"):
    data = {
        "price": 4.65,
        "asset": "TON",
        "source": "LISTING",
        "sale_type": "FIXED",
        "offer_id": "offline-offer",
        "gift": {
            "gift_id": 9338128,
            "gift_num": 39714,
            "gift_name": "Fresh Socks",
            "model": "Peg Leg",
            "backdrop": "English Violet (1%)",
            "symbol": "Worker Ant (0.2%)",
        },
    }
    return {
        "status": "success",
        "nextAfter": "event-1",
        "events": [
            {
                "eventId": "event-1",
                "version": 1,
                "type": kind,
                "occurredAt": "2026-11-09T19:24:57.474Z",
                "data": data,
            }
        ],
    }


def adapter(body, status=200, **kwargs):
    def get(url, *, params, headers):
        assert url == EVENTS_URL and not headers
        assert params["limit"] == "20"
        return HttpResponse(status, body)

    return TonnelEventAdapter(get, **kwargs)


def test_actual_sale_shape_is_trade_with_source_time_not_fresh_bid():
    source = adapter(payload())
    snapshot = source.fetch("Fresh Socks", "trade", now=NOW)
    (q,) = snapshot.quotes
    assert q.side == "trade" and q.status == "completed"
    assert q.price == D("4.65") and q.currency == "TON"
    assert q.observed_at == NOW and q.source_at == pytest.approx(1794252297.474)
    assert q.source_confidence == "verified_event_schema"
    assert q.item_id is None and not q.attributes_verified
    assert q.native_id == "9338128" and q.telegram_reference is None
    assert q.attributes[1] == ("backdrop", "English Violet (1%)")
    assert "historical_event_not_current_quote" in q.unknown_reasons
    assert source.next_after == "event-1" and source.last_event_ids == ("event-1",)


@pytest.mark.parametrize("side,kind", [("ask", "listing.created"), ("bid", "buy_offer.created")])
def test_listing_and_direct_offer_events_have_no_current_depth_or_execution(side, kind):
    (q,) = adapter(payload(kind)).fetch("Fresh Socks", side, now=NOW).quotes
    assert q.side == side and q.status == "historical" and q.depth == 0
    assert q.self_owned is None and q.unlocked is None
    result = paper_profit(
        q if side == "ask" else None,
        q if side == "bid" else None,
        FeeSchedule(),
        TransferRoute("tonnel", "tonnel"),
        now=NOW,
    )
    assert result.profit is None


def test_unknown_types_and_auction_finished_are_not_counted_as_sales():
    body = payload("auction.finished")
    body["events"].append(
        {**deepcopy(body["events"][0]), "eventId": "event-2", "type": "future.event"}
    )
    body["nextAfter"] = "event-2"
    result = adapter(body).fetch("Fresh Socks", "trade", now=NOW)
    assert result.status == "empty" and not result.quotes


def test_collection_filter_does_not_guess_collection_uuid_or_slug():
    result = adapter(payload()).fetch("FreshSocks", "trade", now=NOW)
    assert result.status == "empty" and not result.quotes


@pytest.mark.parametrize(
    "field,value",
    [
        ("price", True),
        ("price", "4.65"),
        ("price", float("nan")),
        ("price", -1),
        ("asset", ""),
        ("asset", None),
    ],
)
def test_bad_money_or_currency_rejects_page_without_advancing_cursor(field, value):
    body = payload()
    body["events"][0]["data"][field] = value
    source = adapter(body)
    result = source.fetch("Fresh Socks", "trade", now=NOW)
    assert result.reason == "schema_error" and not result.quotes
    assert source.next_after is None and source.last_event_ids == ()


@pytest.mark.parametrize(
    "changes",
    [
        {"version": True},
        {"version": 2},
        {"occurredAt": "2026-11-09T19:24:57"},
        {"occurredAt": "2030-01-01T00:00:00Z"},
        {"eventId": ""},
        {"data": []},
    ],
)
def test_bad_envelope_and_naive_or_future_time_reject_entire_page(changes):
    body = payload()
    body["events"][0].update(changes)
    assert adapter(body).fetch("Fresh Socks", "trade", now=NOW).reason == "schema_error"


def test_duplicate_event_id_is_once_and_conflicting_duplicate_rejects():
    body = payload()
    body["events"] *= 2
    assert len(adapter(body).fetch("Fresh Socks", "trade", now=NOW).quotes) == 1
    body["events"][1] = deepcopy(body["events"][1])
    body["events"][1]["data"]["price"] = 8
    assert adapter(body).fetch("Fresh Socks", "trade", now=NOW).reason == "schema_error"


def test_empty_is_distinct_from_unavailable_and_expired_cursor():
    result = adapter({"status": "success", "events": [], "nextAfter": None}).fetch(
        "Fresh Socks", "trade", now=NOW
    )
    assert result.status == "empty" and not result.reason
    assert (
        adapter({}, 400).fetch("Fresh Socks", "trade", now=NOW).reason
        == "cursor_invalid_or_expired"
    )
    assert adapter({}, 403).fetch("Fresh Socks", "trade", now=NOW).reason == "access_blocked"


def test_reader_is_get_only_one_page_and_after_is_explicit():
    calls = []

    def get(url, *, params, headers):
        calls.append((url, params, headers))
        return HttpResponse(200, payload())

    source = TonnelEventAdapter(get, limit=1, after="saved-event")
    source.fetch("Fresh Socks", "trade", now=NOW)
    assert calls == [
        (EVENTS_URL, {"types": "sale.completed", "limit": "1", "after": "saved-event"}, {})
    ]
    # Reader does not silently commit or page a new cursor.
    assert source.after == "saved-event" and source.next_after == "event-1"


def test_config_and_unknown_side_never_make_a_request():
    def forbidden(*args, **kwargs):
        pytest.fail("No documented free fee/config endpoint exists")

    source = TonnelEventAdapter(forbidden)
    assert source.fetch("Fresh Socks", "config", now=NOW).reason == "fees_unavailable"
    with pytest.raises(ValueError):
        source.fetch("Fresh Socks", "wallet", now=NOW)


def test_existing_cache_preserves_30second_gate_across_restart(tmp_path):
    path = tmp_path / "cache.sqlite"
    with MarketCache(path) as cache:
        assert cache.read(adapter(payload()), "Fresh Socks", "trade", now=NOW).quotes
    with MarketCache(path) as cache:
        result = cache.read(adapter({}, status=500), "Fresh Socks", "trade", now=NOW + 1)
        assert result.quotes and result.status == "ok"


def test_transport_errors_never_expose_details_or_replay():
    def failed(*args, **kwargs):
        raise OSError("private transport detail")

    source = TonnelEventAdapter(failed)
    result = source.fetch("Fresh Socks", "trade", now=NOW)
    assert result.reason == "network_error" and not result.quotes


def test_float_precision_is_labeled_and_other_assets_stay_distinct():
    body = payload()
    body["events"][0]["data"]["asset"] = "USDT"
    (q,) = adapter(body).fetch("Fresh Socks", "trade", now=NOW).quotes
    assert q.currency == "USDT" and "json_number_precision_unverified" in q.unknown_reasons
