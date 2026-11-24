from dataclasses import replace
from decimal import Decimal
from uuid import UUID

from craft_hunter.flipping_valuation import assess, best_paper_route, make_policy
from craft_hunter.market_history import SaleWindow
from craft_hunter.markets import Quote
from craft_hunter.portals_exit import POST_PURCHASE
from craft_hunter.resale_market import Competition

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
    assert report.resale.cashflow.profit == Decimal("5.47")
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
    provisional = assess(ask, (), Decimal(".02"), (linked,), policy, now=NOW).resale.result
    assert provisional.reasons == ("RESALE_COMPETITION_REQUIRED",)
    competition = Competition(Decimal("17"), 2, NOW + 20)
    result = assess(
        ask,
        (),
        Decimal(".02"),
        (linked,),
        policy,
        now=NOW,
        competition=competition,
    ).resale.result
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
        median_listed_seconds=350.0,
        flags=("COMPOSITE_DEDUP",),
    )
    competition = Competition(Decimal("19"), 2, NOW + 20)
    priced = assess(
        ask,
        (bid,),
        Decimal(".02"),
        (week,),
        make_policy(),
        now=NOW,
        competition=competition,
    )
    assert priced.resale.result.tier == "T1" and priced.bid_result.tier == "T2"
    assert best_paper_route(priced)[1] == "TRADE"
    thin = replace(week, linked_sales=2)
    guarded = assess(ask, (bid,), Decimal(".02"), (thin,), make_policy(), now=NOW)
    assert guarded.resale.result.status == "REJECT"
    assert best_paper_route(guarded)[1] == "BID"


def test_robust_partial_sample_requires_competition_and_is_capped_at_t2():
    ask = quote("ask", "10", unlocked=True, single_gift=True, fiat_in_progress=False)
    week = SaleWindow(
        7,
        "PARTIAL",
        24,
        24,
        Decimal(22),
        Decimal(22),
        Decimal(20),
        exact=22,
        distinct_exact=16,
        linked_sales=5,
        median_listed_seconds=350,
        sale_days=4,
        newest_exact_at=NOW - 30,
        independent_median=Decimal(22),
    )
    evidence = assess(ask, (), Decimal(".02"), (week,), make_policy(), now=NOW)
    assert evidence.resale.result.reasons == ("RESALE_COMPETITION_REQUIRED",)
    verified = assess(
        ask,
        (),
        Decimal(".02"),
        (week,),
        make_policy(),
        now=NOW,
        competition=Competition(Decimal("18"), 3, NOW + 15),
    )
    assert verified.resale.result.status == "ACCEPT"
    assert verified.resale.result.tier == "T2"
    assert verified.resale.cashflow.profit == Decimal("6.38")
    expired = assess(
        ask,
        (),
        Decimal(".02"),
        (week,),
        make_policy(),
        now=NOW,
        competition=Competition(Decimal("18"), 3, NOW - 1),
    )
    assert expired.resale.result.status == "NEEDS_REVIEW"
