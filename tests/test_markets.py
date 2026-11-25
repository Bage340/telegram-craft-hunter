from dataclasses import replace
from decimal import Decimal as D

import pytest

from craft_hunter.markets import (
    FeeSchedule,
    HttpResponse,
    MarketCache,
    MRKTAdapter,
    PortalsAdapter,
    Quote,
    TonnelAdapter,
    TransferRoute,
    paper_profit,
)

NOW = 1800000000.0
COLLECTION = "8a7aaa10-0567-4651-8595-dc82f274cc20"


def ask_payload():
    return {
        "results": [
            {
                "id": "listing",
                "collection_id": COLLECTION,
                "price": "10.125",
                "status": "listed",
                "attributes": [],
                "tg_id": "Gift-1",
                "listed_at": "2027-01-15T07:59:50Z",
                "unlocks_at": None,
            }
        ],
        "total_count": 1,
    }


def test_live_bid_envelope_and_scope_object_are_not_mistaken_for_an_nft():
    payload = {
        "offers": [
            {
                "id": "offer",
                "collection_id": COLLECTION,
                "amount": "444",
                "max_nfts": 2,
                "current_nfts": 0,
                "status": "pending",
                "created_at": "2027-01-15T07:59:50Z",
                "updated_at": "2027-01-15T07:59:50Z",
                "expires_at": None,
                "scope": {"models": ["Enderman"], "backdrops": ["Black"], "symbols": []},
            }
        ],
        "total_count": 1,
    }
    result = adapter(payload).fetch(COLLECTION, "bid", now=NOW)
    assert result.status == "ok" and len(result.quotes) == 1
    q = result.quotes[0]
    assert q.scope == "trait" and q.depth == 2 and q.item_id is None
    assert "Enderman" in q.raw_attributes
    assert q.attributes_verified is False


def test_live_history_filter_uses_buy_but_still_requires_purchase_events():
    captured = []

    def get(url, *, params, headers):
        captured.append(params)
        return HttpResponse(200, {"actions": []})

    PortalsAdapter(get, partner_key="fixture-key").fetch(COLLECTION, "trade", now=NOW)
    assert captured[0]["action_types"] == "buy" and "period" not in captured[0]


def adapter(payload, status=200, headers=None):
    def get(url, *, params, headers):
        assert url.startswith("https://portal-market.com/partners/")
        assert params.get("collection_id", COLLECTION) == COLLECTION
        assert "Authorization" in headers
        return response

    response = HttpResponse(status, payload, headers or {})
    return PortalsAdapter(get, partner_key="synthetic-offline-key")


def quote(side="ask", **kwargs):
    return replace(
        Quote(
            "portals",
            COLLECTION,
            side,
            D("10"),
            "GRAM",
            NOW,
            source="offline verified fixture",
            source_confidence="verified",
            item_id="Gift-1",
            attributes=(("model", "Red"),),
            attributes_verified=True,
            self_owned=False,
            unlocked=True,
        ),
        **kwargs,
    )


def fees(**kwargs):
    return replace(
        FeeSchedule(
            "GRAM",
            "offline route audit",
            D("0.01"),
            D("0.02"),
            D("0.1"),
            D("0.2"),
            D("0.3"),
            D("0.4"),
            D("0.5"),
            D("0.6"),
            D("0.7"),
            D("0.8"),
        ),
        **kwargs,
    )


def route(**kwargs):
    return replace(
        TransferRoute(
            "portals", "portals", verified=True, unlocked=True, source="offline route audit"
        ),
        **kwargs,
    )


def test_disabled_sources_and_missing_key_never_use_transport():
    def forbidden(*args, **kwargs):
        pytest.fail("network should not be attempted")

    for source in (MRKTAdapter(), TonnelAdapter(), PortalsAdapter(forbidden)):
        result = source.fetch(COLLECTION, "ask", now=NOW)
        assert result.status == "unavailable"
        assert result.reason
        assert result.quotes == ()


def test_portals_ask_preserves_decimal_currency_and_unknown_identity():
    result = adapter(ask_payload()).fetch(COLLECTION, "ask", now=NOW)
    (q,) = result.quotes
    assert q.price == D("10.125") and q.currency == "GRAM"
    assert q.source_at == NOW - 10
    assert q.observed_at == NOW
    assert q.item_id is None  # tg_id format has not been live-verified
    assert not q.attributes_verified and q.self_owned is None
    assert q.fees.seller_rate is None


@pytest.mark.parametrize("bad", [0, "0", "-1", "NaN", "Infinity", 1.1, True, None])
def test_portals_rejects_invalid_money_without_returning_partial_quotes(bad):
    payload = ask_payload()
    payload["results"][0]["price"] = bad
    result = adapter(payload).fetch(COLLECTION, "ask", now=NOW)
    assert result.status == "unavailable" and result.reason == "schema_error"
    assert not result.quotes


