"""Offline evidence fixtures: none represent live prices or demand."""

import json
import sqlite3
from dataclasses import replace
from decimal import Decimal as D

import pytest

from craft_hunter.markets import FeeSchedule, HttpResponse, PortalsAdapter, Quote, TransferRoute
from craft_hunter.paper_pipeline import (
    DemandEvidence,
    PaperCandidate,
    PaperStore,
    evaluate_candidate,
)
from craft_hunter.valuation import GiftTraits, TierThreshold, ValuationPolicy

NOW = 1800000000.0


def policy():
    return ValuationPolicy(
        (
            TierThreshold("T1", D("5"), D("0.3"), 0.9, 0.8, 10),
            TierThreshold("T2", D("3"), D("0.2"), 0.8, 0.6, 5),
            TierThreshold("T3", D("1"), D("0.1"), 0.6, 0.3, 1),
        ),
        currency="GRAM",
    )


def candidate():
    ask = Quote(
        "portals",
        "collection",
        "ask",
        D("10"),
        "GRAM",
        NOW,
        source="offline verified fixture",
        source_confidence="verified",
        item_id="Gift-777",
        attributes=(("model", "Red"), ("backdrop", "Black")),
        attributes_verified=True,
        self_owned=False,
        unlocked=True,
        native_id="listing-1",
        source_at=NOW - 86400,
    )
    fees = FeeSchedule(
        "GRAM",
        "offline all-leg fee audit",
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
    )
    return PaperCandidate(
        gift_id="Gift-777",
        traits=GiftTraits("collection", "Red", "Black", 777),
        ask=ask,
        bid=replace(ask, side="bid", price=D("20"), native_id="offer-1"),
        fees=fees,
        route=TransferRoute("portals", "portals", True, True, "offline route audit"),
        traits_source="offline official-item association",
        traits_verified=True,
        demand=DemandEvidence("offline measured sample", NOW, 0.95, 0.9, 12, 5, True),
        risk_reserve=D("0.5"),
    )


def test_same_market_uses_all_leg_fees_reserve_and_explicit_demand():
    result = evaluate_candidate(candidate(), policy(), now=NOW)
    assert result.mode == "same_market"
    assert result.result.status == "ACCEPT" and result.result.tier == "T1"
    assert result.profit.profit == D("5.9")
    assert result.result.net_profit == D("5.4")
    assert result.result.roi == D("5.4") / D("14.6")
    assert result.market.total_fees == D("4.1")
    assert result.market.observed_at == NOW  # listed_at is not snapshot freshness.


def test_cross_market_requires_a_specific_verified_route():
    c = candidate()
    c = replace(c, bid=replace(c.bid, market="tonnel"))
    assert "route_mismatch" in evaluate_candidate(c, policy(), now=NOW).reasons
    c = replace(c, route=replace(c.route, sell_market="tonnel"))
    result = evaluate_candidate(c, policy(), now=NOW)
    assert result.mode == "cross_market" and result.result.status == "ACCEPT"


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({"bid": None}, "missing_bid"),
        ({"fees": None}, "missing_fees"),
        ({"route": None}, "route_unverified"),
        ({"traits_verified": False}, "traits_unverified"),
        ({"traits_source": ""}, "traits_unverified"),
        ({"demand": None}, "demand_missing"),
        ({"risk_reserve": None}, "risk_reserve_unknown"),
        ({"input_reasons": ("snapshot_stale",)}, "snapshot_stale"),
    ],
)
def test_incomplete_evidence_never_creates_market_or_profit_alert(changes, reason):
    result = evaluate_candidate(replace(candidate(), **changes), policy(), now=NOW)
    assert result.result.status == "NEEDS_REVIEW"
    assert result.market is None and result.result.net_profit is None
    assert reason in result.reasons


