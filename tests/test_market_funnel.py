from decimal import Decimal
from uuid import UUID

from craft_hunter.flipping_valuation import assess
from craft_hunter.market_funnel import MarketFunnel
from craft_hunter.market_history import SaleWindow
from craft_hunter.markets import Quote
from craft_hunter.valuation import TierThreshold, ValuationPolicy


def test_stages_have_conditional_denominators_and_distinct_delivery_outcomes():
    funnel = MarketFunnel()
    failed = funnel.record(
        "INSTANT BID", "collection-a", "D", ("thresholds", "nonpositive_net"), "nonpositive"
    )
    pending = funnel.record("INSTANT BID", "collection-a", "A", None, "positive")
    delivered = funnel.record("INSTANT BID", "collection-b", "A", None, "positive")
    funnel.finish(delivered, "sent")

    summary = funnel.summary()["INSTANT BID"]
    whole = summary["total"]
    assert whole["listings"] == 3
    assert whole["stages"]["thresholds"]["rejected_pct"] == 33.33
    assert whole["stages"]["delivery"]["rejected_pct"] == 0.0
    assert (
        funnel.summary()["INSTANT BID"]["by_collection"]["collection-a"]["stages"]["delivery"][
            "rejected_pct"
        ]
        is None
    )
    assert whole["stages"]["delivery"]["reached"] == 2
    assert whole["stages"]["delivery"]["not_attempted"] == 1
    assert whole["stages"]["delivery"]["passed"] == 1
    assert whole["economics"] == {"nonpositive": 1, "positive": 2}
    assert failed is None
    assert pending is not None
    assert summary["by_collection"]["collection-a"]["reasons"] == {"nonpositive_net": 1}
    assert summary["by_evidence"]["D"]["reasons"] == {"nonpositive_net": 1}


def test_blocked_delivery_and_watch_only_economics_cannot_count_as_sent():
    funnel = MarketFunnel()
    funnel.record("MARKET FLIP", "c", "B:RESEARCH_SAMPLE", ("analogs", "low_sample"), "positive")
    eligible = funnel.record("MARKET FLIP", "c", "A:COVERED_HISTORY", None, "positive")
    funnel.finish(eligible, "unverified")
    summary = funnel.summary()["MARKET FLIP"]["total"]
    assert summary["stages"]["analogs"]["rejected_pct"] == 50.0
    assert summary["stages"]["delivery"]["rejected_pct"] == 100.0
    assert summary["reasons"] == {"low_sample": 1, "delivery:unverified": 1}


def test_real_conditional_bid_reports_missing_liquidity_and_keeps_positive_economics():
    now = 100_000_000.0
    collection = str(UUID(int=1))
    ask = Quote(
        "portals",
        collection,
        "ask",
        Decimal(8),
        "GRAM",
        now,
        source="contract",
        native_id=str(UUID(int=2)),
        self_owned=False,
        unlocked=True,
        single_gift=True,
        fiat_in_progress=False,
        gift_number=8621,
        attributes=(("model", "A"), ("backdrop", "Black"), ("symbol", "B")),
    )
    bid = Quote(
        "portals",
        collection,
        "bid",
        Decimal(20),
        "GRAM",
        now,
        native_id=str(UUID(int=3)),
        self_owned=False,
        scope="broad",
        raw_attributes="{}",
        expiry_known=True,
    )
    policy = ValuationPolicy(
        tiers=tuple(
            TierThreshold(tier, Decimal(1), Decimal("0.01"), 0.5, 0.9, 1)
            for tier in ("T1", "T2", "T3")
        ),
        currency="GRAM",
        allow_conditional_bid=True,
    )
    result = assess(
        ask, (bid,), Decimal("0.02"), (SaleWindow(7, "PARTIAL", 3, exact=3),), policy, now=now
    )
    assert result.bid_result.reasons == ("CONDITIONAL_BID", "DEMAND_BELOW_THRESHOLD")
    funnel = MarketFunnel()
    funnel.record_assessment(result, now)
    status = funnel.summary()
    assert status["INSTANT BID"]["total"]["reasons"] == {"DEMAND_BELOW_THRESHOLD": 1}
    assert status["INSTANT BID"]["total"]["stages"]["liquidity"]["rejected"] == 1
    assert status["INSTANT BID"]["total"]["economics"] == {"positive": 1}
    assert status["MARKET FLIP"]["total"]["reasons"] == {"RESALE_TOO_FEW_EXACT": 1}