def test_portals_live_clock_is_sampled_after_response(monkeypatch):
    from craft_hunter import markets

    stamp = [NOW]
    payload = ask_payload()

    def get(*args, **kwargs):
        stamp[0] += 20
        return HttpResponse(200, payload)

    monkeypatch.setattr(markets.time, "time", lambda: stamp[0])
    result = PortalsAdapter(get, partner_key="fixture").fetch(COLLECTION, "ask")
    assert result.quotes[0].observed_at == NOW + 20


def test_exact_lookup_cannot_infer_absence_from_filtered_rows():
    from uuid import UUID

    from craft_hunter.flipping_sources import PortalsSource

    listing = str(UUID(int=2000))
    for row in ({}, {"status": "unlisted", "id": str(UUID(int=2001))}):
        result = PortalsSource(adapter({"results": [row]})).detail(COLLECTION, listing)
        assert result.status == "unavailable"
        assert result.reason == "detail_rows_unverified"
    assert PortalsSource(adapter({"results": []})).detail(COLLECTION, listing).status == "empty"


def test_empty_is_not_schema_error_and_listing_is_not_purchase():
    assert (
        adapter({"results": [], "total_count": 0}).fetch(COLLECTION, "ask", now=NOW).status
        == "empty"
    )
    result = adapter({"actions": [{"type": "listing"}]}).fetch(COLLECTION, "trade", now=NOW)
    assert result.status == "empty"
    assert adapter({"results": "wrong"}).fetch(COLLECTION, "ask", now=NOW).reason == "schema_error"


def test_bid_depth_expiry_self_and_trait_remain_explicit():
    offer = {
        "id": "offer",
        "collection_id": COLLECTION,
        "amount": "15",
        "status": "pending",
        "scope": "trait",
        "max_nfts": 5,
        "current_nfts": 2,
        "sender_id": 99,
        "updated_at": None,
        "expires_at": "2027-01-15T08:01:00Z",
    }
    result = adapter([{"offers": [offer], "total_count": 1}]).fetch(COLLECTION, "bid", now=NOW)
    (bid,) = result.quotes
    assert bid.depth == 3 and bid.self_owned is True
    assert bid.scope == "trait" and not bid.attributes_verified
    assert bid.source_at is None
    offer["expires_at"] = "2027-01-15T07:59:00Z"
    assert (
        adapter([{"offers": [offer], "total_count": 1}]).fetch(COLLECTION, "bid", now=NOW).status
        == "empty"
    )


def test_completed_purchase_and_config_commission_are_not_price_floors():
    payload = {
        "actions": [
            {
                "type": "purchase",
                "amount": "12.3",
                "created_at": "2027-01-15T07:59:50Z",
                "nft": {"id": "nft", "collection_id": COLLECTION},
            }
        ]
    }
    (trade,) = adapter(payload).fetch(COLLECTION, "trade", now=NOW).quotes
    assert trade.side == "trade" and trade.price == D("12.3")
    config = adapter({"commission": "0.02"}).fetch(COLLECTION, "config", now=NOW)
    assert config.fees.seller_rate == D("0.02")
    assert config.fees.network is None


def test_cache_restart_gate_failure_and_stale_are_persisted(tmp_path):
    path = tmp_path / "existing.sqlite"
    with MarketCache(path) as cache:
        result = cache.read(adapter(ask_payload()), COLLECTION, "ask", now=NOW)
        assert len(result.quotes) == 1 and not result.stale
    with MarketCache(path) as cache:
        result = cache.read(adapter({}, status=500), COLLECTION, "ask", now=NOW + 1)
        assert result.status == "ok" and not result.stale  # no premature request
        failed = cache.read(adapter({}, status=500), COLLECTION, "ask", now=NOW + 30)
        assert failed.stale and failed.reason == "http_500"
        assert failed.quotes[0].observed_at == NOW
    with MarketCache(path) as cache:
        blocked = cache.read(adapter(ask_payload()), COLLECTION, "ask", now=NOW + 31)
        assert blocked.stale and blocked.reason == "http_500"


def test_429_blocks_other_queries_after_restart_and_honors_reset(tmp_path):
    path = tmp_path / "quotes.sqlite"
    with MarketCache(path) as cache:
        result = cache.read(adapter({}, 429, {"Retry-After": "120"}), COLLECTION, "ask", now=NOW)
        assert result.reason == "rate_limited"
    with MarketCache(path) as cache:
        result = cache.read(
            adapter([{"offers": [], "total_count": 0}]), COLLECTION, "bid", now=NOW + 31
        )
        assert result.reason == "refresh_gated"
        result = cache.read(
            adapter([{"offers": [], "total_count": 0}]), COLLECTION, "bid", now=NOW + 120
        )
        assert result.status == "empty"