def test_source_currency_never_becomes_ton_or_stars():
    for currency in ("TON", "STARS"):
        result = evaluate_candidate(candidate(), replace(policy(), currency=currency), now=NOW)
        assert "currency_mismatch" in result.reasons and result.market is None


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("observed_at", NOW - 30, "stale_quote"),
        ("observed_at", NOW + 1, "stale_quote"),
        ("source_at", float("nan"), "invalid_quote_time"),
        ("expires_at", float("nan"), "invalid_quote_time"),
        ("attributes", (("model", "Other"),), "traits_mismatch"),
        ("price", D("NaN"), "invalid_price"),
    ],
)
def test_bad_quote_cannot_bypass_freshness_or_trait_gates(field, value, reason):
    c = candidate()
    result = evaluate_candidate(replace(c, ask=replace(c.ask, **{field: value})), policy(), now=NOW)
    assert reason in result.reasons and result.result.tier is None


@pytest.mark.parametrize(
    "changes",
    [
        {"verified": "yes"},
        {"source": ""},
        {"observed_at": NOW + 1},
        {"observed_at": NOW - 61},
        {"confidence": float("nan")},
        {"comparable_sales": 0},
        {"recent_sales": True},
    ],
)
def test_demand_must_be_explicit_finite_fresh_and_observed(changes):
    c = candidate()
    result = evaluate_candidate(
        replace(c, demand=replace(c.demand, **changes)),
        policy(),
        now=NOW,
    )
    assert result.market is None and result.result.tier is None
    assert "demand_unverified" in result.reasons


def test_decision_and_outbox_are_atomic_and_deduped_across_restart(tmp_path):
    path = tmp_path / "paper.sqlite"
    with PaperStore(path) as store:
        first = store.evaluate_and_save(candidate(), policy(), now=NOW)
        assert first.inserted
        pending = store.pending()
        assert len(pending) == 1
        payload = json.loads(pending[0].payload)
        assert payload["paper_only"] is True
        assert D(payload["result"]["net_profit"]) == D("5.4")
        assert payload["candidate"]["ask"]["source_at"] == NOW - 86400
    with PaperStore(path) as store:
        c = candidate()
        c = replace(c, ask=replace(c.ask, observed_at=NOW + 1))
        again = store.evaluate_and_save(c, policy(), now=NOW + 1)
        assert not again.inserted and first.opportunity_id == again.opportunity_id
        assert len(store.pending()) == 1
        assert store.get(first.opportunity_id)["result"]["status"] == "ACCEPT"


def test_rejection_is_persisted_without_notification(tmp_path):
    with PaperStore(tmp_path / "paper.sqlite") as store:
        saved = store.evaluate_and_save(replace(candidate(), bid=None), policy(), now=NOW)
        assert not store.pending()
        payload = store.get(saved.opportunity_id)
        assert "missing_bid" in payload["reasons"]
        assert payload["result"]["status"] == "NEEDS_REVIEW"


def test_outbox_insert_failure_rolls_back_opportunity(tmp_path):
    with PaperStore(tmp_path / "paper.sqlite") as store:
        store.db.executescript("""
            CREATE TRIGGER reject_outbox BEFORE INSERT ON paper_notification_outbox
            BEGIN SELECT RAISE(ABORT, 'offline failure'); END;
        """)
        with pytest.raises(sqlite3.IntegrityError, match="offline failure"):
            store.evaluate_and_save(candidate(), policy(), now=NOW)
        assert store.db.execute("SELECT count(*) FROM paper_opportunities").fetchone()[0] == 0


def test_claim_prevents_parallel_and_restart_replay_and_settlement_is_guarded(tmp_path):
    path = tmp_path / "paper.sqlite"
    with PaperStore(path) as store:
        store.evaluate_and_save(candidate(), policy(), now=NOW)
        (row,) = store.pending()
        claimed = store.claim(row.outbox_id, now=NOW)
        assert claimed is not None and claimed.status == "sending"
        with PaperStore(path) as other:
            assert other.claim(row.outbox_id, now=NOW) is None
            assert not other.pending()
    with PaperStore(path) as store:
        assert store.claim(row.outbox_id, now=NOW) is None
        store.settle(row.outbox_id, "uncertain", detail="ambiguous outcome")
        assert not store.pending()
        with pytest.raises(ValueError, match="sending"):
            store.settle(row.outbox_id, "sent")


