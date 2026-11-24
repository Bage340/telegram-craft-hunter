from dataclasses import replace
from decimal import Decimal
from uuid import UUID

from craft_hunter.flipping_valuation import assess, best_paper_route, make_policy
from craft_hunter.market_history import SaleWindow
from craft_hunter.markets import Quote
from craft_hunter.portals_exit import POST_PURCHASE

NOW = 10000.0
COL = str(UUID(int=1))


def quote(side, amount, **kwargs):
    traits = (("model", "A"), ("backdrop", "Black"), ("symbol", "B"))
    return Quote(
        "portals",
        COL,
        side,
        Decimal(amount),
        "GRAM",
        NOW,
        source="contract",
        attributes=traits,
        native_id=str(UUID(int=2 if side == "ask" else 3)),
        self_owned=False,
        raw_attributes="{}",
        gift_number=6289,
        **kwargs,
    )


def test_positive_bid_and_partial_resale_are_distinct():
    ask = quote("ask", "10", unlocked=True, single_gift=True, fiat_in_progress=False)
    bid = quote("bid", "20", scope="broad", expiry_known=True)
    windows = (
        SaleWindow(7, "PARTIAL", 10, 10, Decimal("18"), Decimal("18"), Decimal("17"), exact=10),
    )
    report = assess(ask, (bid,), Decimal("0.02"), windows, make_policy(), now=NOW)
    assert report.bid.cashflow.profit == Decimal("9.60")
    assert POST_PURCHASE in report.bid.blockers
    assert report.bid_result.tier == "T1"
    assert "CONDITIONAL_BID" in report.bid_result.reasons
    assert report.resale.cashflow.profit == Decimal("6.66")
    assert report.resale.result.status == "NEEDS_REVIEW"
    assert report.resale.result.reasons == ("SALE_COVERAGE_PARTIAL",)


def test_missing_commission_and_expired_bid_are_not_priced():
    ask = quote("ask", "10", unlocked=True, single_gift=True, fiat_in_progress=False)
    bid = quote("bid", "20", scope="broad", expiry_known=True, expires_at=NOW - 1)
    report = assess(ask, (bid,), None, (), make_policy(), now=NOW)
    assert report.bid.cashflow is None
    assert report.resale.reason == "SALES_UNAVAILABLE"


def test_resale_requires_linked_sales_in_addition_to_covered_comparables():
    ask = quote("ask", "10", unlocked=True, single_gift=True, fiat_in_progress=False)
    policy = make_policy(enable_t3=True)
    week = SaleWindow(
        7, "COVERED_REPLAY", 8, 8, Decimal("18"), Decimal("18"), Decimal("17"), exact=8
    )
    assert assess(ask, (), Decimal(".02"), (week,), policy, now=NOW).resale.result.reasons == (
        "RELIST_SELL_THROUGH_UNVERIFIED",
    )
    linked = replace(week, linked_sales=2, median_listed_seconds=350.0)
    result = assess(ask, (), Decimal(".02"), (linked,), policy, now=NOW).resale.result
    assert result.status == "ACCEPT" and result.tier == "T3"


def test_strong_linked_resale_can_reach_t1_without_relaxing_floors():
    ask = quote("ask", "10", unlocked=True, single_gift=True, fiat_in_progress=False)
    bid = quote("bid", "12", scope="broad", expiry_known=True)
    week = SaleWindow(
        7,
        "COVERED_REPLAY",
        12,
        12,
        Decimal("20"),
        Decimal("20"),
        Decimal("19"),
        exact=12,
        distinct_exact=12,
        linked_sales=4,
        flags=("COMPOSITE_DEDUP",),
    )
    priced = assess(ask, (bid,), Decimal(".02"), (week,), make_policy(), now=NOW)
    assert priced.resale.result.tier == "T1" and priced.bid_result.tier == "T2"
    assert best_paper_route(priced)[1] == "TRADE"
    thin = replace(week, linked_sales=2)
    guarded = assess(ask, (bid,), Decimal(".02"), (thin,), make_policy(), now=NOW)
    assert guarded.resale.result.status == "REJECT"
    assert best_paper_route(guarded)[1] == "BID"