def test_refresh_cannot_be_reduced_below_30_seconds(tmp_path):
    with pytest.raises(ValueError):
        MarketCache(tmp_path / "cache.sqlite", refresh_seconds=29)


def test_paper_profit_charges_every_leg_and_keeps_snapshot_conditional():
    result = paper_profit(quote(), quote("bid", price=D("20")), fees(), route(), now=NOW)
    # 10 buy + .1 buyer + .4 seller + 3.6 flat costs = 14.1
    assert result.profit == D("5.9")
    assert result.roi == D("5.9") / D("10.1")
    assert result.buy_all_in == D("10.1") and result.sell_net == D("16")
    assert result.conditional and not result.reasons


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"currency": "TON"}, "currency_mismatch"),
        ({"depth": 0}, "insufficient_depth"),
        ({"observed_at": NOW - 31}, "stale_quote"),
        ({"self_owned": True}, "self_trade"),
        ({"self_owned": None}, "self_ownership_unknown"),
        ({"attributes": (("model", "Blue"),)}, "attributes_mismatch"),
        ({"attributes_verified": False}, "attributes_unverified"),
        ({"unlocked": False}, "transfer_locked"),
        ({"status": "cancelled"}, "inactive_quote"),
    ],
)
def test_paper_profit_blocks_unexecutable_bid(change, reason):
    result = paper_profit(quote(), quote("bid", price=D("20"), **change), fees(), route(), now=NOW)
    assert result.profit is None and result.roi is None
    assert reason in result.reasons


def test_missing_bid_fees_or_route_never_invents_profit():
    assert "missing_bid" in paper_profit(quote(), None, fees(), route(), now=NOW).reasons
    assert (
        "missing_fees"
        in paper_profit(quote(), quote("bid"), fees(network=None), route(), now=NOW).reasons
    )
    assert (
        "route_unverified"
        in paper_profit(quote(), quote("bid"), fees(), route(verified=False), now=NOW).reasons
    )


def test_cross_market_profit_requires_a_matching_verified_route():
    bid = quote("bid", market="tonnel", price=D("20"))
    assert "route_mismatch" in paper_profit(quote(), bid, fees(), route(), now=NOW).reasons
    assert paper_profit(quote(), bid, fees(), route(sell_market="tonnel"), now=NOW).profit == D(
        "5.9"
    )


def test_cache_reservation_is_visible_to_another_connection_before_http_finishes(tmp_path):
    path = tmp_path / "shared.sqlite"

    def get(url, *, params, headers):
        with MarketCache(path) as other:
            blocked = other.read(adapter(ask_payload()), COLLECTION, "ask", now=NOW)
            assert blocked.reason == "refresh_gated"
            assert not blocked.quotes
        return HttpResponse(200, ask_payload())

    with MarketCache(path) as cache:
        assert (
            cache.read(
                PortalsAdapter(get, partner_key="offline-test"), COLLECTION, "ask", now=NOW
            ).status
            == "ok"
        )


def test_native_reference_and_opaque_attributes_survive_cache_without_claiming_identity(tmp_path):
    payload = ask_payload()
    payload["results"][0]["attributes"] = [{"unverified_shape": "Red"}]
    with MarketCache(tmp_path / "cache.sqlite") as cache:
        cache.read(adapter(payload), COLLECTION, "ask", now=NOW)
        (q,) = cache.read(adapter({}), COLLECTION, "ask", now=NOW + 1).quotes
    assert q.native_id == "listing"
    assert q.telegram_reference == "Gift-1"
    assert "unverified_shape" in q.raw_attributes
    assert q.item_id is None and not q.attributes_verified


def test_network_failure_reserves_refresh_even_without_prior_quotes(tmp_path):
    def failed_get(url, **kwargs):
        raise OSError("private transport detail should not escape")

    with MarketCache(tmp_path / "cache.sqlite") as cache:
        result = cache.read(
            PortalsAdapter(failed_get, partner_key="offline-test"), COLLECTION, "ask", now=NOW
        )
        assert result.reason == "network_error"
        assert (
            cache.read(adapter(ask_payload()), COLLECTION, "ask", now=NOW + 5).reason
            == "network_error"
        )


@pytest.mark.parametrize("bad", [None, "", "unexpected"])
def test_unknown_bid_scope_cannot_be_used_for_exact_profit(bad):
    result = paper_profit(quote(), quote("bid", scope=bad), fees(), route(), now=NOW)
    assert result.profit is None and "scope_unverified" in result.reasons