def test_sent_receipt_survives_restart_without_duplicate_dispatch(tmp_path):
    path = tmp_path / "paper.sqlite"
    with PaperStore(path) as store:
        store.evaluate_and_save(candidate(), policy(), now=NOW)
        (row,) = store.pending()
        store.claim(row.outbox_id, now=NOW)
        store.settle(row.outbox_id, "sent", detail="offline receipt 7")
    with PaperStore(path) as store:
        store.evaluate_and_save(candidate(), policy(), now=NOW)
        assert not store.pending()


def test_rejected_pair_can_be_rechecked_when_missing_evidence_arrives(tmp_path):
    with PaperStore(tmp_path / "paper.sqlite") as store:
        store.evaluate_and_save(replace(candidate(), demand=None), policy(), now=NOW)
        saved = store.evaluate_and_save(candidate(), policy(), now=NOW)
        assert saved.evaluation.result.status == "ACCEPT"
        assert len(store.pending()) == 1


def test_expired_pending_alert_is_not_claimable_after_restart(tmp_path):
    path = tmp_path / "paper.sqlite"
    with PaperStore(path) as store:
        store.evaluate_and_save(candidate(), policy(), now=NOW)
        (row,) = store.pending()
    with PaperStore(path) as store:
        assert store.claim(row.outbox_id, now=NOW + 30) is None
        assert not store.pending()


def test_later_rejection_invalidates_pending_signal(tmp_path):
    with PaperStore(tmp_path / "paper.sqlite") as store:
        store.evaluate_and_save(candidate(), policy(), now=NOW)
        (row,) = store.pending()
        c = candidate()
        store.evaluate_and_save(replace(c, demand=None), policy(), now=NOW + 1)
        assert store.claim(row.outbox_id, now=NOW + 1) is None
        assert not store.pending()


def test_nonfinite_evidence_is_saved_as_a_rejection_in_valid_json(tmp_path):
    c = candidate()
    c = replace(c, demand=replace(c.demand, confidence=float("nan")))
    with PaperStore(tmp_path / "paper.sqlite") as store:
        saved = store.evaluate_and_save(c, policy(), now=NOW)
        payload = store.get(saved.opportunity_id)
        assert payload["candidate"]["demand"]["confidence"] == "nan"
        assert payload["result"]["status"] == "NEEDS_REVIEW"
        assert not store.pending()


def test_plain_negative_economics_is_rejected_without_outbox(tmp_path):
    c = candidate()
    c = replace(c, bid=replace(c.bid, price=D("12")))
    with PaperStore(tmp_path / "paper.sqlite") as store:
        saved = store.evaluate_and_save(c, policy(), now=NOW)
        assert saved.evaluation.result.status == "REJECT"
        assert saved.evaluation.result.net_profit < 0
        assert not store.pending()


@pytest.mark.parametrize(
    "attributes",
    [
        [{"type": "model", "value": "Red"}, {"type": "backdrop", "value": "Black"}],
        {"model": "Red", "backdrop": "Black"},
    ],
)
def test_documented_schema_alternatives_stay_opaque_without_live_mapping(attributes):
    collection = "8a7aaa10-0567-4651-8595-dc82f274cc20"
    # Complete documented search envelope; alternative attributes remain unverified.
    payload = {
        "results": [
            {
                "id": "native-listing",
                "collection_id": collection,
                "name": "Gift",
                "external_collection_number": 777,
                "price": "10",
                "status": "listed",
                "attributes": attributes,
                "tg_id": "Gift-777",
                "unlocks_at": None,
                "listed_at": "2027-01-15T07:59:50Z",
            }
        ],
        "total_count": 1,
    }

    def get(url, *, params, headers):
        return HttpResponse(200, payload)

    (ask,) = (
        PortalsAdapter(get, partner_key="offline-test-key")
        .fetch(
            collection,
            "ask",
            now=NOW,
        )
        .quotes
    )
    c = candidate()
    result = evaluate_candidate(replace(c, ask=ask), policy(), now=NOW)
    assert result.result.status == "NEEDS_REVIEW" and result.market is None
    assert "source_unverified" in result.reasons
    assert not ask.attributes_verified and ask.item_id is None


def test_refreshed_snapshot_can_requeue_only_a_definitely_unsent_expiration(tmp_path):
    with PaperStore(tmp_path / "paper.sqlite") as store:
        store.evaluate_and_save(candidate(), policy(), now=NOW)
        (row,) = store.pending()
        assert store.claim(row.outbox_id, now=NOW + 30) is None
        c = candidate()
        c = replace(
            c,
            ask=replace(c.ask, observed_at=NOW + 31),
            bid=replace(c.bid, observed_at=NOW + 31),
            demand=replace(c.demand, observed_at=NOW + 31),
        )
        store.evaluate_and_save(c, policy(), now=NOW + 31)
        assert store.claim(row.outbox_id, now=NOW + 31) is not None


def test_dispatch_clock_before_evaluation_is_rejected(tmp_path):
    with PaperStore(tmp_path / "paper.sqlite") as store:
        store.evaluate_and_save(candidate(), policy(), now=NOW)
        (row,) = store.pending()
        assert store.claim(row.outbox_id, now=NOW - 1) is None


@pytest.mark.parametrize(
    "field,reason",
    [
        ("ask", "source_unverified"),
        ("fees", "missing_fees"),
        ("route", "route_unverified"),
    ],
)
def test_blank_provenance_cannot_authorize_prices_costs_or_route(field, reason):
    c = candidate()
    c = replace(c, **{field: replace(getattr(c, field), source="   ")})
    result = evaluate_candidate(c, policy(), now=NOW)
    assert result.market is None and reason in result.reasons


@pytest.mark.parametrize("outcome", ["sent", "uncertain", "raises"])
def test_real_router_outbox_bridge_never_replays_ambiguous_delivery(tmp_path, outcome):
    import asyncio

    from craft_hunter.forum import DeliveryResult
    from craft_hunter.paper_dispatch import dispatch_pending

    class Router:
        calls = 0

        async def send(self, purpose, text, dedupe_key):
            self.calls += 1
            assert purpose == "flipping" and "PAPER" in text
            assert dedupe_key.startswith("paper:")
            if outcome == "raises":
                raise OSError("private transport details")
            return DeliveryResult(outcome, 123 if outcome == "sent" else None)

    with PaperStore(tmp_path / "paper.sqlite") as store:
        store.evaluate_and_save(candidate(), policy(), now=NOW)
        router = Router()
        first = asyncio.run(dispatch_pending(store, router, clock=lambda: NOW))
        second = asyncio.run(dispatch_pending(store, router, clock=lambda: NOW))
        assert router.calls == 1 and second == {}
        assert first == {"sent" if outcome == "sent" else "uncertain": 1}


def test_dispatch_expired_snapshot_never_calls_router(tmp_path):
    import asyncio

    from craft_hunter.paper_dispatch import dispatch_pending

    class Forbidden:
        async def send(self, *args):
            pytest.fail("Expired opportunity must not be sent")

    with PaperStore(tmp_path / "paper.sqlite") as store:
        store.evaluate_and_save(candidate(), policy(), now=NOW)
        assert asyncio.run(dispatch_pending(store, Forbidden(), clock=lambda: NOW + 31)) == {
            "skipped": 1
        }


def test_dispatch_uses_payload_from_atomic_claim_not_earlier_pending_read(tmp_path, monkeypatch):
    import asyncio

    from craft_hunter.forum import DeliveryResult
    from craft_hunter.paper_dispatch import dispatch_pending

    class Router:
        async def send(self, purpose, text, key):
            assert "Gift-777" in text
            return DeliveryResult("sent", 123)

    with PaperStore(tmp_path / "paper.sqlite") as store:
        store.evaluate_and_save(candidate(), policy(), now=NOW)
        stale = replace(store.pending()[0], payload="not the current claimed payload")
        monkeypatch.setattr(store, "pending", lambda **kwargs: (stale,))
        assert asyncio.run(dispatch_pending(store, Router(), clock=lambda: NOW)) == {"sent": 1}
